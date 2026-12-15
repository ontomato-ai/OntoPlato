"""Freeze the authorized evidence once and publish independently validated ranges to managed storage."""
import asyncio
import json
from collections import defaultdict
from contextlib import aclosing, asynccontextmanager, closing
from copy import deepcopy
from hashlib import sha256

from sqlalchemy import func, insert, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.database import AsyncSessionLocal
from app.exceptions import AppException
from app.models import TableSchema
from app.models.joint_preparation import JointPreparationGroup as Group, JointPreparationRun as Run
from app.time_utils import utc_now
from services.datasource_secret_service import decrypt_secret_payload, encrypt_secret_payload
from services.derived_instance_dataset import InstanceDerivation, _load_extraction, _run_instance_dataset
from services.joint_evidence_read import JointReadError, authorize_roles, evidence_catalog
from services.joint_extraction_staging import JointRows
from services.joint_instance_extraction import JointExtraction, joint_input_limits, joint_source_specs, read_joint_groups
from services.sample_evidence import digest
from services.sql_dataset_service import SqlDatasetError
from services.typed_values import decode_typed, encode_typed


GROUPS_PER_DELIVERY = 256
PARALLEL_DELIVERIES = 3


def _public_reason(reason):
    """Source keys, connector errors and model output can contain original field values."""
    text_value = str(reason).partition('；模型输出片段')[0]
    for terms, label in (
        (('引用了不符合声明的证据角色',), '引用原文的记录角色不在该输出字段的允许范围内'),
        (('含未提供原文证据的成员', '引文 path 未定位到叶值'), '数组成员或对象属性缺少对应路径的引文'),
        (('引文', '引用','证据角色'), '字段依据未通过原文或角色核验'),
        (('上下文容量',), '该业务组超出模型的完整证据容量'),
        (('缺少角色',), '该业务组缺少规则要求的来源角色'),
        (('稳定键','重复','投影值冲突'), '业务组的键或直接投影有冲突'),
        (('数据源管理权限',), '发起人已失去数据源管理权限；请核对项目授权。'),
        (('登记行数', '预期范围'), '读取行数与声明不一致；核对该来源的导入或分页范围。'),
        (('版本已变化','模型或提示'), '模型或规则版本已变化，请重新准备'),
        (('时间字段',), '来源时间缺少可比较的值或时区'),
        (('ENCRYPTION_KEY','decrypted'), '准备任务的快照加密配置不可用'),
    ):
        if any(term in text_value for term in terms):
            return label
    return '该范围未通过联合抽取校验，可核对规则和来源后重试'


# Frozen groups with these deterministic failures require a different plan or new inputs.
_GROUP_REMEDIES = {
    '该业务组超出模型的完整证据容量': ('group_too_large', '缩小该组证据窗口或拆分业务组，重新预检并准备。'),
    '该业务组缺少规则要求的来源角色': ('required_role_missing', '检查父角色、关联字段及时间窗口，再重新准备。'),
    '业务组的键或直接投影有冲突': ('group_key_conflict', '核对行键、分组键及同组投影，再按新计划准备。'),
    '来源时间缺少可比较的值或时区': ('time_value_invalid', '统一源时间字段的时区后，重新准备输入。'),
    '模型或规则版本已变化，请重新准备': ('rule_changed', '使用当前规则版本重新预检并冻结输入。'),
}


def group_failure(reason):
    if not reason:
        return None
    if reason in _GROUP_REMEDIES:
        code, step = _GROUP_REMEDIES[reason]
        return dict(code=code, message=reason, next_step=step, retryable=False)
    if reason == '引用原文的记录角色不在该输出字段的允许范围内':
        return dict(code='field_evidence_role_mismatch', message=reason, retryable=True,
                    next_step='逐字段核对 evidence_roles。主表原文的角色为 anchor，同表作为附加来源时具有独立角色；只引用该字段允许的角色。')
    if reason == '数组成员或对象属性缺少对应路径的引文':
        return dict(code='field_evidence_path_invalid', message=reason, retryable=True,
                    next_step='每个非空叶值分别提供字段内的 JSON Pointer 和对应原文。已确认空数组的引文使用根路径。')
    if reason == '字段依据未通过原文或角色核验':
        return dict(code='field_evidence_invalid', message=reason, retryable=True,
                    next_step='核对字段所需角色及引文。可对失败组重新试算，已交付组可继续使用。')
    return dict(code='group_execution_failed', message=reason, retryable=True,
                next_step='核对本组规则和来源；恢复条件后仅重试失败组。')


