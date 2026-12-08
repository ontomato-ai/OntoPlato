"""Plan and read each physical source once for a joint extraction evidence graph."""
from contextlib import AsyncExitStack, aclosing, asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import func, or_, select, text

from app.models import DataSource, DatasourceRow, TableSchema
from app.models.api_source_sync import ApiSourceResourceBinding
from services.connector_manager import connector_manager
from services.datasource_secret_service import hydrate_datasource_config
from services.datasource_types import API_SOURCE_TYPES, LOCAL_STRUCTURED_SOURCE_TYPES
from services.ontology_modeling_source_evidence import OntologyModelingScopeGuard
from services.sample_evidence import digest
from services.source_data_reader import SourceDataReader
from services.source_row_scope import resolve_row_scope_from_config, row_is_kept
from services.sql_dataset_service import SqlDatasetError
from services.typed_values import decode_persisted_row


TRIAL_ROWS = 100
MAX_FILTER_KEYS = 256
CURSOR_TYPES = {'postgresql', 'postgres', 'mysql', 'polardb', 'mariadb', 'oracle', 'sqlserver', 'dm'}


class JointReadError(SqlDatasetError):
    def __init__(self, code, message, next_step, *, source=None, rows_examined=0, retryable=False):
        super().__init__(message)
        self.detail = dict(code=code, message=message, stage="evidence_read", next_step=next_step, retryable=retryable,
                           rows_examined=rows_examined)
        if source:
            self.detail.update(datasource_id=source[0], table_name=source[1])


@dataclass
class EvidenceTable:
    source: DataSource
    schema: TableSchema
    roles: list = field(default_factory=list)
    fields: set = field(default_factory=set)
    identities: set = field(default_factory=set)
    windows: list = field(default_factory=list)
    connector: object = None
    capabilities: dict = field(default_factory=dict)

    @property
    def strategy(self):
        if self.source.type in LOCAL_STRUCTURED_SOURCE_TYPES:
            return 'managed_rows'
        if self.source.type in API_SOURCE_TYPES:
            return 'api_pages'
        return 'database_cursor'

    @property
    def can_verify_pages(self):
        paging = getattr(self.connector.provider, 'pagination', {}) or {}
        mode = self.capabilities['mode']
        return bool(paging.get('total_path') or (mode in {'page', 'offset'} and paging.get('has_more_path'))
                    or (mode == 'cursor' and paging.get('next_cursor_path')))

    def window_filters(self):
        window = self.windows[0]
        if not window or not all(w == window for w in self.windows):
            return ()
        if not {'gte', 'lt'} <= self.filter_ops(window.field):
            return ()
        return ({'column':window.field, 'op':'gte', 'value':window.start.isoformat()},
                {'column':window.field, 'op':'lt', 'value':window.end.isoformat()})

    def filter_ops(self, column):
        ops = self.capabilities.get('filter_operators') or []
        fields = self.capabilities.get('filter_fields')
        allowed = ops if fields is None else fields.get(column, [])
        return set(ops) & set(allowed)

    def key_operator(self, column, count):
        allowed = self.filter_ops(column)
        if 'in' in allowed:
            return 'in'
        if count == 1 and 'eq' in allowed:
            return 'eq'
        return None


async def authorize_roles(db, project_id, specs):
    refs = [dict(datasource_id=s['datasource_id'], table_name=s['table_name'], field_name=name)
            for s in specs.values() for name in s['needed']]
    from services.ontology_modeling_scope import ModelingScopeError

    try:
        await OntologyModelingScopeGuard(db).validate_refs(project_id=project_id, refs=refs, read_only=True)
    except ModelingScopeError as exc:
        if exc.code == 'source_out_of_modeling_scope':
            raise JointReadError(exc.code, '来源字段超出项目当前建模范围', '核对所用角色与字段，或调整项目建模范围。') from exc
        raise JointReadError(exc.code, '项目内无法唯一定位声明的来源字段', '读取本项目的表及字段引用后重新预检。') from exc


