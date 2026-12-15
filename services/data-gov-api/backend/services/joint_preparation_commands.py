"""Shared REST and Harness contract for durable extraction preparation."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from services.tasks.joint_preparation_tasks import schedule_after_commit


class PreparationPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_datasource_id: int = Field(gt=0)
    name: str = Field(min_length=1, max_length=80)
    instance_derivation: dict
    key_fields: list[str] = Field(min_length=1)


class EvidenceRequest(PreparationPlan):
    mode: Literal['preflight', 'trial']
    sample_groups: int = Field(default=3, ge=1, le=10)


async def inspect_evidence(db, project_id, request):
    from contextlib import closing
    from services.derived_instance_dataset import InstanceDerivation, _load_extraction, _run_instance_dataset
    from services.joint_evidence_read import describe_scope, evidence_catalog
    from services.joint_extraction_staging import JointRows
    from services.joint_instance_extraction import JointExtraction, joint_source_specs, validate_result_keys

    plan = InstanceDerivation.model_validate(request.instance_derivation).model_dump(mode='json', exclude_none=True)
    if plan['kind'] != 'joint_extract':
        raise ValueError('预检和试抽需要 kind=joint_extract')
    joint = JointExtraction.model_validate(plan['joint_extraction'])
    validate_result_keys(plan, joint, request.key_fields)
    source_id = request.source_datasource_id
    if request.mode == 'preflight':
        step, _ = await _load_extraction(db, project_id=project_id, datasource_id=source_id, table=plan['table_name'], plan=plan)
        specs = joint_source_specs(plan['table_name'], source_id, plan, step, joint)
        async with evidence_catalog(db, project_id, specs) as tables:
            scope = describe_scope(tables, specs, joint)
        return dict(mode='preflight', stage='planned', rows_examined=0, model_calls=0, persisted=False,
                    evidence_complete=None, **scope, next_action={'tool':'inspect_joint_extraction',
                    'arguments':{**request.model_dump(), 'mode':'trial'}})
    with closing(JointRows()) as spool:
        return await _run_instance_dataset(db, project_id=project_id, source_datasource_id=source_id,
            name=request.name, plan=plan, key_fields=request.key_fields, actor_id=None, preview=True,
            expected_result=None, spool=spool, issue_offset=0, trial_groups=request.sample_groups)


class PreparationRequest(PreparationPlan):
    idempotency_key: str = Field(min_length=1, max_length=128)


def validation_failure(exc):
    from pydantic import ValidationError
    from services.joint_evidence_read import JointReadError
    from services.joint_instance_extraction import JointResultPlanError

    if isinstance(exc, (JointReadError, JointResultPlanError)):
        detail = exc.detail
    else:
        detail = dict(code='invalid_joint_plan', message=str(exc), retryable=False,
                      next_step='核对主表、分组键、角色关联和规则输出，修正计划后重新预检。')
        if isinstance(exc, ValidationError):
            issues = [{'field':list(item['loc']), 'message':item['msg']}
                      for item in exc.errors(include_input=False, include_url=False)]
            detail.update(message=issues[0]['message'], fields=issues)
    return {'success':False, 'error':detail, 'retryable':detail['retryable'], 'next_step':detail['next_step']}


def dry_run_redirect(operation, payload):
    """Return an actionable preview or status call without dispatching a job."""
    if operation == "start_joint_preparation":
        plan = PreparationPlan.model_validate({key: payload.get(key) for key in PreparationPlan.model_fields})
        if plan.instance_derivation.get("kind") != "joint_extract":
            raise ValueError("联合抽取试跑需要 instance_derivation.kind=joint_extract。")
        action = {"tool": "inspect_joint_extraction", "arguments": {"mode": "trial", **plan.model_dump()}}
        summary = "未启动后台作业。请使用 next_action 中的参数试跑联合抽取并查看样本。"
    else:
        run_id = int(payload.get("joint_preparation_id") or 0)
        if run_id <= 0:
            raise ValueError("查看作业需要受理回执中的 joint_preparation_id（run_id）。")
        action = {"tool": "fetch_datasources", "arguments": {"joint_preparation_id": run_id}}
        summary = "未触发后台重试。可用 next_action 查看该作业的状态和已交付结果。"
    return {"success": False, "stage": "not_submitted", "summary": summary,
            "error": {"code": "joint_preparation_dry_run", "message": summary},
            "retryable": False, "next_action": action}


def with_receipt_actions(receipt):
    run_id = receipt["run_id"]
    result = {**receipt, "preparation_complete": receipt["status"] == "complete",
              "status_query": {"tool": "fetch_datasources", "arguments": {"joint_preparation_id": run_id}}}
    delivery = result.get('final_delivery') or next(iter(result.get('deliveries') or []), None)
    if delivery:
        result['result_query'] = {'tool':'preview_data', 'arguments':{
            'datasource_id':delivery['datasource_id'], 'table_name':delivery['table_name'], 'limit':5,
            'columns':result['result_columns']}}
    if result.get('array_outputs'):
        result['member_projection'] = {
            'source_datasource_id': delivery['datasource_id'], 'table_name': delivery['table_name'],
            'source_key_fields': result['key_fields'],
            'next_step': '如需成员表，用 create_sql_dataset 的 instance_derivation.kind=expand 预览。'
                         'array_field 取自 array_outputs。对象数组的 member_field 从 items.properties 选择业务标识，'
                         'member_key 指定其输出列名；其他属性放在 member_columns。纯数组的成员自身作为键。'
                         '父表键通过 columns 复制，key_fields 由复制的父键和成员键组成。已确认的空数组可用 empty_array=skip。'}
    if ((result["status"] == "partial" and result.get('retryable_groups', 0)) or
            (result["status"] == "failed" and (result.get("failure") or {}).get("retryable", True))):
        result["retry_action"] = {"tool": "apply_datasource_operations", "arguments": {
            "op": "retry_joint_preparation", "joint_preparation_id": run_id}}
    elif result['status'] == 'partial':
        result['next_step'] = '按失败组的处理建议修正输入或规则，再提交新计划；已交付范围可继续使用。'
    return result


async def start_job(db, project_id, actor_id, request):
    from services.joint_preparation import start_preparation

    result = await start_preparation(db, project_id=project_id, actor_id=actor_id, name=request.name,
                                     source_datasource_id=request.source_datasource_id, plan=request.instance_derivation,
                                     key_fields=request.key_fields, idempotency_key=request.idempotency_key)
    await schedule_after_commit(db, result["run_id"])
    return with_receipt_actions(result)


async def retry_job(db, project_id, run_id):
    from services.joint_preparation import retry_preparation

    result = await retry_preparation(db, project_id=project_id, run_id=run_id)
    await schedule_after_commit(db, result["run_id"])
    return with_receipt_actions(result)


async def read_job(db, project_id, run_id, offset, limit):
    from services.joint_preparation import preparation_receipt

    if run_id <= 0 or offset < 0 or not 1 <= limit <= 100:
        raise ValueError("需要有效作业 ID、非负分页偏移和 1 至 100 的分页条数")
    result = await preparation_receipt(db, project_id=project_id, run_id=run_id, offset=offset, limit=limit)
    return with_receipt_actions(result)