async def _authorize_actor(db, project_id, actor_id):
    if actor_id is None:
        return
    from app.models import User
    from app.services.authz import AuthorizationService
    from app.services.authz.constants import ACTIVE_USER_STATUSES

    user = await db.scalar(select(User).where(User.id == actor_id, User.status.in_(ACTIVE_USER_STATUSES))
                           .execution_options(populate_existing=True))
    if not user or not await AuthorizationService(db).has_permission(
        user=user, permission_code='datasource.manage', scope_type='project', scope_id=project_id,
    ):
        raise SqlDatasetError('准备任务发起人已无此项目的数据源管理权限')


async def start_preparation(db, *, project_id, source_datasource_id, name, plan, key_fields, actor_id, idempotency_key):
    plan = InstanceDerivation.model_validate(plan).model_dump(mode='json', exclude_none=True)
    if plan.get('kind') != 'joint_extract':
        raise SqlDatasetError('后台准备要求联合抽取定义')
    name, key = str(name or '').strip(), str(idempotency_key or '').strip()
    if not name or len(name) > 80 or not key or len(key) > 128:
        raise SqlDatasetError('请提供数据集名称及本次准备请求的幂等键')
    if not isinstance(key_fields, list) or not key_fields or any(not isinstance(v, str) or not v.strip() for v in key_fields):
        raise SqlDatasetError('请提供稳定的结果键')
    joint = JointExtraction.model_validate(plan['joint_extraction'])
    step, _ = await _load_extraction(db, project_id=project_id, datasource_id=source_datasource_id, table=plan['table_name'], plan=plan)
    specs = joint_source_specs(plan['table_name'], source_datasource_id, plan, step, joint)
    from services.joint_instance_extraction import validate_result_keys
    validate_result_keys(plan, joint, key_fields)
    request = {'source_datasource_id': source_datasource_id, 'name': name, 'plan': plan, 'key_fields': key_fields}
    request_hash = digest(request)
    # Keep the original principal even if the user FK is later nulled by account deletion.
    request['submitted_by'] = actor_id
    await _authorize_actor(db, project_id, actor_id)
    previous = await db.scalar(select(Run).where(Run.project_id == project_id, Run.idempotency_key == key))
    if previous and previous.request_hash == request_hash:
        await authorize_roles(db, project_id, specs)
        return await preparation_receipt(db, project_id=project_id, run_id=previous.id)
    from services.joint_evidence_read import page_proof_error
    async with evidence_catalog(db, project_id, specs) as catalog:
        for table_key, entry in catalog.items():
            if entry.connector and not entry.can_verify_pages:
                raise page_proof_error(table_key)
    await db.execute(pg_insert(Run).values(project_id=project_id, actor_id=actor_id, idempotency_key=key,
        request_hash=request_hash, request=request, status='queued').on_conflict_do_nothing(
        index_elements=['project_id', 'idempotency_key']))
    run = await db.scalar(select(Run).where(Run.project_id == project_id, Run.idempotency_key == key))
    if run.request_hash != request_hash:
        raise SqlDatasetError('该准备请求幂等键已经绑定到另一份计划')
    return await preparation_receipt(db, project_id=project_id, run_id=run.id)


