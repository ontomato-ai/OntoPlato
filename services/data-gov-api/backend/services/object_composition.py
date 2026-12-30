"""Compile the saved canvas plan, not an agent-written SQL string, into a dataset.

The first execution backend is a bounded, complete PostgreSQL snapshot. The
published model must bind this dataset explicitly; graph layout alone is never
an execution contract. All identifiers first resolve against scoped metadata.
"""

import hashlib
import json
import re


class CompositionError(ValueError):
    pass


def ident(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"[A-Za-z_][A-Za-z_0-9]{0,62}", value
    ):
        raise CompositionError("仅支持明确的英文技术标识：" + str(value)[:80])
    return '"' + value + '"'


def literal(value):
    if value is None or not re.fullmatch(r"[\w .:/+@-]{1,160}", str(value)):
        raise CompositionError("固定值或默认值必须是受支持的标量，不能是表达式")
    return "'" + str(value) + "'"


def view_key(target):
    ident(target)
    h = 2166136261
    for c in target:
        h = ((h ^ ord(c)) * 16777619) & 0xFFFFFFFF
    return f"manual-union-v1-{target[:48]}-{h}"


def plan_digest(plan):
    canonical = json.dumps(
        plan, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


_INACTIVE_MAPPING_STATUSES = frozenset(
    {"ignored", "unresolved", "superseded", "deleted", "rejected", "retired", "inactive"}
)


def mapping_is_active(mapping):
    """Whether a persisted field mapping currently supplies its target attribute."""

    if bool(getattr(mapping, "scope_suppressed", False)):
        return False
    status = str(getattr(mapping, "status", None) or "").strip().lower()
    return status not in _INACTIVE_MAPPING_STATUSES


def competing_composition_mapping_sources(attributes, mappings, composition_tables):
    """Return attributes fed by both an object-composition table and a direct source.

    A composition snapshot is a replacement source strategy, not an additional
    source for the same target attribute. Keeping both rows makes the canvas draw
    duplicate edges and can make publication nondeterministic.
    """

    attributes_by_id = {
        int(getattr(attribute, "id", 0) or 0): attribute
        for attribute in attributes
        if getattr(attribute, "id", None) is not None
    }
    grouped = {}
    for mapping in mappings:
        if not mapping_is_active(mapping):
            continue
        attribute_id = int(getattr(mapping, "attribute_id", 0) or 0)
        attribute = attributes_by_id.get(attribute_id)
        if attribute is None:
            continue
        source_key = (
            int(getattr(mapping, "datasource_id", 0) or 0),
            str(getattr(mapping, "table_name", "") or "").strip().casefold(),
        )
        source_kind = "composition" if source_key in composition_tables else "direct"
        bucket = grouped.setdefault(
            attribute_id, {"attribute": attribute, "composition": [], "direct": []}
        )
        bucket[source_kind].append(mapping)

    conflicts = []
    for bucket in grouped.values():
        composition_rows = bucket["composition"]
        direct_rows = bucket["direct"]
        if not composition_rows or not direct_rows:
            continue
        attribute = bucket["attribute"]
        mapping_keys = []
        for mapping in [*composition_rows, *direct_rows]:
            key = str(getattr(mapping, "mapping_key", "") or "").strip()
            if key and key not in mapping_keys:
                mapping_keys.append(key)
        conflicts.append(
            {
                "attribute": attribute,
                "attribute_key": str(
                    getattr(attribute, "attr_key", None)
                    or getattr(attribute, "name_en", None)
                    or ""
                ).strip(),
                "attribute_name": str(
                    getattr(attribute, "name_zh", None)
                    or getattr(attribute, "name_en", None)
                    or getattr(attribute, "attr_key", None)
                    or ""
                ).strip(),
                "composition_mappings": composition_rows,
                "direct_mappings": direct_rows,
                "mapping_keys": mapping_keys,
            }
        )
    return conflicts


def composition_dataset_name(ontology_id, target, datasource_id, sql, keys):
    # Freeze the producing rule while still allowing data refresh under that same rule.
    revision = plan_digest({"datasource_id": datasource_id, "sql": sql, "identity_fields": keys})
    return f"composition_{ontology_id}_{target}_{revision[:16]}"


def compile_plan(plan, catalog, business_keys):
    sources = plan.get("sources", [])
    kind = plan.get("kind", "union")
    if (
        kind not in ("union", "join")
        or not isinstance(sources, list)
        or not 2 <= len(sources) <= 16
        or len(set(sources)) != len(sources)
    ):
        raise CompositionError("请选择 2 至 16 张不同来源表，明确按行合并或按键连接")
    if (
        not isinstance(business_keys, list)
        or not business_keys
        or len(set(business_keys)) != len(business_keys)
    ):
        raise CompositionError("必须明确稳定的业务键，不得用行号作身份")
    cols = plan.get("columns") or []
    if not cols or len(cols) > 512:
        raise CompositionError("缺少中间表字段或列数超过 512")
    names = [c["name"] for c in cols]
    constants = plan.get("constants") or {}
    names += list(constants)
    if (
        len(set(n.lower() for n in names)) != len(names)
        or "composition_source" in [n.lower() for n in names]
        or not set(business_keys) <= set(names)
    ):
        raise CompositionError(
            "中间表字段重复、占用 composition_source 或身份字段不在输出中"
        )
    targets = [c["target"] for c in cols if c.get("target")] + list(constants)
    if any(str(n).lower() == "object_id" for n in targets):
        raise CompositionError("object_id 由平台身份规则生成，不能从中间表直接映射")
    if not targets or len(targets) != len({n.lower() for n in targets}):
        raise CompositionError("至少连接一个业务属性且每个目标属性只能接一次")
    for n in names + targets:
        ident(n)
    for k in sources:
        if k not in catalog:
            raise CompositionError("表不存在、名称不唯一或超出当前建模范围：" + str(k))
    dsids = {k.split("::", 1)[0] for k in sources}
    if len(dsids) != 1:
        raise CompositionError("跨数据源组合不能使用同库执行器")

    def table(i):
        return (
            ".".join(ident(part) for part in catalog[sources[i]]["path"]) + f" AS s{i}"
        )

    def field(i, name):
        if name not in catalog[sources[i]]["fields"]:
            raise CompositionError(f"{sources[i]}.{name} 不存在或已排除")
        return f"s{i}." + ident(name)

    def expr(value, rule, col):
        if rule is None:
            return value
        if not isinstance(rule, dict) or not rule.get("mode"):
            raise CompositionError(
                '转换必须明确 mode。固定值示例：{"mode":"fixed_value","params":{"value":"类型A"}}'
            )
        mode = rule["mode"]
        if mode == "direct":
            return value
        params = rule.get("params") or {}
        if mode == "fixed_value":
            return literal(params.get("value"))
        if mode == "default_value":
            return f"CASE WHEN {value} IS NULL OR TRIM(CAST({value} AS text)) = '' THEN {literal(params.get('value'))} ELSE {value} END"
        if mode == "type_cast":
            to = str(
                params.get("target_type")
                or params.get("to_type")
                or col.get("type")
                or ""
            ).lower()
            casts = {
                "string": "text",
                "varchar": "text",
                "text": "text",
                "integer": "integer",
                "int": "integer",
                "bigint": "bigint",
                "numeric": "numeric",
                "decimal": "numeric",
                "boolean": "boolean",
                "date": "date",
                "timestamp": "timestamp",
            }
            if to in casts:
                return f"CAST({value} AS {casts[to]})"
        raise CompositionError(f"未实现转换 {mode}，不能降级为直接映射")

    joins = plan.get("joins") or []
    if kind == "join" and (len(joins) != len(sources) - 1 or constants):
        raise CompositionError("连接计划必须给出每一步的连接键；分支常量仅用于按行合并")
    from_sql = table(0)
    if kind == "join":
        for i, j in enumerate(joins, 1):
            conditions = [j, *(j.get("conditions") or [])]
            if any(not isinstance(condition, dict) for condition in conditions):
                raise CompositionError("连接条件必须为对象")
            if any(condition.get(key) for condition in conditions
                   for key in ("leftRule", "rightRule", "leftRuleRef", "rightRuleRef")):
                raise CompositionError("此连接包含规则计算，请使用组合数据集执行")
            if (
                j.get("type") not in ("left", "inner")
                or j.get("leftTable") not in sources[:i]
            ):
                raise CompositionError("不支持的连接方式或左端表")
            left_index = sources.index(j["leftTable"])
            predicates = [f"{field(left_index, condition['leftField'])} = {field(i, condition['rightField'])}"
                          for condition in conditions]
            from_sql += f" {j['type'].upper()} JOIN {table(i)} ON " + " AND ".join(predicates)
    statements = []
    for branch in range(len(sources) if kind == "union" else 1):
        output = [literal(sources[branch]) + ' AS "composition_source"']
        for c in cols:
            inputs = c.get("inputs", [])
            rules = c.get("inputRules") or [None] * len(sources)
            if len(inputs) != len(sources) or len(rules) != len(sources):
                raise CompositionError("输入分支数量错误")
            i = branch
            if kind == "join":
                projection = c.get("projection") or {}
                anchor = projection.get("table")
                if anchor not in sources:
                    raise CompositionError("连接输出缺少来源表")
                i = sources.index(anchor)
                if inputs[i] != projection.get("field") or any(
                    v is not None for n, v in enumerate(inputs) if n != i
                ):
                    raise CompositionError("连接输出和输入字段不一致")
            if inputs[i] is None and rules[i]:
                raise CompositionError("转换没有输入连线")
            v = field(i, inputs[i]) if inputs[i] is not None else "NULL"
            output.append(
                expr(expr(v, rules[i], c), c.get("outputRule"), c)
                + " AS "
                + ident(c["name"])
            )
        for n, values in constants.items():
            if not isinstance(values, list) or len(values) != len(sources):
                raise CompositionError("常量分支数不匹配")
            output.append(
                (
                    literal(values[branch])
                    if values[branch] not in ("", None)
                    else "NULL"
                )
                + " AS "
                + ident(n)
            )
        statements.append(
            "SELECT "
            + ", ".join(output)
            + " FROM "
            + (table(branch) if kind == "union" else from_sql)
        )
    return " UNION ALL ".join(statements), (
        ["composition_source"] if kind == "union" else []
    ) + business_keys


def observed_cross_branch_keys(rows, business_keys):
    """Return distinct overlapping keys only. Repeated keys within a branch are not a cross-branch decision."""
    branches = {}; overlaps = set()
    for row in rows:
        values = [row.get(k) for k in business_keys]
        if any(v is None or not str(v).strip() for v in values):
            continue
        token = json.dumps([str(v).strip() for v in values], ensure_ascii=False, separators=(',', ':'))
        branch = row.get('composition_source')
        if branch is None:
            continue
        if token in branches and branches[token] != branch:
            overlaps.add(token)
        branches[token] = branch
    return sorted(overlaps)


async def _target_mapping_state(db, *, project_id, ontology_id, target, lock=True):
    from sqlalchemy import select
    from app.models import OntologyAttribute, OntologyEntity, OntologyFieldMapping

    def scoped(query):
        if lock:
            return query.with_for_update().execution_options(populate_existing=True)
        return query

    query = select(OntologyEntity).where(OntologyEntity.project_id == int(project_id),
            OntologyEntity.ontology_id == int(ontology_id), OntologyEntity.entity_key == str(target))
    entity = await db.scalar(scoped(query))
    if entity is None:
        return None, [], []
    attributes = (
        await db.execute(scoped(
            select(OntologyAttribute)
            .where(OntologyAttribute.ontology_id == int(ontology_id), OntologyAttribute.entity_id == entity.id)
            .order_by(OntologyAttribute.id.asc())
        ))
    ).scalars().all()
    attribute_ids = [int(attribute.id) for attribute in attributes if attribute.id is not None]
    mappings = []
    if attribute_ids:
        mappings = (
            await db.execute(scoped(
                select(OntologyFieldMapping)
                .where(
                    OntologyFieldMapping.project_id == int(project_id),
                    OntologyFieldMapping.ontology_id == int(ontology_id),
                    OntologyFieldMapping.attribute_id.in_(attribute_ids),
                )
                .order_by(OntologyFieldMapping.id.asc())
            ))
        ).scalars().all()
    return entity, attributes, mappings


async def replace_target_mapping_source(
    db,
    *,
    project_id,
    ontology_id,
    target,
    datasource_id,
    table_name,
    attribute_bindings,
    plan_digest_value,
    updated_by='',
):
    """Atomically switch target attributes from their old sources to a composition snapshot.

    The snapshot already exists before this helper runs. It updates each bound
    attribute's source declaration, deletes every prior mapping for that target
    attribute, then asks the canonical foundational-mapping reconciler to create
    direct mappings from the snapshot. Any failure raises and lets the caller
    roll back the whole tool transaction.
    """

    from sqlalchemy import select
    from app.models import OntologyFieldMapping
    from app.services.ontology_mapping_service import OntologyMappingService
    from services.ontology_repository import OntologyRepository, _is_generated_identity_attribute

    entity, attributes, mappings = await _target_mapping_state(
        db,
        project_id=int(project_id),
        ontology_id=int(ontology_id),
        target=target,
    )
    if entity is None:
        raise CompositionError(f"目标对象不存在：{target}")

    def normalized(value):
        return str(value or "").strip().casefold()

    attribute_aliases = {}
    for attribute in attributes:
        for alias in (attribute.attr_key, attribute.name_en, attribute.name_zh):
            key = normalized(alias)
            if key and key not in attribute_aliases:
                attribute_aliases[key] = attribute

    selected_attributes = []
    missing_attributes = []
    skipped_attributes = []
    for target_attribute, source_field in (attribute_bindings or {}).items():
        attribute = attribute_aliases.get(normalized(target_attribute))
        if attribute is None:
            missing_attributes.append(str(target_attribute))
            continue
        if _is_generated_identity_attribute(attribute):
            skipped_attributes.append(str(attribute.attr_key or attribute.name_en or attribute.id))
            continue
        attribute.source_field_refs = {
            'datasource_id': int(datasource_id),
            'table_name': str(table_name),
            'field_name': str(source_field),
            'field_type': str(attribute.data_type or 'string'),
            'source_lineage_type': 'object_composition',
            'composition_target': str(target),
            'composition_plan_digest': str(plan_digest_value),
        }
        selected_attributes.append(attribute)
    if missing_attributes:
        raise CompositionError("组合输出属性不存在：" + "、".join(missing_attributes))
    if not selected_attributes:
        return {
            'removed_mapping_keys': [],
            'created_mapping_keys': [],
            'skipped_attributes': skipped_attributes,
            'verified': True,
        }

    selected_attribute_ids = [int(attribute.id) for attribute in selected_attributes]
    replaced_keys = sorted({
        str(mapping.mapping_key or '').strip()
        for mapping in mappings
        if int(mapping.attribute_id or 0) in selected_attribute_ids and mapping_is_active(mapping)
    } - {''})
    removed_keys = []
    if replaced_keys:
        deleted = await OntologyMappingService().delete_mapping_definitions(
            db,
            project_id=int(project_id),
            ontology_id=int(ontology_id),
            mapping_keys=replaced_keys,
            reason=f"对象 {target} 已切换为中间表组合来源，替换旧字段映射。",
            updated_by=updated_by,
            commit_at_end=False,
        )
        removed_keys = list(deleted.get('removed_mapping_keys') or [])

    await db.flush()
    repo = OntologyRepository(db)
    await repo._ensure_source_field_attribute_mappings(
        project_id=int(project_id),
        ontology_id=int(ontology_id),
        attribute_ids=selected_attribute_ids,
    )
    await db.flush()
    from services.object_relationship_service import refresh_object_relationship_bindings

    await refresh_object_relationship_bindings(
        db,
        project_id=int(project_id),
        ontology_id=int(ontology_id),
        repository=repo,
        affected_entity_ids=[int(entity.id)],
    )
    await db.flush()

    new_rows = (
        await db.execute(
            select(OntologyFieldMapping).where(
                OntologyFieldMapping.project_id == int(project_id),
                OntologyFieldMapping.ontology_id == int(ontology_id),
                OntologyFieldMapping.attribute_id.in_(selected_attribute_ids),
                OntologyFieldMapping.datasource_id == int(datasource_id),
                OntologyFieldMapping.table_name == str(table_name),
            )
        )
    ).scalars().all()
    mapped_attribute_ids = {
        int(mapping.attribute_id or 0)
        for mapping in new_rows
        if mapping_is_active(mapping)
    }
    missing_mapping_attributes = [
        str(attribute.attr_key or attribute.name_en or attribute.id)
        for attribute in selected_attributes
        if int(attribute.id) not in mapped_attribute_ids
    ]
    if missing_mapping_attributes:
        raise CompositionError(
            "中间表已生成，但以下目标属性无法形成可执行直连映射，未提交替换："
            + "、".join(missing_mapping_attributes)
        )

    all_target_rows = (
        await db.execute(
            select(OntologyFieldMapping).where(
                OntologyFieldMapping.project_id == int(project_id),
                OntologyFieldMapping.ontology_id == int(ontology_id),
                OntologyFieldMapping.attribute_id.in_(selected_attribute_ids),
            )
        )
    ).scalars().all()
    leftovers = [
        str(mapping.mapping_key or '').strip()
        for mapping in all_target_rows
        if mapping_is_active(mapping)
        and (
            int(mapping.datasource_id or 0) != int(datasource_id)
            or str(mapping.table_name or '') != str(table_name)
        )
    ]
    if leftovers:
        raise CompositionError(
            "旧字段映射未完成替换，事务已回滚：" + "、".join(sorted(key for key in leftovers if key))
        )
    return {
        'removed_mapping_keys': removed_keys,
        'created_mapping_keys': sorted({
            str(mapping.mapping_key or '').strip()
            for mapping in new_rows
            if mapping_is_active(mapping) and str(mapping.mapping_key or '').strip()
        }),
        'skipped_attributes': skipped_attributes,
        'verified': True,
    }


async def preview_composition(db, payload, conversation, *, native=False):
    from sqlalchemy import select
    from app.models import OntologyGraphLayout, OntologyModel
    from services.canvas_composition_dataset import CanvasCompositionRequest, materialize_canvas_composition
    from app.services.mapping_value_executor import canonical_type
    from services.object_composition_logical import (
        _join_column_steps, _native_plan_state, _normalized_joins, _source_parts,
        join_preview_plan_digest, normalize_join_plan,
    )
    from services.ontology_locks import OntologyLockedError

    plan = payload.get('composition_plan')
    project = getattr(conversation, 'project_id', None) or payload.get('project_id')
    target = payload.get('composition_target')
    try:
        native_feedback = {}
        if native:
            state = await _native_plan_state(db, payload, conversation)
            plan, native_feedback = state.plan, state.feedback
            if plan['kind'] == 'union':
                return {'success': True, 'outcome': 'preview_only', 'feedback': native_feedback}, 'completed', True
        if plan is None and project and target and payload.get('ontology_id'):
            stored = await db.scalar(select(OntologyGraphLayout).where(
                OntologyGraphLayout.project_id == int(project),
                OntologyGraphLayout.ontology_id == int(payload['ontology_id']),
                OntologyGraphLayout.view_key == view_key(target),
            ))
            plan = (stored.node_positions or {}).get('union') if stored else None
        if not isinstance(plan, dict) or plan.get('kind') != 'join':
            return await _composition(db, payload, conversation, preview=True)
        if not project or target != plan.get('target') or (
            payload.get('project_id') and int(payload['project_id']) != int(project)
        ):
            raise CompositionError('组合草稿与当前项目或目标不一致')
        if not await db.scalar(select(OntologyModel.id).where(
            OntologyModel.id == int(payload['ontology_id']), OntologyModel.project_id == int(project),
        )):
            raise CompositionError('本体不属于当前项目')
        stored_digest = plan_digest(plan) if payload.get('composition_plan') is None else None
        plan = normalize_join_plan(plan, payload.get('key_fields'))
        sources = plan['sources']

        def preview_condition(condition):
            result = {}
            for side in ('left', 'right'):
                result[f'{side}_field'] = condition[f'{side}Field']
                projection = condition.get(f'{side}_projection')
                if projection:
                    result[f'{side}_rule'] = {
                        'target_type': projection['target_type'],
                        'steps': projection['execution_plan'] or [{'type': 'direct'}],
                    }
            return result

        conditions = _normalized_joins(plan, sources, preserve_right=True)
        joins = []
        for source in sources[1:]:
            first, *additional = (condition for condition in conditions if condition['rightTable'] == source)
            joins.append({'type': first['type'], 'left_source': sources.index(first['leftTable']),
                          **preview_condition(first),
                          'additional_conditions': [preview_condition(item) for item in additional]})
        outputs = []
        for column in plan['columns']:
            projection = column['projection']
            source = sources.index(projection['table'])
            target_type = canonical_type(column.get('type') or 'string')
            steps = _join_column_steps(column, source, target_type=target_type)
            outputs.append({'name': column['name'], 'source': source, 'field': projection['field'],
                            'rule': {'target_type': target_type, 'steps': steps} if steps else None})
        request = CanvasCompositionRequest.validate_python({
            'kind': 'join', 'name': target, 'key_fields': plan['key_fields'],
            'sources': [{'datasource_id': ds, 'table_name': table} for ds, table in map(_source_parts, sources)],
            'joins': joins, 'columns': outputs,
        })
        result = await materialize_canvas_composition(db, project_id=int(project), request=request, preview=True)
        feedback = native_feedback if native else {
            'plan_digest': plan_digest(plan), 'stored_digest': stored_digest,
            'preview_plan_digest': join_preview_plan_digest(plan, project_id=int(project), ontology_id=int(payload['ontology_id'])),
        }
        return {'success': True, 'outcome': 'preview_only', 'feedback': {**result, **feedback}}, 'completed', True
    except (ValueError, KeyError, IndexError, TypeError, AttributeError, SyntaxError, OntologyLockedError) as exc:
        return {'success': False, 'error': str(exc)}, 'validation_failed', False


async def materialize(db, payload, conversation, *, native=False):
    """Persist logical composition lineage; never create a staging dataset."""
    from services.object_composition_logical import _save_native_logical_composition, save_logical_composition
    from services.ontology_locks import OntologyLockedError

    try:
        async with db.begin_nested():
            if native:
                return await _save_native_logical_composition(db, payload, conversation)
            return await save_logical_composition(db, payload, conversation, require_preview=True)
    except (ValueError, SyntaxError, KeyError, IndexError, TypeError, AttributeError, OntologyLockedError) as exc:
        return {'success': False, 'error': str(exc)}, 'validation_failed', False


async def materialize_dataset_snapshot(db, payload, conversation):
    """Deprecated explicit SQL-dataset path, kept only for compatibility/tests."""
    # Snapshot creation, graph layout update, and optional mapping replacement must
    # survive or roll back together, including adapters which return failure instead of raising.
    transaction = await db.begin_nested()
    try:
        result = await _composition(db, payload, conversation, preview=False)
        if result[2] and result[0].get('outcome') == 'applied':
            await transaction.commit()
        else:
            await transaction.rollback()
        return result
    except BaseException:  # Includes Harness interrupt/cancellation; release the savepoint before suspending.
        await transaction.rollback()
        raise


async def _composition(db, payload, conversation, *, preview):
    from sqlalchemy import select
    from app.models import DataSource, OntologyModel, OntologyGraphLayout
    from services.sql_dataset_service import (
        upsert_sql_dataset,
        _assert_unique_dataset_keys,
        _default_fetch_rows,
        SqlDatasetError,
        DEFAULT_ROW_LIMIT,
        MAX_ROW_LIMIT,
    )
    from sqlalchemy.dialects.postgresql import insert
    from services.ontology_modeling_scope import OntologyModelingScopeService

    try:
        project = int(
            getattr(conversation, "project_id", None) or payload["project_id"]
        )
        oid = int(payload["ontology_id"])
        target = payload["composition_target"]
        key = view_key(target)
        if not preview:
            from services.modeling_operation_feedback import lock_modeling_write
            await lock_modeling_write(db, project)
        query = select(OntologyModel).where(OntologyModel.id == oid, OntologyModel.project_id == project)
        model = await db.scalar(query if preview else query.with_for_update())
        if not model:
            raise CompositionError("本体不属于当前项目")
        query = select(OntologyGraphLayout).where(OntologyGraphLayout.ontology_id == oid,
                    OntologyGraphLayout.project_id == project, OntologyGraphLayout.view_key == key)
        stored = await db.scalar(query if preview else query.with_for_update())
        old = (stored.node_positions or {}).get("union") if stored else None
        plan = payload.get("composition_plan") or old
        if not isinstance(plan, dict) or plan.get("target") != target:
            raise CompositionError("缺少目标对象对应的组合计划")
        if (
            not preview and old
            and old != plan
            and payload.get("expected_composition_digest") != plan_digest(old)
        ):
            raise CompositionError(
                "已有不同草稿，不允许静默覆盖。省略 composition_plan 可按现有草稿生成；经确认的修正须提供当前草稿指纹："
                + plan_digest(old)
            )
        from app.models import AuditLog
        actor = payload.get('current_user_id') or getattr(conversation, 'user_id', None)
        request_key = payload.get('idempotency_key') or payload.get('source_message_id') or payload.get('expected_effect_hash')
        request_hash = plan_digest([oid, target, plan_digest(plan), payload.get('key_fields'), payload.get('row_limit'),
                bool(payload.get('replace_existing_mappings')), payload.get('expected_effect_hash')])
        implicit = not payload.get('idempotency_key')
        replay_key = plan_digest([payload.get('conversation_id'), target, request_key, request_hash if implicit else None]) if request_key else None
        if not preview and replay_key and actor:
            prior = await db.scalar(select(AuditLog.new_value).where(AuditLog.action == 'ontology.composition.apply',
                 AuditLog.resource_id == oid, AuditLog.user_id == actor, AuditLog.new_value['request_key'].as_string() == replay_key,
            ).order_by(AuditLog.id.desc()).limit(1))
            if prior:
                if prior['request_hash'] != request_hash:
                    raise CompositionError('同一提交编号不能用于不同合并计划。')
                return {'success': True, 'outcome':'already_applied','project_id':project, 'target':target,
                        **prior['applied'], 'business_refresh_events': []}, 'completed', True
        ds = int(plan["sources"][0].split("::")[0])
        conn = await db.get(DataSource, ds)
        if (
            not conn
            or conn.project_id != project
            or conn.type not in ("postgres", "postgresql")
        ):
            raise CompositionError("当前完整快照执行器仅支持本项目的 PostgreSQL 同源表")
        row_scope = (conn.config or {}).get("row_scope")
        if row_scope and (
            not isinstance(row_scope, dict)
            or row_scope.get("enabled") is not False
            and row_scope.get("exclusions")
        ):
            raise CompositionError("已有行范围过滤，不允许借组合读取全表")
        scope = await OntologyModelingScopeService(db).resolve_project(
            project, datasource_ids=[ds]
        )
        catalog = {}
        selected = set(plan["sources"])
        fields = {}
        for item in scope.inventory:
            if item.target_type == "field" and not scope.is_excluded(item.resource_key):
                fields.setdefault(item.parent_key, set()).add(item.field_name)
        for item in scope.inventory:
            k = f"{ds}::{item.table_name}"
            if (
                item.target_type != "table"
                or k not in selected
                or scope.is_excluded(item.resource_key)
            ):
                continue
            if k in catalog:
                raise CompositionError("存在同名表，不能猜测 schema")
            if not item.schema_name:
                raise CompositionError("来源表缺少确定的 schema")
            catalog[k] = {
                "path": [item.schema_name, item.table_name],
                "fields": fields.get(item.resource_key, set()),
            }
        sql, keys = compile_plan(plan, catalog, payload.get("key_fields"))
        limit = int(payload.get("row_limit") or DEFAULT_ROW_LIMIT)
        if not 1 <= limit <= MAX_ROW_LIMIT:
            raise CompositionError("完整快照行数上限无效")

        async def fetch(source, query, maximum):
            result = await _default_fetch_rows(
                db,
                source,
                f"SELECT * FROM ({query}) AS composition_result LIMIT {maximum + 1}",
                maximum + 1,
            )
            if len(result) > maximum:
                raise CompositionError(
                    "本次合并超过可处理的行数上限，未截断，也未替换旧数据；需要改用分批处理。"
                )
            if not result:
                raise CompositionError("没有可生成的数据，未覆盖原有合并结果。")
            if any(
                r.get(k) is None or not str(r[k]).strip() for r in result for k in keys
            ):
                raise CompositionError("用于判断记录的编号有空值，无法稳定区分记录，本次未生成数据。")
            return result

        from services.ontology_repository import _is_generated_identity_attribute
        target_entity, attrs, existing = await _target_mapping_state(db, project_id=project, ontology_id=oid, target=target, lock=not preview)
        bindings = {**{c['target']: c['name'] for c in plan['columns'] if c.get('target')}, **{k: k for k in plan.get('constants', {})}}
        object_path = 'reuse_existing_object' if target_entity is not None else 'create_object_from_snapshot_if_intended'
        if target_entity is None and payload.get('replace_existing_mappings') and not preview:
            raise CompositionError('目标对象不存在，不能接管旧映射。若业务决定新建对象，请先只生成快照，再用返回的来源和身份字段建对象、属性及映射。')
        target_names = {k.strip().casefold() for k in bindings}
        ids = {a.id for a in attrs if not _is_generated_identity_attribute(a) and
               any(str(n or '').strip().casefold() in target_names for n in (a.attr_key, a.name_en, a.name_zh))}
        replaced = sorted((m.id, m.mapping_key or '', m.attribute_id, m.datasource_id, m.table_name, m.field_name)
                          for m in existing if mapping_is_active(m) and m.attribute_id in ids and m.mapping_key)
        if preview:
            sample_limit = min(100, limit)
            rows = await _default_fetch_rows(db, conn, f'SELECT * FROM ({sql}) AS composition_preview LIMIT {sample_limit}', sample_limit)
            if any(row.get(k) is None or not str(row[k]).strip() for row in rows for k in keys):
                raise CompositionError('样例中有判断记录用的编号为空；请补齐数据或改用其他编号字段，本次未生成合并结果。')
        else:
            rows = await fetch(conn, sql, limit)
        try:
            _assert_unique_dataset_keys(rows, keys)
        except SqlDatasetError as exc:
            raise CompositionError('同一张来源表里仍有两条记录使用相同编号。请选择能区分这些记录的其他字段，不能用表格行号代替业务编号。') from exc
        overlaps = observed_cross_branch_keys(rows, payload['key_fields']) if plan.get('kind', 'union') == 'union' else []
        grain = plan.get('grainDecision') or {}
        keyed_targets = [next((c.get('target') for c in plan['columns'] if c['name'] == k), k) for k in payload['key_fields']]
        if overlaps and not preview and grain.get('choice') == 'same' and grain.get('sources') == plan.get('sources') and set(grain.get('fields') or []) == set(keyed_targets):
            raise CompositionError('草稿把这些相同编号的记录认定为同一条业务记录，但当前计划仍按来源分别生成。请先确定合并后各字段以哪个来源为准；本次没有生成数据。')
        replace = bool(payload.get('replace_existing_mappings'))
        effect = plan_digest({'project': project, 'ontology': oid, 'target': target, 'plan': plan_digest(plan),
                              'scope': scope.scope_hash, 'keys': keys, 'overlaps': overlaps, 'replace': replace,
                              'mappings': replaced if replace else [], 'bindings': bindings})
        feedback = {'operation': 'generate_composition', 'disposition': 'needs_decision' if overlaps or (replace and replaced) else 'ready',
                    'overlapping_key_count': len(overlaps), 'key_fields': keys, 'affected_mappings': [m[1] for m in replaced],
                    'object_exists': target_entity is not None, 'object_path': object_path, 'planned_attribute_bindings':bindings,
                    'sample_size': len(rows), 'evidence_scope': 'bounded_sample' if preview else 'complete_bounded_snapshot',
                    'effect_hash': effect, 'plan_digest': plan_digest(plan), 'stored_digest': plan_digest(old) if old else None}
        if preview:
            return {'success': True, 'outcome': 'preview_only', 'feedback': feedback}, 'completed', True
        expected = payload.get('expected_effect_hash')
        if expected and expected != effect:
            raise CompositionError('合并方案、编号字段或受影响的字段对应关系已经变化。本次没有覆盖原数据，请重新预览。')
        if feedback['disposition'] == 'needs_decision':
            if not expected:
                return {'success': True, 'outcome': 'not_applied', 'feedback': feedback, 'next_step':
                        '还未生成合并结果。要继续本次计划，请用相同参数并带上 expected_effect_hash 再调用；平台会先请你确认。'}, 'completed', True
            from services.tools.adapters.composition_decision import ask_composition_decision
            choice = ask_composition_decision(project, oid, payload, feedback)
            if choice != 'apply':
                return {'success': True, 'outcome': 'not_applied', 'choice': choice, 'feedback': feedback}, 'completed', True

        async def approved_rows(source, query, maximum):
            return rows  # Exactly the data inspected above, not a second source read.

        async with db.begin_nested():
            result = await upsert_sql_dataset(
                db,
                project_id=project,
                source_datasource_id=ds,
                name=composition_dataset_name(oid, target, ds, sql, keys),
                sql=sql,
                key_fields=keys,
                row_limit=limit,
                actor_id=getattr(conversation, "user_id", None),
                fetch_rows=approved_rows,
                composition_provenance={
                    "version": 1,
                    "ontology_id": oid,
                    "target": target,
                    "view_key": key,
                    "plan_digest": plan_digest(plan),
                    "plan": plan,
                },
            )
            if stored is None:
                created = await db.scalar(
                    insert(OntologyGraphLayout)
                    .values(
                        project_id=project,
                        ontology_id=oid,
                        view_key=key,
                        node_positions={"union": plan},
                        viewport={},
                    )
                    .on_conflict_do_nothing(constraint="uq_ontology_graph_layout_view")
                    .returning(OntologyGraphLayout.id)
                )
                if created is None:
                    raise CompositionError(
                        "画布刚被更新，未替换快照。请重新读取当前计划。"
                    )
            elif old != plan:
                stored.node_positions = {**(stored.node_positions or {}), "union": plan}
                await db.flush()
        attribute_bindings = {
            **{
                c["target"]: c["name"]
                for c in plan["columns"]
                if c.get("target")
            },
            **{k: k for k in plan.get("constants", {})},
        }
        _entity, _attributes, target_mappings = await _target_mapping_state(
            db,
            project_id=project,
            ontology_id=oid,
            target=target,
        )
        snapshot_key = (int(result["datasource_id"]), str(result["table_name"]))
        stale_mapping_keys = sorted({
            str(mapping.mapping_key or "").strip()
            for mapping in target_mappings
            if mapping_is_active(mapping)
            and (
                int(getattr(mapping, "datasource_id", 0) or 0),
                str(getattr(mapping, "table_name", "") or ""),
            ) != snapshot_key
            and str(mapping.mapping_key or "").strip()
        })
        replace_existing = bool(payload.get("replace_existing_mappings"))
        replacement = None
        if replace_existing:
            replacement = await replace_target_mapping_source(
                db,
                project_id=project,
                ontology_id=oid,
                target=target,
                datasource_id=int(result["datasource_id"]),
                table_name=str(result["table_name"]),
                attribute_bindings=attribute_bindings,
                plan_digest_value=plan_digest(plan),
                updated_by=str(getattr(conversation, "user_id", "") or ""),
            )
            stale_mapping_keys = []

        source_notice = (
            f"已创建/刷新项目内合并中间表数据源 #{result['datasource_id']}（{result['table_name']}）。"
        )
        next_step = (
            source_notice + "旧直连映射已由本次操作替换。继续编译映射规则并执行发布检查；源变化后须重新物化。"
            if replace_existing
            else (
                source_notice + "这是完整快照，不是发布。当前对象仍有旧直连映射；确认由中间表接管时，带 replace_existing_mappings=true 重试，平台会替换旧映射。"
                if stale_mapping_keys
                else source_notice + "这是完整快照，不是发布。用返回的数据源/表作为对象主来源，按 key_fields 配置身份，编译业务属性映射并通过发布检查。源变化后须重新物化。"
            )
        )
        if target_entity is None:
            next_step = source_notice + '目标对象尚不存在。若本次业务决定是新建，用返回的 datasource_id、table_name、key_fields 建对象和所需属性，再按 attribute_bindings 映射并回读。不要因此复建旧草稿目标。'
        if replay_key and actor:
            db.add(AuditLog(user_id=actor, action='ontology.composition.apply', module='ontology', resource_type='ontology', resource_id=oid,
                new_value={'request_key':replay_key, 'request_hash':request_hash, 'effect_hash':effect,
                'applied':{**{k: result[k] for k in ('datasource_id','table_name','row_count','key_fields','data_revision_id')},
                           'mapping_replacement':replacement, 'stale_mapping_keys':stale_mapping_keys, 'attribute_bindings':attribute_bindings, 'object_path':object_path, 'plan_digest':plan_digest(plan), 'next_step':next_step}}))
            await db.flush()
        return (
            {
                "success": True,
                "op": "materialize_object_composition",
                "outcome": "applied",
                "feedback": feedback,
                "object_path": object_path,
                "target": target,
                "plan_digest": plan_digest(plan),
                **{
                    k: result[k]
                    for k in (
                        "datasource_id",
                        "table_name",
                        "row_count",
                        "key_fields",
                        "data_revision_id",
                    )
                },
                "attribute_bindings": attribute_bindings,
                "stale_mapping_keys": stale_mapping_keys,
                "requires_existing_mapping_replacement": bool(stale_mapping_keys),
                "mapping_replacement": replacement,
                "next_step": next_step,
            },
            "completed",
            True,
        )
    except (
        ValueError,
        KeyError,
        TypeError,
        IndexError,
        AttributeError,
        SqlDatasetError,
    ) as exc:
        return (
            {
                "success": False,
                "op": "materialize_object_composition",
                "error": str(exc),
            },
            "validation_failed",
            False,
        )