@asynccontextmanager
async def evidence_catalog(db, project_id, specs):
    await authorize_roles(db, project_id, specs)
    tables = {}
    async with AsyncExitStack() as stack:
        for role, spec in specs.items():
            key = ds, name = spec['datasource_id'], spec['table_name']
            if key not in tables:
                matches = (await db.execute(select(DataSource, TableSchema).join(
                    TableSchema, TableSchema.data_source_id == DataSource.id).where(
                    DataSource.project_id == project_id, DataSource.id == ds,
                    or_(TableSchema.table_name == name, TableSchema.table_ref == name)).limit(2))).all()
                if len(matches) != 1:
                    raise JointReadError('source_not_resolved', '项目内无法唯一定位来源表',
                                         '读取当前项目的表结构，使用唯一的表引用。', source=key)
                source, schema = matches[0]
                table = tables[key] = EvidenceTable(source, schema)
                if source.type in LOCAL_STRUCTURED_SOURCE_TYPES:
                    SourceDataReader._require_formal_file_rows(source)
                elif source.type in API_SOURCE_TYPES:
                    registered = await db.scalar(select(ApiSourceResourceBinding.id).where(
                        ApiSourceResourceBinding.project_id == project_id, ApiSourceResourceBinding.datasource_id == ds,
                        ApiSourceResourceBinding.remote_resource_id == name, ApiSourceResourceBinding.status == 'ready'))
                    if registered is None:
                        raise JointReadError('api_resource_unbound', '该 API 表尚未登记为可读资源',
                                             '在本项目的数据源中登记并启用该接口资源，再重新预检。', source=key)
                    try:
                        config = await hydrate_datasource_config(db, project_id=project_id, connector_key=source.type,
                                                                 config=source.config, datasource_id=ds)
                        table.connector = connector_manager.get_connector(source.type, config)
                        stack.push_async_callback(table.connector.close)
                        table.capabilities = table.connector.provider.preview_capabilities(name)
                    except (ValueError, LookupError) as exc:
                        raise JointReadError('api_config_invalid', '无法加载已登记 API 的连接配置',
                                             '核对该资源的接口定义版本和连接配置，再重新预检。', source=key) from exc
                elif source.type not in CURSOR_TYPES:
                    raise JointReadError('structured_rows_required', '此来源没有可用于分组的结构化行读取器',
                                         '将所需内容整理为带稳定行键和原文的项目数据集，使用该表重新预检。', source=key)
            tables[key].roles.append(role)
            tables[key].fields.update(spec['needed'])
            tables[key].identities.add(tuple(spec['keys']))
            tables[key].windows.append(spec['source'].time_window if spec.get('source') and spec['expected'] is None else None)
        yield tables


def describe_scope(tables, specs, joint):
    sources = []
    blockers = []
    for (ds, name), table in tables.items():
        entry = dict(datasource_id=ds, table_name=name, roles=table.roles, strategy=table.strategy,
                     registered_rows=table.schema.row_count, projected_fields=sorted(table.fields))
        entry['key_matching'] = joint.key_matching
        if table.connector:
            if not table.can_verify_pages:
                blockers.append(page_proof_error((ds, name)).detail)
            entry.update(pagination=table.capabilities['mode'], server_filters=table.capabilities.get('filter_operators') or [],
                         filter_fields={f: ops for f, ops in (table.capabilities.get('filter_fields') or {}).items() if f in table.fields}
                         if table.capabilities.get('filter_fields') is not None else None,
                         complete_when='分页结束可核验、行键唯一，已报告总数与读取行数一致',
                         window_filter_supported=bool(table.window_filters()), full_scan_may_be_required=True)
        if not joint.group_keys:
            entry['formal_read'] = 'scan_authorized_range'
        elif any(specs[r]['expected'] is not None for r in table.roles):
            entry['formal_read'] = 'scan_and_verify_expected_rows'
        elif joint.key_matching != 'exact' and table.strategy != 'managed_rows':
            entry['formal_read'] = 'scan_and_match_trimmed_keys'
        else:
            key_fields = [(specs[r]['source'].match_fields if r != 'anchor' else joint.group_fields or specs[r]['keys'])
                          for r in table.roles]
            pushable = (all(f == key_fields[0] and len(f) == 1 for f in key_fields) and
                        (not table.connector or table.key_operator(key_fields[0][0], len(joint.group_keys))))
            entry['formal_read'] = 'batch_parent_keys_when_available' if pushable else 'scan_and_join'
        sources.append(entry)
    return dict(sources=sources, formal_ready=not blockers, blockers=blockers, scope='selected_keys' if joint.group_keys else 'activity_window' if joint.group_window else 'all_groups',
                requested_groups=len(joint.group_keys or []), group_window=joint.group_window and joint.group_window.model_dump(mode='json'),
                evidence_windows={s.role: s.time_window.model_dump(mode='json') for s in joint.sources if s.time_window},
                dependencies={s.role: s.parent_role for s in joint.sources}, trial_row_limit_per_source=TRIAL_ROWS,
                absence_is_delete_evidence=False)