async def preparation_receipt(db, *, project_id, run_id, offset=0, limit=25):
    if offset < 0 or not 1 <= limit <= 100:
        raise SqlDatasetError('分页 offset ≥ 0，limit 为 1 至 100')
    run = await db.scalar(select(Run).where(Run.project_id == project_id, Run.id == run_id)
                          .execution_options(populate_existing=True))
    if not run:
        raise SqlDatasetError('项目内未找到联合准备任务')
    counts = dict((await db.execute(select(Group.status, func.count()).where(Group.run_id == run_id)
                                     .group_by(Group.status))).all())
    groups = (await db.execute(select(Group.group_id, Group.status, Group.attempts, Group.error, Group.delivery)
                               .where(Group.run_id == run_id).order_by(Group.group_id).offset(offset).limit(limit))).mappings().all()
    versions = (await db.scalars(select(Group.delivery).where(Group.run_id == run_id, Group.delivery.is_not(None))
                                 .group_by(Group.delivery).order_by(func.min(Group.group_id)).offset(offset).limit(limit + 1))).all()
    total = sum(counts.values())
    phase = run.status
    if run.status == 'ready':
        phase = 'assembling_result' if counts.get('completed', 0) == total else 'preparing_groups'
    elif run.status == 'queued':
        phase = 'freezing_input'
    failure = _stored_failure(run.error)
    retryable_groups = (await db.scalar(select(func.count()).select_from(Group).where(Group.run_id == run_id,
        Group.status == 'failed', or_(Group.error.is_(None), Group.error.not_in(list(_GROUP_REMEDIES))))))
    result_columns = list(dict.fromkeys([*run.request['key_fields'], *run.request['plan']['extraction']['outputs'],
                                         '__field_evidence', '__source_lineage']))
    delivery = (run.snapshot or {}).get('final_delivery')
    arrays = []
    if delivery:
        columns = await db.scalar(select(TableSchema.columns).where(
            TableSchema.data_source_id == delivery['datasource_id'], TableSchema.table_name == delivery['table_name']))
        for column in columns or []:
            shape = column.get('value_schema') or {}
            if shape.get('type') == 'array':
                arrays.append({'array_field': column['name'], 'items': shape['items']})
    return {'failure': failure, 'result_columns': result_columns, 'key_fields': run.request['key_fields'],
            'array_outputs': arrays, 'source_coverage': {role: {k: v for k, v in data.items() if k in
            ('datasource_id','table_name','read_rows','participating_rows','strategy','read_complete','rows_examined','pages_read',
             'read_consistency','read_started_at','read_finished_at','key_filter_pushed','window_filter_pushed')}
            for role, data in ((run.snapshot or {}).get('coverage') or {}).items()},
            'run_id': run.id, 'project_id': project_id, 'status': run.status, 'phase': phase, 'error': failure['message'] if failure else None,
            'snapshot_fingerprint': (run.snapshot or {}).get('fingerprint'), 'snapshot_frozen': bool(run.snapshot),
            'final_delivery': delivery,
            'total_groups': total,
            'completed_groups': counts.get('completed', 0), 'failed_groups': counts.get('failed', 0), 'retryable_groups': retryable_groups,
            'pending_groups': counts.get('pending', 0), 'groups': [{**row, 'failure': group_failure(row['error'])} for row in groups],
            'deliveries': versions[:limit], 'next_delivery_offset': offset + limit if len(versions) > limit else None,
            'next_offset': offset + len(groups) if offset + len(groups) < total else None,
            'mapping_changes': 0, 'absence_is_delete_evidence': False}


def _stored_failure(value):
    if not value:
        return None
    try:
        decoded = json.loads(value)
        if isinstance(decoded, dict) and decoded.get('code'):
            return decoded
    except (TypeError, ValueError):
        pass
    return {'code':'preparation_failed', 'message':value,
            'next_step':'查看失败阶段和分组回执，核对来源或规则后重试。'}


async def retry_preparation(db, *, project_id, run_id):
    run = await db.scalar(select(Run).where(Run.project_id == project_id, Run.id == run_id).with_for_update())
    if not run:
        raise SqlDatasetError('项目内未找到联合准备任务')
    failure = _stored_failure(run.error) or {}
    if failure.get('retryable') is False:
        raise JointReadError(failure['code'], failure['message'], failure['next_step'])
    if run.status in {'partial', 'failed'}:
        if run.snapshot:
            updated = await db.execute(update(Group).where(Group.run_id == run.id, Group.status == 'failed',
                or_(Group.error.is_(None), Group.error.not_in(list(_GROUP_REMEDIES)))).values(status='pending', error=None))
            if run.status == 'partial' and not updated.rowcount:
                raise JointReadError('frozen_inputs_need_revision', '本次失败组需要新输入或规则',
                                     '按分组回执中的 next_step 修正计划，用新的幂等键提交。')
        run.status, run.error, run.last_dispatched_at = 'ready' if run.snapshot else 'queued', None, None
        run.updated_at = utc_now()
        await db.flush()
    return await preparation_receipt(db, project_id=project_id, run_id=run.id)