def page_proof_error(key):
    return JointReadError('api_end_evidence_missing', '接口定义未登记可核验的总数、分页结束标记或结束游标',
                          '可先有限试抽；正式执行前登记实际分页契约，或使用已完整导入的项目表。', source=key)


async def managed_table_name(db, table):
    physical = table.schema.table_name
    if table.schema.table_ref and table.schema.table_ref != physical:
        for candidate in (physical, table.schema.table_ref):
            if await db.scalar(select(DatasourceRow.id).where(DatasourceRow.datasource_id == table.source.id,
                    DatasourceRow.table_name == candidate, or_(DatasourceRow.row_state.is_(None),
                    DatasourceRow.row_state != 'deleted')).limit(1)):
                physical = candidate
                break
    return physical


async def _managed_rows(db, table, key_filter, matching, trial, stats):
    from sqlalchemy import cast
    from sqlalchemy.dialects.postgresql import JSONB

    physical = await managed_table_name(db, table)
    query = select(DatasourceRow.row_data, DatasourceRow.source_row_ref).where(
        DatasourceRow.datasource_id == table.source.id, DatasourceRow.table_name == physical,
        or_(DatasourceRow.row_state.is_(None), DatasourceRow.row_state != 'deleted'))
    if key_filter:
        column, values = key_filter
        raw = cast(DatasourceRow.row_data, JSONB)[column]
        # Non-strings and typed sidecars need the canonical Python representation.
        candidate = raw.astext
        if matching == 'trimmed':
            # Mirror Python str.strip(), including non-ASCII whitespace on imported identifiers.
            whitespace = '\t\n\v\f\r\x1c\x1d\x1e\x1f \x85\xa0\u1680' + ''.join(chr(n) for n in range(0x2000, 0x200b)) + '\u2028\u2029\u202f\u205f\u3000'
            candidate = func.btrim(candidate, whitespace)
        query = query.where(or_(candidate.in_(values), func.jsonb_typeof(raw) != 'string',
                                cast(DatasourceRow.source_row_ref, JSONB)['typed_values'].is_not(None)))
    complete_store = True
    if key_filter:
        # The row index can verify admission without loading unrelated business payloads.
        stored = await SourceDataReader(db)._count_file_rows(table.source.id, physical)
        complete_store = stored == table.schema.row_count
        if not complete_store and not trial:
            raise JointReadError('source_count_mismatch', '登记行数与实际完整范围不一致',
                                 '核对该表的导入或物化结果，再执行正式抽取。', source=(table.source.id, physical))
    query = query.order_by(DatasourceRow.id)
    if trial:
        query = query.limit(TRIAL_ROWS + 1)
    stream = await db.stream(query.execution_options(yield_per=128))
    try:
        async for data, ref in stream:
            stats['rows_examined'] += 1
            if trial and stats['rows_examined'] > TRIAL_ROWS:
                return
            yield decode_persisted_row(data, ref)
    finally:
        await stream.close()
    if not key_filter and table.schema.row_count != stats['rows_examined']:
        if trial:
            return
        raise JointReadError('source_count_mismatch', '登记行数与实际完整范围不一致',
                             '核对该表的导入或物化结果，再执行正式抽取。', source=(table.source.id, table.schema.table_name),
                             rows_examined=stats['rows_examined'])
    stats['read_complete'] = complete_store


async def _check_page_keys(db, index, table, page, source_key, stats):
    """Check even rows outside the selected group: repeated pages can hide a later visit."""
    from services.derived_instance_dataset import stable_key
    for fields in table.identities:
        try:
            keys = [digest([fields, stable_key(row, fields)]) for row in page]
        except SqlDatasetError as exc:
            raise JointReadError('api_row_key_invalid', 'API 分页记录缺少声明的稳定行键',
                                 '核对该表的行键字段；业务分组字段可以重复，来源行键必须唯一。',
                                 source=source_key, rows_examined=stats['rows_examined']) from exc
        inserted = await db.scalar(text(f"""WITH added AS (INSERT INTO {index} SELECT unnest(CAST(:keys AS text[]))
            ON CONFLICT DO NOTHING RETURNING 1) SELECT count(*) FROM added"""), {'keys':keys})
        if inserted != len(keys):
            raise JointReadError('api_row_key_repeated', 'API 分页出现重复来源行键，可能漏读后续证据',
                                 '核对来源行键、分页排序和游标，再重新预检。', source=source_key,
                                 rows_examined=stats['rows_examined'])


async def _online_rows(db, project_id, key, table, key_filter, trial, stats):
    scope = resolve_row_scope_from_config(table.source.config) or {}
    columns = sorted(table.fields | {r['column'] for r in scope.get('exclusions', [])})
    if table.connector:
        filters = ()
        if key_filter:
            column, values = key_filter
            op = table.key_operator(column, len(values))
            if op:
                filters = ({'column':column, 'op':op, 'value':values if op == 'in' else values[0]},)
        stats['key_filter_pushed'] = bool(filters)
        window_filters = table.window_filters()
        stats['window_filter_pushed'] = bool(window_filters)
        filters += window_filters
        pages = table.connector.iter_pages(key[1], page_size=50 if trial else 1000, max_pages=2 if trial else None,
            require_complete=not trial, evidence=stats, filters=filters,
            columns=tuple(columns) if table.capabilities.get('projection') else ())
    else:
        from services.source_relation_contexts import _iter_projected_rows
        pages = _iter_projected_rows(db, datasource=table.source, schema=table.schema, columns=columns,
            project_id=project_id, binding={}, full_scan=True, value_filters=[key_filter] if key_filter else [],
            row_limit=TRIAL_ROWS + 1 if trial else None)
        stats['key_filter_pushed'] = bool(key_filter)
    index = None
    if table.connector:
        index = 'joint_page_key_' + uuid4().hex
        await db.execute(text(f'CREATE TEMP TABLE {index} (key text PRIMARY KEY) ON COMMIT DROP'))
    try:
        count = 0
        async with aclosing(pages):
            async for page in pages:
                if table.connector and stats['key_filter_pushed']:
                    field, values = key_filter
                    allowed_values = set(values)
                    if any(str(row.get(field)) not in allowed_values for row in page):
                        raise JointReadError('api_filter_mismatch', 'API 返回了精确键范围外的行',
                            '核对源端过滤条件和字段绑定，修正连接器声明后重新预检。', source=key,
                            rows_examined=stats['rows_examined'])
                if index:
                    await _check_page_keys(db, index, table, page, key, stats)
                for row in page:
                    count += 1
                    if not table.connector:
                        stats['rows_examined'] = count
                    if trial and count > TRIAL_ROWS:
                        stats['read_complete'] = False
                        return
                    yield row
        if not table.connector:
            stats['read_complete'] = True
    except JointReadError:
        raise
    except Exception as exc:
        from services.connectors.http_api import ApiEvidenceError
        if isinstance(exc, ApiEvidenceError):
            raise JointReadError(exc.code, str(exc), '核对源端的分页结束标记、游标和总数，再重新预检。',
                                 source=key, rows_examined=stats['rows_examined'],
                                 retryable=exc.code == 'api_total_changed') from exc
        if not table.connector:
            raise JointReadError('database_read_failed', '在线库未完成授权字段的游标读取',
                                 '核对表引用、字段和连接状态，再重新预检。', source=key,
                                 rows_examined=stats['rows_examined']) from exc
        raise JointReadError('api_read_failed', 'API 连接器未能读取本次请求的页面',
                             '使用该资源的连接测试核对接口可达性和认证配置，再按原计划重试。', retryable=True,
                             source=key, rows_examined=stats['rows_examined']) from exc