async def _freeze_inputs(db, run):
    request, plan = run.request, run.request['plan']
    await _authorize_actor(db, run.project_id, request.get('submitted_by'))
    source_id, table = request['source_datasource_id'], plan['table_name']
    step, _ = await _load_extraction(db, project_id=run.project_id, datasource_id=source_id, table=table, plan=plan)
    joint = JointExtraction.model_validate(plan['joint_extraction'])
    specs = joint_source_specs(table, source_id, plan, step, joint)
    _, max_chars = await joint_input_limits(db, step)
    pending, total_groups = [], 0
    async with read_joint_groups(db, run.project_id, specs, joint, plan['columns'], max_chars,
                                 capture_field_hashes=True) as (groups, coverage):
        async with aclosing(groups):
            async for group_id, key, projection, records, issue, hashes in groups:
                total_groups += 1
                payload = {'projection': encode_typed(projection), 'records': records, 'issue': issue, 'hashes': hashes}
                pending.append(dict(run_id=run.id, group_id=group_id, group_key=encrypt_secret_payload({'values': key}),
                    payload=encrypt_secret_payload(payload), status='failed' if issue else 'pending',
                    error=_public_reason(issue) if issue else None, attempts=0))
                if len(pending) >= 16:
                    await db.execute(insert(Group), pending)
                    pending.clear()
        if pending:
            await db.execute(insert(Group), pending)
    run.snapshot = {'coverage': coverage, 'runtime': step['cache_runtime_fingerprint'], 'total_groups':total_groups,
                    'fingerprint': digest([run.request_hash, step['cache_runtime_fingerprint'],
                        {role: data.get('selected_scope_fingerprint', data['scope_fingerprint']) for role, data in coverage.items()}])}
    run.status, run.error, run.updated_at = 'ready', None, utc_now()


class _FrozenChunk:
    delivery_kind = 'preparation_partition'

    def __init__(self, run, groups):
        self.run = run
        self.groups = groups
        self.keys = {group.group_id: decrypt_secret_payload(group.group_key)['values'] for group in groups}
        self.issues = {}

    @asynccontextmanager
    async def open(self, db, project_id, specs, step):
        if self.run.project_id != project_id or step['cache_runtime_fingerprint'] != self.run.snapshot['runtime']:
            raise SqlDatasetError('准备任务冻结的模型或提示版本已变化，请创建新准备任务')
        from services.joint_result_visibility import review_policy
        await review_policy(db, project_id, {'plan': self.run.request['plan'], 'source_coverage': self.run.snapshot['coverage']})
        hashes = defaultdict(dict)
        decoded = []
        for group in self.groups:
            data = decrypt_secret_payload(group.payload)
            for role, values in data['hashes'].items():
                hashes[role].update(values)
            decoded.append((group.group_id, self.keys[group.group_id], decode_typed(data['projection']), data['records'], data['issue']))
        coverage = deepcopy(self.run.snapshot['coverage'])
        for role, data in coverage.items():
            values = hashes[role]
            hasher = sha256()
            for key in sorted(values):
                hasher.update(values[key].encode())
            data.update(participating_rows=len(values), selected_scope_fingerprint=hasher.hexdigest())

        async def read_groups():
            for group in decoded:
                yield group

        yield read_groups(), coverage


async def _deliver(db, run, groups):
    request = deepcopy(run.request)
    await _authorize_actor(db, run.project_id, request.pop('submitted_by'))
    chunk = _FrozenChunk(run, groups)
    request['plan']['joint_extraction']['group_keys'] = sorted(chunk.keys.values())
    with closing(JointRows()) as rows:
        result = await _run_instance_dataset(db, project_id=run.project_id, **request, actor_id=run.actor_id,
            expected_result=None, preview=False, issue_offset=0, spool=rows, prepared_chunk=chunk)
        return result, chunk.issues


async def _consume(run_id):
    while True:
        async with AsyncSessionLocal.begin() as db:
            run = await db.get(Run, run_id)
            if run is None or run.status != 'ready':
                return
            published = await db.scalar(select(Group.group_id).where(Group.run_id == run_id, Group.status == 'completed').limit(1))
            # First complete groups are immediately usable. Later deliveries amortize catalog and revision writes.
            batch_size = min(GROUPS_PER_DELIVERY, max(1, run.snapshot['total_groups'] // (8 * PARALLEL_DELIVERIES))) if published else 1
            groups = list((await db.scalars(select(Group).where(Group.run_id == run_id, Group.status == 'pending')
                .order_by(Group.group_id).limit(batch_size).with_for_update(skip_locked=True))).all())
            if not groups:
                return
            for group in groups:
                group.attempts += 1
            while groups:
                try:
                    async with db.begin_nested():
                        result, issues = await _deliver(db, run, groups)
                        await _authorize_actor(db, run.project_id, run.request.get('submitted_by'))
                except (ValueError, RuntimeError, AppException) as exc:
                    for group in groups:
                        group.status, group.error = 'failed', _public_reason(exc)
                    break
                if result.get('completeness') == 'partial':
                    if not issues:
                        raise RuntimeError('联合准备缺少失败业务组回执')
                    for group in groups:
                        if group.group_id in issues:
                            group.status, group.error = 'failed', _public_reason(issues[group.group_id])
                    groups = [group for group in groups if group.group_id not in issues]
                    continue
                delivery = {k: result[k] for k in ('datasource_id','table_name','data_revision_id','result_fingerprint','row_count','group_count')}
                delivery['input_snapshot'] = run.snapshot['fingerprint']
                for group in groups:
                    group.status, group.error, group.delivery = 'completed', None, delivery
                    # The committed version now supplies replay, citations and whole-run assembly.
                    # Keep only pending/failed evidence encrypted for retry against the original snapshot.
                    group.group_key, group.payload = [], {}
                break
            await db.execute(update(Run).where(Run.id == run_id).values(updated_at=utc_now()))


async def run_preparation(run_id):
    """Worker entry. PostgreSQL releases ownership on disconnect; committed deliveries survive retries."""
    async with AsyncSessionLocal.begin() as coordinator:
        owned = await coordinator.scalar(text('SELECT pg_try_advisory_xact_lock(18470042, CAST(:run AS integer))'), {'run': run_id})
        if not owned:
            return {'run_id': run_id, 'worker_active': True}
        try:
            async with AsyncSessionLocal.begin() as db:
                # Capture row scopes, schema/revision pointers and all source rows at the same read point.
                await db.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ'))
                run = await db.get(Run, run_id, with_for_update=True)
                if run is None or run.status not in {'queued','ready'}:
                    return {'run_id': run_id, 'status': run.status if run else 'missing'}
                if not run.snapshot:
                    await _freeze_inputs(db, run)
            outcomes = await asyncio.gather(*(_consume(run_id) for _ in range(PARALLEL_DELIVERIES)), return_exceptions=True)
            for outcome in outcomes:
                if isinstance(outcome, BaseException):
                    raise outcome
            return await _finish_run(run_id)
        except (ValueError, RuntimeError, AppException) as exc:
            async with AsyncSessionLocal.begin() as db:
                detail = exc.detail if isinstance(exc, JointReadError) else None
                message = json.dumps(detail, ensure_ascii=False) if detail else _public_reason(exc)
                await db.execute(update(Run).where(Run.id == run_id).values(status='failed', error=message, updated_at=utc_now()))
            return {'run_id': run_id, 'status': 'failed'}


async def _finish_run(run_id):
    async with AsyncSessionLocal.begin() as db:
        run = await db.get(Run, run_id)
        counts = dict((await db.execute(select(Group.status, func.count()).where(Group.run_id == run_id).group_by(Group.status))).all())
        run.status = 'ready' if counts.get('pending') else 'partial' if counts.get('failed') else 'complete'
        run.updated_at = utc_now()
        await db.flush()
        if run.status == 'complete' and not run.snapshot.get('final_delivery'):
            from services.joint_preparation_merge import CompletePreparation
            request = deepcopy(run.request)
            await _authorize_actor(db, run.project_id, request.pop('submitted_by'))
            with closing(JointRows()) as rows:
                result = await _run_instance_dataset(db, project_id=run.project_id, actor_id=run.actor_id,
                    **request, expected_result=None, preview=False, issue_offset=0, spool=rows,
                    prepared_chunk=CompletePreparation(run))
            await _authorize_actor(db, run.project_id, run.request.get('submitted_by'))
            final = {k:result[k] for k in ('datasource_id','table_name','data_revision_id','result_fingerprint','row_count',
                                           'group_count','assembled_partitions','merge_model_calls')}
            run.snapshot = {**run.snapshot, 'final_delivery': final}
            await db.flush()
        return await preparation_receipt(db, project_id=run.project_id, run_id=run.id)