async def evidence_rows(db, project_id, tables, specs, joint, versions, *, trial, prefer_scope):
    from services.joint_instance_extraction import _match_key, _managed_snapshot

    if (not trial and joint.key_matching == 'trimmed' and not (prefer_scope and joint.group_keys)
            and all(t.strategy == 'managed_rows' for t in tables.values())):
        # Keep one MVCC statement for the original managed multi-table snapshot and its change-audit hash.
        async with aclosing(_managed_snapshot(db, tables, versions)) as rows:
            async for item in rows:
                yield item
        for value in versions.values():
            value.update(read_complete=True, strategy='managed_rows')
        return

    # A small bounded set per edge lets a later role use the keys collected from its actual parent.
    # Falling back to a single scan is safe for large fan-out or a table shared across non-adjacent roles.
    wanted = {'anchor': {tuple(k) for k in joint.group_keys} if joint.group_keys else None}
    collected = {s.role: set() for s in joint.sources}
    done = set()
    for key, table in tables.items():
        role_fields = {}
        for role in table.roles:
            source = specs[role].get('source')
            role_fields[role] = source.match_fields if source else joint.group_fields or specs[role]['keys']
            if source:
                if source.parent_role in done:
                    wanted[role] = collected[role]
                elif role_fields.get(source.parent_role) == source.driver_fields:
                    wanted[role] = wanted.get(source.parent_role)
                else:
                    wanted[role] = None
        fields = list(role_fields.values())
        restricted = all(wanted.get(r) is not None and specs[r]['expected'] is None for r in table.roles)
        key_filter = None
        can_filter_keys = joint.key_matching == 'exact' or table.strategy == 'managed_rows'
        if restricted and can_filter_keys and all(f == fields[0] and len(f) == 1 for f in fields):
            values = sorted({k[0] for r in table.roles for k in wanted[r]})
            if values and len(values) <= MAX_FILTER_KEYS:
                key_filter = (fields[0][0], values)
        scope = resolve_row_scope_from_config(table.source.config) or {}
        stats = versions[key] = dict(strategy=table.strategy, rows_examined=0, read_complete=False, scoped_read=prefer_scope,
            source_revision_id=table.source.current_data_revision_id, schema_snapshot_id=table.source.current_schema_snapshot_id,
            row_scope_fingerprint=digest(scope), read_consistency='observed_pages' if table.connector else 'statement')
        stats['read_started_at'] = datetime.now(timezone.utc).isoformat()
        if not trial and table.connector and not table.can_verify_pages:
            raise page_proof_error(key)
        if restricted and not any(wanted[r] for r in table.roles):
            stats.update(read_complete=True, strategy='no_parent_keys', read_finished_at=stats['read_started_at'])
            done.update(table.roles)
            continue
        rows = (_managed_rows(db, table, key_filter, joint.key_matching, trial, stats) if table.strategy == 'managed_rows'
                else _online_rows(db, project_id, key, table, key_filter, trial, stats))
        async with aclosing(rows):
            async for row in rows:
                if not row_is_kept(row, scope.get('exclusions', []), match_mode=scope.get('match_mode', 'any')):
                    continue
                matching = {r for r in table.roles if wanted.get(r) is None or
                            _match_key(row, role_fields[r], joint.key_matching) in wanted[r]}
                if not matching and restricted:
                    continue
                for child in joint.sources:
                    if child.parent_role not in matching or collected[child.role] is None:
                        continue
                    driver = _match_key(row, child.driver_fields, joint.key_matching)
                    if driver is not None:
                        collected[child.role].add(driver)
                        if len(collected[child.role]) > MAX_FILTER_KEYS:
                            collected[child.role] = None
                yield key, {name: row.get(name) for name in table.fields}
        stats['read_finished_at'] = datetime.now(timezone.utc).isoformat()
        done.update(table.roles)
