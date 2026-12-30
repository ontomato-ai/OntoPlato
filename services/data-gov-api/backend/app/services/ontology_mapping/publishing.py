"""Compile ontology mappings into a metadata-only data-sync publication plan."""

from __future__ import annotations

import hashlib
import json
import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from services.sample_source_scope import freeze_mapping_observation
from services.sample_evidence import mapping_evidence_current
from app.models import DataSource, TableSchema, ApiSourceResourceBinding, SchemaSnapshot, SourceDataRevision, OntologyVersion
from services.object_identity_stability import identity_contract_changes
from app.models.mapping_rule_canvas import (
    OntologyMappingRuleValidationRun,
    OntologyMappingRuleVersion,
)
from app.schemas.field_mapping import mapping_definition_is_inactive
from app.services.ontology_mapping.identity_contract import (
    collect_m3_identity_contract_blockers,
    identity_rule_schema_issues,
)
from app.services.mapping_value_executor import canonical_type
from services.datasource_types import (
    API_SOURCE_TYPES,
    DATABASE_SOURCE_TYPES,
    LOCAL_STRUCTURED_SOURCE_TYPES,
)
from services.api_sources.identity import normalize_api_source_identity
from services.field_type_contract import TYPE_EVIDENCE_CONTRACT, validate_mapping_type_contract
from services.mapping_rule_validation_contract import (
    dry_run_has_sample_data_condition,
    dry_run_unavailable_due_to_sample_data_condition,
    dry_run_uses_untrusted_caller_sample,
    mapping_ir_requires_dry_run,
)
from services.ontology_publish_policy import INSTANCE_IDENTITY_ADVISORY_CODES
from services.ontology_revision_service import build_mapping_bundle
from services.data_sync_publication_plan import (
    apply_release_validation_binding,
    build_publication_plan,
)
from services.mapping_source_coherence import mapping_source_coherence_blockers

logger = logging.getLogger(__name__)


def _blocker_summary(blockers: List[Dict[str, Any]]) -> Dict[str, Any]:
    groups: Dict[Tuple[str, str], Dict[str, Any]] = {}
    actions: List[str] = []
    for blocker in blockers or []:
        if not isinstance(blocker, dict):
            continue
        issue_items = [
            item for item in (blocker.get("issues") or [])
            if isinstance(item, dict)
        ]
        primary_issue = issue_items[0] if issue_items else {}
        code = str(
            blocker.get("code")
            or primary_issue.get("code")
            or "unknown_blocker"
        ).strip()
        reason = str(
            blocker.get("reason")
            or blocker.get("message")
            or primary_issue.get("message")
            or "当前数据不满足发布质量契约。"
        ).strip()
        key = (code, reason)
        group = groups.setdefault(
            key,
            {
                "code": code,
                "count": 0,
                "label": reason,
                "message": reason,
                "examples": [],
            },
        )
        group["count"] += 1
        if len(group["examples"]) < 8:
            example = {
                key: blocker.get(key)
                for key in (
                    "mapping_definition_id",
                    "relationship_key",
                    "release_candidate_id",
                    "datasource_id",
                    "table_name",
                    "source_field",
                    "field_name",
                    "target_object",
                    "target_field",
                    "target_type",
                    "mapping_ir_type",
                    "current_type",
                    "mapping_type",
                    "mapping_status",
                )
                if blocker.get(key) not in (None, "")
            }
            if example:
                group["examples"].append(example)
        for option in blocker.get("resolution_options") or []:
            if not isinstance(option, dict):
                continue
            label = str(option.get("label") or "").strip()
            if label and label not in actions:
                actions.append(label)
        issue_action = str(primary_issue.get("recommended_action") or "").strip()
        if issue_action and issue_action not in actions:
            actions.append(issue_action)
        recommendation = str(blocker.get("recommendation") or "").strip()
        if recommendation and recommendation not in actions:
            actions.append(recommendation)

    normalized_groups = list(groups.values())
    for group in normalized_groups:
        if group["code"] == "source_representation_requires_transform":
            group["label"] = "字段需要明确类型或日期转换"
            group["next_action"] = "进入数据映射，生成对应的类型/日期转换规则并完成样例试跑。"
        elif group["code"] == "source_type_evidence_conflict":
            group["label"] = "字段值域与业务类型存在冲突"
            group["next_action"] = "修正异常源值或补充能处理异常值的明确转换规则。"
        elif group["code"] == "mapping_ir_missing":
            mapping_types = {
                str(example.get("mapping_type") or "").strip().lower()
                for example in group.get("examples") or []
                if str(example.get("mapping_type") or "").strip()
            }
            if "llm_structuring" in mapping_types or "复杂" in str(group.get("message") or ""):
                group["label"] = "复杂映射规则还没有完成"
                group["next_action"] = (
                    "进入映射规则，完善复杂规则画布和样例试跑后保存；"
                    "保存 ready 规则时系统会自动编译可执行映射规则。"
                )
            elif mapping_types:
                group["label"] = "简单映射规则还没有编译"
                group["next_action"] = (
                    "进入映射规则，点击“生成全部映射规则”编译简单规则；"
                    "如涉及数值或日期，再补充明确转换并完成样例试跑。"
                )
            else:
                group["label"] = "字段映射还没有可执行规则"
                group["next_action"] = "进入映射规则，生成并保存可执行规则后重新预检。"
        elif group["code"] == "ontology_model_missing":
            group["label"] = "当前项目还没有可同步的本体模型"
            group["next_action"] = (
                "先完成本体建模并检查对象、属性和关系，再重新发起同步或 MQL 导出。"
            )
        elif group["code"] in {
            "identity_source_field_not_found",
            "identity_expression_field_not_found",
            "identity_source_schema_not_found",
            "identity_source_schema_unavailable",
        }:
            group["label"] = "对象身份规则与当前数据源结构不一致"
            group["next_action"] = (
                "回到本体建模，按当前数据源 Schema 的真实技术字段名修正对象身份规则，"
                "完成身份校验后再进入映射和同步。"
            )
        elif group["code"] in {"relationship_materialization_not_validated", "missing_relationship_materialization_driver_table"}:
            group["label"] = group["message"]
            group["next_action"] = "在工作稿检查对应关系的连接规则并重新校验。同步时选择包含有效关系校验结果的已发布版本。"
        elif group["code"] == "publication_plan_contract_invalid":
            if "重复 field_name" in str(group.get("message") or ""):
                group["label"] = "本体模型中存在重复属性字段"
                group["next_action"] = (
                    "回到本体建模，区分同名字段的业务含义，修改属性技术名或调整对象边界后再预检。"
                )
            elif "与本体属性" in str(group.get("message") or "") and "不一致" in str(group.get("message") or ""):
                group["label"] = "映射规则的目标字段名与本体属性不一致"
                group["next_action"] = (
                    "进入字段映射，重新生成并编译该映射规则（系统会按本体属性声明的字段名自动修正），"
                    "完成后重新预检。"
                )
            else:
                group["label"] = "本体模型还需要修正后才能同步"
                group["next_action"] = (
                    "回到本体建模查看具体字段或关系校验信息，修正后再重新预检。"
                )
        elif group["code"] == "mapping_ir_target_type_stale":
            group["label"] = "映射规则使用了旧的属性类型"
            group["next_action"] = "重新生成该属性的映射规则并完成真实样本验证。"
        if group.get("next_action") and group["next_action"] not in actions:
            actions.append(group["next_action"])

    total_count = sum(int(group["count"] or 0) for group in normalized_groups)
    return {
        "total_count": total_count,
        "group_count": len(normalized_groups),
        "groups": normalized_groups,
        "user_message": (
            f"发现 {total_count} 项发布前问题，当前同步已阻断。"
            if total_count
            else "发布预检未通过，当前同步已阻断。"
        ),
        "next_required_actions": actions[:5],
    }


async def _inline_lookup_capacity_issues(db, project_id, definitions):
    lookups = []
    for definition in definitions:
        if not isinstance(definition, dict) or mapping_definition_is_inactive(definition):
            continue
        ir = definition.get("_mapping_ir") or {}
        for step in ir.get("execution_plan") or []:
            if not isinstance(step, dict) or not isinstance(step.get("params"), dict):
                continue
            params = step["params"]
            if str(step.get("type") or "").strip().lower() == "lookup_map" and params.get("table") and params.get("return_field") and (params.get("match_field") or params.get("match_fields")):
                lookups.append((definition, params))
    if not lookups:
        return []
    ids = {int(params["datasource_id"]) for _, params in lookups if str(params.get("datasource_id", "")).isdigit()}
    rows = await db.execute(select(TableSchema.data_source_id, TableSchema.table_name, TableSchema.schema_name,
                                   TableSchema.table_ref, TableSchema.row_count).join(
        DataSource, DataSource.id == TableSchema.data_source_id).where(
        DataSource.project_id == project_id, TableSchema.data_source_id.in_(ids)))
    by_table = {}
    for ds, table, schema, ref, count in rows:
        by_table.setdefault((str(ds), table), []).append((schema, ref, count))
    issues = []
    for definition, params in lookups:
        table = params["table"]
        counts = [count for schema, ref, count in by_table.get((str(params.get("datasource_id")), table), [])
                  if (not params.get("schema_name") or schema == params["schema_name"])
                  and (not params.get("table_ref") or ref == params["table_ref"])]
        if len(counts) == 1 and (counts[0] or 0) > 100_000:
            issues.append(_normalize_release_issue({
                "code": "inline_lookup_capacity_exceeded", "severity": "fatal",
                "mapping_definition_id": definition.get("id"), "datasource_id": params["datasource_id"],
                "table_name": table, "field_name": params["return_field"],
                "reason": f"查表映射 {definition.get('id')} 引用了 {table}.{params['return_field']}。来源统计约 {counts[0]} 行，超过内联字典的 100000 行上限。",
                "recommendation": "核对来源统计。合并同类事实表时使用合并来源，需要关联字段时在来源侧按业务键关联，再生成候选。",
            }))
    return issues


def _mapping_ir_target_type_blockers(
    definitions: List[Dict[str, Any]],
    *,
    ignored_waiver_tokens: Any = None,
    waived_out: Optional[List[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """拒绝基于旧本体目标类型编译的可执行映射规则（被忽略的作用域同样不再阻断）。"""

    from services.ontology_governance_dispositions import is_waived

    blockers: List[Dict[str, Any]] = []
    for definition in definitions or []:
        if not isinstance(definition, dict) or mapping_definition_is_inactive(definition):
            continue
        mapping_ir = (
            definition.get("_mapping_ir")
            if isinstance(definition.get("_mapping_ir"), dict)
            else {}
        )
        if not mapping_ir:
            continue
        semantic_mapping = (
            definition.get("semantic_mapping")
            if isinstance(definition.get("semantic_mapping"), dict)
            else {}
        )
        mapping_type = str(
            mapping_ir.get("mapping_type")
            or semantic_mapping.get("mapping_type")
            or ""
        ).strip().lower()
        if mapping_type == "identity":
            continue
        target = (
            definition.get("target")
            if isinstance(definition.get("target"), dict)
            else {}
        )
        target_ref = (
            mapping_ir.get("target_ref")
            if isinstance(mapping_ir.get("target_ref"), dict)
            else {}
        )
        current_type = canonical_type(
            target.get("target_type_final")
            or target.get("target_type_draft")
            or target.get("canonical_type")
        )
        mapping_ir_type = canonical_type(target_ref.get("canonical_type"))
        if not current_type or not mapping_ir_type or current_type == mapping_ir_type:
            continue
        mapping_id = str(
            definition.get("id")
            or definition.get("mapping_key")
            or definition.get("mapping_definition_id")
            or ""
        ).strip()
        target_object = str(
            target.get("class_name")
            or target_ref.get("entity_key")
            or ""
        ).strip()
        target_field = str(
            target.get("attribute_name")
            or target_ref.get("attribute_key")
            or ""
        ).strip()
        blocker_payload = {
            "code": "mapping_ir_target_type_stale",
            "severity": "high",
            "mapping_definition_id": mapping_id,
            "target_object": target_object,
            "target_field": target_field,
            "mapping_ir_type": mapping_ir_type,
            "current_type": current_type,
            "reason": (
                f"映射规则 {mapping_id} 仍按 {mapping_ir_type} 输出，"
                f"但本体属性 {target_object}.{target_field} 当前类型为 {current_type}。"
            ),
            "recommendation": "重新生成该属性的映射规则并完成真实样本验证。",
            "sync_policy": "block_stale_mapping_ir",
            "sync_handling": "hard_blocked",
            "sync_decision": "block",
        }
        if is_waived(ignored_waiver_tokens, blocker_payload):
            if waived_out is not None:
                waived_out.append(blocker_payload)
            continue
        blockers.append(blocker_payload)
    return blockers


class MappingPublishBlockedError(ValueError):
    """A deterministic mapping contract issue blocked publication planning."""

    code = "mapping_publish_blocked"
    stage = "mapping_publish_preflight"

    def __init__(
        self,
        *,
        project_id: int,
        publish_namespace: Optional[str],
        message: str,
        blockers: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        self.project_id = int(project_id)
        self.publish_namespace = str(publish_namespace or "").strip() or None
        self.blockers = [
            dict(item) for item in (blockers or []) if isinstance(item, dict)
        ]
        super().__init__(str(message or "映射发布条件不满足"))

    def to_detail(self) -> Dict[str, Any]:
        summary = _blocker_summary(self.blockers)
        return {
            "code": self.code,
            "stage": self.stage,
            "message": str(self),
            "project_id": self.project_id,
            "publish_namespace": self.publish_namespace,
            "blockers": self.blockers,
            "blocker_summary": summary,
            "next_required_actions": summary["next_required_actions"],
            "retryable": False,
        }


async def _load_ignored_waiver_tokens_safe(db: Any, *, project_id: int) -> Any:
    """读用户忽略作用域；读不到按「没有忽略」处理（保守：该阻断的继续阻断）。"""

    from services.ontology_governance_dispositions import load_ignored_waiver_tokens

    try:
        return await load_ignored_waiver_tokens(db, project_id=project_id)
    except Exception as exc:  # noqa: BLE001 - 豁免是可选增强，不能因此拦住发布
        logger.warning("读取忽略处置失败，按未忽略处理：%s", exc)
        return set()


def _mapping_rule_blockers(
    definitions: List[Dict[str, Any]],
    *,
    ignored_waiver_tokens: Any = None,
    waived_out: Optional[List[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """规则级发布阻断项。

    ``ignored_waiver_tokens`` 是治理待办里被用户忽略的作用域（泛化口径，2026-09-21）：
    命中的阻断项不再阻断，改为放进 ``waived_out``（发布侧只作提示/审计），其余照常阻断。
    """

    from services.ontology_governance_dispositions import is_waived

    blockers: List[Dict[str, Any]] = []

    def emit(blocker: Dict[str, Any]) -> None:
        """忽略过的阻断项不再阻断：转成 waived 提示（发布侧只提示/审计）。"""

        if is_waived(ignored_waiver_tokens, blocker):
            if waived_out is not None:
                waived_out.append(blocker)
            return
        blockers.append(blocker)

    for item in definitions:
        if not isinstance(item, dict):
            continue
        if mapping_definition_is_inactive(item):
            continue
        mapping_definition_id = item.get("id") or item.get("mapping_definition_id")
        mapping_ir = item.get("_mapping_ir") if isinstance(item.get("_mapping_ir"), dict) else {}
        if not mapping_ir:
            source = item.get("source") if isinstance(item.get("source"), dict) else {}
            source_references = _mapping_source_references(item)
            primary_source = source_references[0] if source_references else source
            target = item.get("target") if isinstance(item.get("target"), dict) else {}
            semantic = (
                item.get("semantic_mapping")
                if isinstance(item.get("semantic_mapping"), dict)
                else {}
            )
            mapping_type = str(
                semantic.get("mapping_type")
                or item.get("mapping_type")
                or "direct"
            ).strip().lower() or "direct"
            # ``mapping_disposition`` intentionally collapses historical
            # workflow labels to the two runtime dispositions (ignored and
            # unresolved). Blocker diagnostics still need the original label
            # so operators can tell whether a missing executable rule came from a draft or
            # a previously confirmed mapping.
            mapping_status = str(
                item.get("_mapping_rule_status") or item.get("status") or ""
            ).strip() or None
            target_object = str(
                target.get("class_name")
                or target.get("entity_key")
                or target.get("class_alias")
                or ""
            ).strip()
            target_field = str(
                target.get("attribute_name")
                or target.get("attr_key")
                or target.get("attribute_alias")
                or ""
            ).strip()
            table_name = str(
                primary_source.get("table_name")
                or primary_source.get("table")
                or ""
            ).strip()
            source_field = str(
                primary_source.get("field_name")
                or primary_source.get("field")
                or ""
            ).strip()
            try:
                datasource_id = int(primary_source.get("datasource_id") or 0) or None
            except (TypeError, ValueError):
                datasource_id = None
            if mapping_type in {"llm_structuring", "split", "merge", "enum_map", "lookup_map", "expression", "compute"}:
                reason = (
                    "该字段映射属于复杂或文本结构化规则，目前只有字段对应关系，"
                    "还没有保存可执行的规则画布和可执行映射规则。"
                )
                recommendation = (
                    "进入映射规则，完善复杂规则画布和样例试跑后保存；"
                    "保存 ready 规则时系统会自动编译可执行映射规则。"
                )
            else:
                reason = (
                    "该字段映射已保存，但还没有可执行的规则版本；"
                    "同步端无法确定来源读取、类型转换和目标写入方式。"
                )
                recommendation = (
                    "进入映射规则，点击“生成全部映射规则”编译简单规则；"
                    "如涉及数值或日期，再补充明确转换并完成样例试跑。"
                )
            issue_items = item.get("_mapping_rule_issues")
            if not isinstance(issue_items, list) or not issue_items:
                issue_items = [{
                    "code": "mapping_ir_missing",
                    "message": "缺少已就绪或已发布的可执行映射规则。",
                    "recommended_action": recommendation,
                }]
            emit({
                "code": "mapping_ir_missing",
                "severity": "high",
                "mapping_definition_id": mapping_definition_id,
                "datasource_id": datasource_id,
                "table_name": table_name or None,
                "field_name": source_field or None,
                "source_field": source_field or None,
                "target_object": target_object or None,
                "target_field": target_field or None,
                "target_type": (
                    target.get("target_type_final")
                    or target.get("target_type_draft")
                    or None
                ),
                "mapping_type": mapping_type,
                "mapping_status": mapping_status,
                "reason": reason,
                "recommendation": recommendation,
                "resolution_options": [{
                    "action": (
                        "complete_mapping_rule_canvas"
                        if mapping_type in {
                            "llm_structuring",
                            "split",
                            "merge",
                            "enum_map",
                            "lookup_map",
                            "expression",
                            "compute",
                        }
                        else "compile_simple_mapping_rules"
                    ),
                    "label": recommendation,
                }],
                "issues": issue_items,
            })
            continue
        if not mapping_ir_requires_dry_run(mapping_ir):
            continue
        validation_summary = (
            item.get("_mapping_rule_validation_summary")
            if isinstance(item.get("_mapping_rule_validation_summary"), dict)
            else {}
        )
        validation_status = str(validation_summary.get("status") or "not_run").strip().lower()
        if (dry_run_uses_untrusted_caller_sample(validation_summary) or
                ((validation_status == "passed" or dry_run_has_sample_data_condition(validation_summary)) and not mapping_evidence_current(validation_summary, item.get("_mapping_rule_version_id")))):
            emit({
                "code": "mapping_rule_dry_run_provenance_unverified", "waivable": False, "blocks_data_sync": False,
                "severity": "high",
                "mapping_definition_id": mapping_definition_id,
                "reason": "未找到与此规则版本绑定的受控样例试跑证据。",
                "recommendation": "使用项目数据源中的受控样本重新执行样例试跑后重试发布。",
                "issues": [{
                    "code": "mapping_rule_dry_run_provenance_unverified",
                    "message": "调用方样本、旧版无来源记录或过期证据不能代替受控来源观察。",
                    "validation_status": validation_status,
                    "recommended_action": "省略 sample_rows，调用 apply_mapping_operations(op=dry_run) 重新执行。",
                }],
            })
            continue
        if validation_status != "passed":
            # 源里没有可读数据（空表 / 没有持久化行）导致样例试跑没跑成 → **数据条件**，只提示不阻断。
            # 与「规则还没跑过样例试跑」区分：前者是数据现状，后者才是发布前必须补的验证动作。
            if dry_run_has_sample_data_condition(validation_summary):
                sample_blocker = {
                    "code": "mapping_rule_dry_run_sample_unavailable",
                    "severity": "info",
                    # 机器可读标记：这是**数据条件**（源表空/无持久化行），不是用户忽略、也不是失败。
                    # 候选留痕按它走专门的 info 说明，不能套用「你忽略过、可重新打开」的话术。
                    "sample_data_condition": True,
                    "mapping_definition_id": mapping_definition_id,
                    "reason": (
                        "源表当前没有可用于样例试跑的数据行，样例试跑未执行（数据条件，不阻断发布）。"
                        if dry_run_unavailable_due_to_sample_data_condition(validation_summary)
                        else "当前样本全部因值条件跳过，尚未验证出转换结果（数据条件，不阻断发布）。"
                    ),
                    "recommendation": "后续有可验证样本时重新执行样例试跑；保留未验证状态，不影响本次发布与同步。",
                }
                if waived_out is not None:
                    waived_out.append(sample_blocker)
                continue
            # 「还没跑过」与「跑过没通过」分开表述：自动编译有意不跑样例试跑，
            # 把没跑过的规则说成「尚未通过」会让用户以为验证失败。
            if validation_status in {"failed", "error"}:
                dry_run_reason = "当前规则版本的样例试跑未通过。"
                dry_run_message = "当前规则版本的样例试跑未通过。"
            else:
                dry_run_reason = "当前规则版本还没有执行样例试跑。"
                dry_run_message = "当前规则版本还没有执行样例试跑。"
            code = "mapping_rule_dry_run_failed" if validation_status in {"failed", "error"} else "mapping_rule_dry_run_required"
            emit({
                "code": code,
                "severity": "warning", "blocks_data_sync": False,
                "mapping_definition_id": mapping_definition_id,
                "reason": dry_run_reason,
                "recommendation": "进入映射规则执行样例试跑，确认转换结果后重新预检。",
                "issues": [{
                    "code": code,
                    "message": dry_run_message,
                    "validation_status": validation_status,
                    "recommended_action": "调用 apply_mapping_operations(op=dry_run) 后重试发布。",
                }],
            })
    return blockers


def _relationship_materialization_blockers(
    ontology_snapshot: Dict[str, Any],
    *,
    ignored_waiver_tokens: Any = None,
    waived_out: Optional[List[Dict[str, Any]]] = None,
    candidate_collection: bool = False,
) -> List[Dict[str, Any]]:
    """关系物化类发布阻断项（被用户忽略的作用域同样不再阻断，2026-09-21 泛化口径）。"""

    from services.ontology_governance_dispositions import is_waived
    from services.relationship_validation_evidence import effective_relationship_materialization_status, relationship_validation_is_nonblocking

    blockers: List[Dict[str, Any]] = []

    def emit(blocker: Dict[str, Any]) -> None:
        if is_waived(ignored_waiver_tokens, blocker):
            if waived_out is not None:
                waived_out.append(blocker)
            return
        blockers.append(blocker)
    blockers: List[Dict[str, Any]] = []
    relationships = (
        ontology_snapshot.get("relationships")
        or ontology_snapshot.get("relations")
        or []
    )
    # 用对象中文名拼出可读的关系表述（起点 谓词 终点），避免向用户暴露技术标识
    alias_by_key: Dict[str, str] = {}
    for item in ontology_snapshot.get("classes") or []:
        if not isinstance(item, dict):
            continue
        key = str(item.get("class_name") or item.get("entity_key") or "").strip()
        if key:
            alias_by_key[key] = str(
                item.get("class_alias") or item.get("name_zh") or item.get("name_en") or key
            ).strip()

    STATUS_LABELS = {
        "blocked": "被阻断",
        "pending": "待校验",
        "stale": "需复核",
    }
    for index, relationship in enumerate(relationships):
        if not isinstance(relationship, dict):
            continue
        relationship_key = str(
            relationship.get("relationship_key")
            or relationship.get("edge_name")
            or relationship.get("relation_name")
            or f"[{index}]"
        ).strip()
        source_key = str(
            relationship.get("from_class")
            or relationship.get("source_entity_key")
            or relationship.get("source")
            or ""
        ).strip()
        target_key = str(
            relationship.get("to_class")
            or relationship.get("target_entity_key")
            or relationship.get("target")
            or ""
        ).strip()
        predicate_zh = str(
            relationship.get("predicate_zh")
            or relationship.get("edge_alias")
            or relationship_key
        ).strip()
        source_label = alias_by_key.get(source_key, source_key or "起点对象")
        target_label = alias_by_key.get(target_key, target_key or "终点对象")
        relation_label = f"{source_label} {predicate_zh} {target_label}"
        materialization_mode = str(
            relationship.get("materialization_mode") or "source_backed"
        ).strip().lower()
        definition = relationship.get('relationship_definition') or {}
        if definition and definition.get('realization') in {'deferred', 'semantic_only'}:
            continue
        if candidate_collection:
            from services.ontology_release_candidate_service import (
                frozen_relationship_contract_issues,
                release_issue_is_publish_advisory,
            )

            contract_issues = [
                issue for issue in frozen_relationship_contract_issues(relationship)
                if not release_issue_is_publish_advisory(issue)
            ]
            if contract_issues:
                emit({
                    "code": "relationship_materialization_contract_invalid",
                    "relationship_key": relationship_key,
                    "reason": f"关系「{relation_label}」的已声明生成规则存在契约错误。",
                    "details": {"issues": contract_issues},
                })
        if definition and definition.get('realization') == 'materialize':
            compilation = relationship.get('relationship_compilation') or {}
            if compilation.get('status') != 'ready' or compilation.get('dependencies'):
                emit({'code': 'relationship_definition_binding_pending', 'relationship_key': relationship_key,
                    'reason': f'关系「{relation_label}」的实例生成尚待绑定或编译。',
                    'dependencies': compilation.get('dependencies') or []})
                continue
        if materialization_mode == "semantic_only":
            continue
        materialization_status = effective_relationship_materialization_status(relationship)
        # Persisted source-backed relationships always carry an explicit
        # lifecycle state. Missing state is an unvalidated relation and must
        # fail closed even when a materialization driver happens to exist.
        if materialization_status != "validated" and not relationship_validation_is_nonblocking(relationship):
            status_label = STATUS_LABELS.get(
                materialization_status,
                materialization_status or "未校验",
            )
            emit({
                "code": "relationship_materialization_not_validated",
                "relationship_key": relationship_key,
                "predicate_zh": predicate_zh,
                "source": source_key,
                "target": target_key,
                "reason": (
                    f"关系「{relation_label}」的来源数据物化{status_label}："
                    "需要先完成来源数据校验，通过后才能生成这条关系的数据。"
                ),
                "materialization_status": materialization_status,
            })
            if not candidate_collection:
                continue
        rule = (
            relationship.get("relationship_rule")
            if isinstance(relationship.get("relationship_rule"), dict)
            else {}
        )
        driver = (
            rule.get("materialization_driver")
            if isinstance(rule.get("materialization_driver"), dict)
            else {}
        )
        if str(driver.get("table") or "").strip():
            continue
        if candidate_collection and not relationship.get("relationship_rule"):
            continue
        emit({
            "code": "relationship_materialization_driver_missing",
            "relationship_key": relationship_key,
            "reason": (
                f"关系 {relationship_key} 缺少 "
                "relationship_rule.materialization_driver.table。"
            ),
        })
    return blockers


def _snapshot_entity_identity_rule(item: Dict[str, Any]) -> Dict[str, Any]:
    """Extract the identity rule for one snapshot class, tolerating both
    top-level and nested-in-``source_refs`` representations."""
    identity_rule = (
        item.get("identity_rule")
        if isinstance(item.get("identity_rule"), dict)
        else {}
    )
    if identity_rule:
        return identity_rule
    primary_key = item.get("primary_key")
    if isinstance(primary_key, dict) and primary_key:
        return primary_key
    source_refs = item.get("source_refs")
    if isinstance(source_refs, dict):
        nested = source_refs.get("identity_rule")
        if isinstance(nested, dict):
            return nested
    elif isinstance(source_refs, list):
        for ref in source_refs:
            if isinstance(ref, dict) and isinstance(ref.get("identity_rule"), dict):
                return ref["identity_rule"]
    return {}


#: 业务编码类身份字段后缀：*_code / *_no / *_sn / *_bh（与 modeling_prescan 同一口径）
_STRUCTURE_RISK_IDENTITY_SUFFIXES = ("_code", "_no", "_sn", "_bh")


def _ontology_structure_risk_issue(snapshot: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """发布前结构体检（warning，不阻断）：只读已冻结快照，覆盖三类事实。

    与建模侧（``modeling_prescan`` 的 ``A_*`` 信号、直映提案的 ``structure_review``）
    同一批判据的**发布侧镜像**：这里不查数据源 Schema，只读快照里看得见的事实——

    1. 关系基数未声明（快照里 ``cardinality`` 为空）；
    2. 关系数达到规模却一条 ``many_to_many`` 都没有（多对多可能被压成单值外键）；
    3. 对象身份键用的是业务编码（``*_code``/``*_no`` 等，编码重编会让关系端点失配）。

    刻意做成**一条**汇总 issue：发布检查是给人看的结论清单，不是逐条刷屏的告警流。
    """

    relationships = snapshot.get("relationships")
    if not isinstance(relationships, list):
        return None
    from services.ontology_cardinality import normalize_cardinality

    total = 0
    missing_cardinality = 0
    many_to_many = 0
    for item in relationships:
        if not isinstance(item, dict):
            continue
        total += 1
        cardinality = normalize_cardinality(item.get("cardinality"))
        if not cardinality:
            missing_cardinality += 1
        elif cardinality == "many_to_many":
            many_to_many += 1

    code_identity_fields: list[str] = []
    classes = snapshot.get("classes") or snapshot.get("entities") or []
    for item in classes if isinstance(classes, list) else []:
        if not isinstance(item, dict):
            continue
        identity_rule = _snapshot_entity_identity_rule(item)
        fields = identity_rule.get("source_key_fields") or identity_rule.get("source_columns") or []
        for field in fields if isinstance(fields, list) else []:
            name = str(field or "").strip().lower()
            if name and name.endswith(_STRUCTURE_RISK_IDENTITY_SUFFIXES):
                code_identity_fields.append(name)
                break

    signals: List[str] = []
    if missing_cardinality:
        signals.append(f"{missing_cardinality} 条关系未声明基数")
    if total >= 10 and many_to_many == 0:
        signals.append(
            f"{total} 条关系没有任何 many_to_many（多对多语义可能被压成了单值外键）"
        )
    if code_identity_fields:
        sample = "、".join(sorted(set(code_identity_fields))[:5])
        signals.append(
            f"{len(code_identity_fields)} 个对象的身份键是业务编码（示例：{sample}）"
        )
    if not signals:
        return None
    return {
        "code": "ontology_structure_risk",
        "severity": "warning",
        "target_type": "ontology",
        "target": {"ontology_id": snapshot.get("ontology_id")},
        "reason": "本体结构体检提示：" + "；".join(signals) + "。",
        "recommendation": (
            "不阻断发布。建议逐条处置：业务编码降为业务标识、身份改用稳定列组合；"
            "关系基数按业务事实声明；多值语义用连接表/关联对象表达，不要用单值外键承载。"
        ),
    }


#: 度量口径里必须给出的两个键：没有行粒度或单位，数字就算"能算出来"也不是口径。
_MEASURE_CONTRACT_REQUIRED_KEYS = ("grain", "unit")


def _ontology_attribute_contract_issue(
    snapshot: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    """发布前属性契约体检（warning，不阻断）：度量口径完整性 + 敏感标签提示。

    快照里的属性是扁平列表（每项带 ``entity_key``）。只报告**已经声明了
    ``measure_contract`` 却不完整**的属性——没声明的不在这里刷屏（那属于"还没做度量
    建模"，不是"口径写错了"）。敏感标签同理只做数量提示，发布阻断交给下游脱敏策略。
    """

    def _as_text(value: Any) -> str:
        return str(value or "").strip()

    attributes = snapshot.get("attributes")
    if not isinstance(attributes, list):
        return None
    incomplete: List[str] = []
    sensitive: List[str] = []
    for item in attributes:
        if not isinstance(item, dict):
            continue
        label = f"{_as_text(item.get('entity_key'))}.{_as_text(item.get('attr_key'))}"
        contract = item.get("measure_contract")
        if isinstance(contract, dict) and contract:
            missing = [
                key
                for key in _MEASURE_CONTRACT_REQUIRED_KEYS
                if not _as_text(contract.get(key))
            ]
            if missing:
                incomplete.append(f"{label}（缺 {'/'.join(missing)}）")
        sensitivity = _as_text(item.get("sensitivity_label"))
        if sensitivity:
            sensitive.append(f"{label}={sensitivity}")
    signals: List[str] = []
    if incomplete:
        signals.append(
            f"{len(incomplete)} 个度量属性口径不完整：" + "、".join(incomplete[:5])
        )
    if sensitive:
        signals.append(
            f"{len(sensitive)} 个属性带敏感标签，发布前确认脱敏口径："
            + "、".join(sensitive[:5])
        )
    if not signals:
        return None
    return {
        "code": "ontology_attribute_contract_risk",
        "severity": "warning",
        "target_type": "ontology",
        "target": {"ontology_id": snapshot.get("ontology_id")},
        "reason": "属性契约体检提示：" + "；".join(signals) + "。",
        "recommendation": (
            "不阻断发布。度量属性补齐 grain（行粒度）与 unit（单位/时间基准）；"
            "带敏感标签的属性在发布前确认脱敏口径与访问范围。"
        ),
    }


def _is_document_concept_class(item: Dict[str, Any]) -> bool:
    markers: set[str] = set()
    identity_rule = _snapshot_entity_identity_rule(item)
    markers.add(str(identity_rule.get("strategy") or identity_rule.get("rule_type") or "").strip().lower())
    markers.add(str(identity_rule.get("evidence_mode") or "").strip().lower())
    source_refs = item.get("source_refs")
    refs = [source_refs] if isinstance(source_refs, dict) else source_refs
    for ref in refs or []:
        if not isinstance(ref, dict):
            continue
        markers.add(str(ref.get("source_type") or "").strip().lower())
        markers.add(str(ref.get("datasource_type") or "").strip().lower())
        for field in ref.get("fields") or []:
            if isinstance(field, dict):
                markers.add(str(field.get("source_type") or "").strip().lower())
                markers.add(str(field.get("datasource_type") or "").strip().lower())
    return bool(markers & {"document_concept", "document_evidence", "document_source"})


def _missing_identity_rule_blockers(
    ontology_snapshot: Dict[str, Any],
    *,
    ignored_waiver_tokens: Any = None,
    waived_out: Optional[List[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """Flag source-backed objects that have no identity rule at all.

    被用户忽略的作用域同样不再阻断（2026-09-21 泛化口径）。
    """

    from services.ontology_governance_dispositions import is_waived

    blockers: List[Dict[str, Any]] = []

    def emit(blocker: Dict[str, Any]) -> None:
        if is_waived(ignored_waiver_tokens, blocker):
            if waived_out is not None:
                waived_out.append(blocker)
            return
        blockers.append(blocker)

    # Flag objects that must have an identity rule but have none at all.
    # 适用性走**唯一判据** `object_requires_identity_rule`（2026-09-21 归一化）：
    # 纯语义对象、文档概念、没有来源表的对象都不要求数据库身份（没有可物化的行），
    # 就绪度那一侧现在共用同一谓词，两处不会再各判一套。
    from services.ontology_identity_applicability import object_requires_identity_rule

    for item in ontology_snapshot.get("classes") or []:
        if not isinstance(item, dict):
            continue
        if not object_requires_identity_rule(item):
            continue
        identity = _snapshot_entity_identity_rule(item)
        if identity and (item.get('platform_identity_uid') or identity.get('object_id_algorithm') == 'object_id_v2'):
            if identity.get('needs_confirmation') or identity.get('strategy') == 'identity_unresolved':
                emit({'code': 'missing_identity_rule', 'severity': 'error', 'target_type': 'entity',
                      'target': item.get('entity_key') or item.get('class_name'),
                      'reason': '对象标识尚待确认，请核对来源和有序业务键后再同步。'})
                continue
            from services.ontology_identity_compatibility import prepare_platform_identity

            try:
                uid = item.get('platform_identity_uid') or identity.get('object_type_uid')
                expected = prepare_platform_identity(identity, uid).get('id_expression')
                if not expected or identity.get('id_expression') != expected:
                    raise ValueError('对象身份表达式与 v2 身份字段不一致')
            except (TypeError, ValueError) as exc:
                blockers.append({
                    'code': 'invalid_platform_identity', 'severity': 'error', 'target_type': 'entity',
                    'target': item.get('entity_key') or item.get('class_name'),
                    'reason': str(exc), 'recommendation': '修正对象身份规则后重新生成发布候选。',
                })
            continue
        if (
            identity.get("source_key_fields") or identity.get("source_columns")
        ) and str(identity.get("id_expression") or "").strip() and identity.get("needs_confirmation") is not True:
            continue
        entity_key = str(
            item.get("entity_key")
            or item.get("class_name")
            or item.get("name_en")
            or ""
        ).strip()
        entity_name = str(
            item.get("name_zh")
            or item.get("class_alias")
            or item.get("name_en")
            or entity_key
        ).strip()
        emit({
            "code": "missing_identity_rule",
            "severity": "error",
            "target_type": "entity",
            "target": entity_key,
            "reason": (
                f"对象“{entity_name}”引用来源表但缺少可复现的身份规则，暂不写入其对象实例。"
            ),
            "recommendation": "如需同步该对象的实例，请在对象身份与来源中补齐唯一标识。",
        })
    return blockers


async def _mapping_type_loss_issues(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int,
) -> List[Dict[str, Any]]:
    """**类型有损提示**（2026-10-11 P1）：有损映射不阻断发布，但必须在发布检查里看得见。

    两类损失都要报出来（口径来自 `field_type_contract.type_disposition`，唯一实现）：
    - **源侧**：来源列的原始类型处置为 `lossy` / `excluded`（如 `jsonb` 结构降级、`timestamptz` 丢时区、
      `bytea` 二进制不适合按文本同步）；
    - **目标侧**：本体属性是 `decimal` —— M3 目标端按浮点保存，**精度可能降低**（来源侧可能完全正常）。

    `severity` 用 `warning`：`classify_quality_status` 只认 fatal/error，确认发布也只要求
    severity=error 的 finding 被豁免覆盖 ⇒ 这些提示**不阻断**，也不需要在治理待办里处理。
    """

    from app.models import OntologyAttribute, OntologyFieldMapping
    from services.field_type_contract import canonical_governance_type, type_disposition
    from services.type_contract_self_heal import (
        _find_column,
        _mapping_source_refs,
        load_schema_alias_index,
    )

    mappings = (
        await db.execute(
            select(OntologyFieldMapping).where(
                OntologyFieldMapping.project_id == int(project_id),
                OntologyFieldMapping.ontology_id == int(ontology_id),
            )
        )
    ).scalars().all()
    if not mappings:
        return []

    attribute_ids = {int(row.attribute_id) for row in mappings if getattr(row, "attribute_id", None)}
    attributes: Dict[int, Any] = {}
    if attribute_ids:
        rows = (
            await db.execute(select(OntologyAttribute).where(OntologyAttribute.id.in_(sorted(attribute_ids))))
        ).scalars().all()
        attributes = {int(row.id): row for row in rows if getattr(row, "id", None)}

    column_cache = {}
    schema_index = await load_schema_alias_index(
        db,
        datasource_ids={
            int(getattr(row, "datasource_id", 0) or 0) for row in mappings if getattr(row, "datasource_id", None)
        },
    )

    issues: List[Dict[str, Any]] = []
    seen: set[tuple] = set()

    def push(payload: Dict[str, Any], *, key: tuple) -> None:
        if key in seen:
            return
        seen.add(key)
        issues.append(payload)

    for mapping in mappings:
        definition_id = str(getattr(mapping, "mapping_key", "") or "").strip()
        attribute = attributes.get(int(getattr(mapping, "attribute_id", 0) or 0))
        target_type = canonical_governance_type(getattr(attribute, "data_type", "") if attribute else "")
        table_name = str(getattr(mapping, "table_name", "") or "")
        field_name = str(getattr(mapping, "field_name", "") or "")
        # ① 目标侧：decimal → M3 double（精度）
        if target_type == "decimal":
            push({
                "code": "lossy_numeric_precision",
                "severity": "warning",
                "mapping_definition_id": definition_id,
                "table_name": table_name,
                "field_name": field_name,
                "target_type": "decimal",
                "applicable_target_types": ["m3"],
                "target_field": str(getattr(attribute, "name_en", "") or ""),
                "reason": "若同步到 M3，decimal 会按 double 保存，小数精度可能降低。",
                "recommendation": "仅对 M3 的浮点存储评估精度损失；数据库目标按该目标的实际 DECIMAL precision/scale 和落库值核对。",
                "blocks_version_publish": False,
                "blocks_data_sync": False,
                "waivable": True,
            }, key=("decimal", definition_id or f"{table_name}.{field_name}"))
        # ② 源侧：来源列原始类型的处置
        for ref in _mapping_source_refs(mapping):
            found = _find_column(
                schemas_by_alias=schema_index, column_cache=column_cache,
                datasource_id=int(ref["datasource_id"]),
                table_name=str(ref["table_name"]),
                field_name=str(ref["field_name"]),
            )
            if found is None:
                continue
            _schema, _index, column = found
            raw_type = str(column.get("type") or column.get("physical_type") or column.get("data_type") or "")
            if target_type == "decimal" and raw_type.split("(", 1)[0].strip().lower() in {"decimal", "numeric", "money", "smallmoney"}:
                # Exact source -> exact governance value is not source-side
                # corruption. M3's optional float projection is scoped above;
                # SQL precision/scale are checked against the actual target.
                continue
            disposition = type_disposition(raw_type)
            kind = str(disposition.get("disposition") or "")
            if kind not in ("lossy", "excluded"):
                continue
            push({
                "code": "lossy_source_type" if kind == "lossy" else "source_type_not_syncable",
                "severity": "warning",
                "mapping_definition_id": definition_id,
                "datasource_id": int(ref["datasource_id"]),
                "table_name": str(ref["table_name"]),
                "field_name": str(ref["field_name"]),
                "source_type": raw_type,
                "target_type": target_type,
                "reason": f"来源字段类型 {raw_type or '未识别'}：{disposition.get('note') or '存在已知损失'}",
                "recommendation": (
                    "结构类建议在映射里「展开为多个属性」；二进制/大对象建议标记为「不参与同步」；"
                    "其余可接受损失的场景请确认后继续。"
                ),
                "blocks_version_publish": False,
                "blocks_data_sync": False,
                "waivable": True,
            }, key=(kind, definition_id or f"{table_name}.{field_name}", raw_type))

    return issues


async def _collect_mapping_coverage_blockers(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int,
    ignored_waiver_tokens: Any = None,
    waived_out: Optional[List[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """Report inventory gaps. Ordinary unhandled fields do not block any stage."""
    try:
        from services.ontology_workbench_coverage import build_workbench_coverage_summary

        summary = await build_workbench_coverage_summary(
            db,
            project_id=int(project_id),
            ontology_id=int(ontology_id),
        )
    except Exception:
        return []
    source_coverage = summary.get("source_coverage") or {}
    total = int(source_coverage.get("total_field_count") or 0)
    mapped = int(source_coverage.get("mapped_field_count") or 0)
    ignored = int(source_coverage.get("ignored_field_count") or 0)
    unresolved = int(source_coverage.get("unresolved_field_count") or 0)
    handled = int(source_coverage.get("handled_field_count") or 0)
    unhandled = max(total - handled, 0)
    if not total or unhandled <= 0:
        return []
    unhandled_tables = summary.get("unhandled_table_coverage") or []
    missing_field_examples = [
        {
            "datasource_id": item.get("datasource_id"),
            "table_name": item.get("table_name"),
            "field_name": item.get("field_name"),
        }
        for item in (summary.get("coverage_gaps") or [])
        if isinstance(item, dict) and item.get("category") == "源字段未处理"
    ][:100]
    # 表级作用域（给门禁用，与给人看的 unhandled_tables 分开）：聚合项没有字段明细时
    # （examples 为空）也能被"忽略某张表没建模"豁免，不再只能靠字段级 token 比对。
    scope_source_tables = [
        {
            "datasource_id": item.get("datasource_id"),
            "table_name": item.get("table_name"),
        }
        for item in (unhandled_tables or [])
        if isinstance(item, dict) and str(item.get("table_name") or "").strip()
    ][:100]
    coverage_blocker = {
        "code": "source_field_coverage_incomplete",
        "severity": "warning",
        "blocks_data_sync": False,
        "blocks_version_publish": False,
        "target_type": "ontology",
        "target": {"ontology_id": int(ontology_id)},
        "reason": (
            f"字段映射覆盖不完整：{total} 个来源字段中，已映射 {mapped}、"
            f"忽略 {ignored}、未解决 {unresolved}、未处置 {unhandled}。"
        ),
        "recommendation": "按需记录去向；普通源字段可延期，身份键、关系键和必填映射单独检查。",
        "action_key": "mapping",
        "scope_source_tables": scope_source_tables,
        # 字段级作用域**显式**给一份：候选冻结时只投影白名单字段（不含 `details`），
        # 只靠 `details.missing_field_examples` 会让这条聚合项在发布之后丢失作用域
        # → "待办已忽略、同步仍拦"（真机 2026-09-21 ⑭）。
        "scope_source_fields": [
            {
                "datasource_id": item.get("datasource_id"),
                "table_name": item.get("table_name"),
                "field_name": item.get("field_name"),
            }
            for item in missing_field_examples
        ],
        "details": {
            "total_field_count": total,
            "mapped_field_count": mapped,
            "ignored_field_count": ignored,
            "unresolved_field_count": unresolved,
            "unhandled_field_count": unhandled,
            "unhandled_tables": list(unhandled_tables)[:50],
            "missing_field_examples": missing_field_examples,
        },
    }
    # 忽略口径（2026-09-21 用户拍板 ⑦，后续收口"空明细"尾巴）：
    # **走通用作用域比对**（`is_waived` → `blocker_tokens`，任一条命中即豁免），与其它所有门禁同一套：
    # - 字段级：`details.missing_field_examples` → `source:<数据源>.<表>.<字段>`；
    # - 表级：`scope_source_tables` → `source_table:<数据源>.<表>`（examples 被截断或为空时仍能命中）。
    # 为什么不能要求"全量命中"：examples 截断到 100 条，而待办的忽略记录按它自己那份清单落 token，
    # 两边截断/顺序不一致时永远凑不齐 → 用户"待办里明明忽略了、生成候选还被拦住"。
    # 放宽的代价（已知并接受）：只忽略过某张表/某个字段的其它问题也会顺带豁免这条聚合项。
    try:
        from services.ontology_governance_dispositions import is_waived

        if is_waived(ignored_waiver_tokens, coverage_blocker):
            if waived_out is not None:
                waived_out.append(coverage_blocker)
            return []
    except Exception:  # noqa: BLE001 - 豁免判断失败不改变原有阻断行为
        pass
    return [coverage_blocker]


def _column_aliases(column: Dict[str, Any]) -> set[str]:
    source_ref = (
        column.get("source_ref")
        if isinstance(column.get("source_ref"), dict)
        else {}
    )
    return {
        text
        for text in (
            str(value or "").strip().casefold()
            for value in (
                column.get("name"),
                column.get("field_name"),
                column.get("column_name"),
                column.get("key"),
                source_ref.get("original_name"),
            )
        )
        if text
    }


def _schema_aliases(schema: TableSchema) -> set[str]:
    return {
        text
        for text in (
            str(value or "").strip().casefold()
            for value in (
                schema.table_name,
                f"{schema.schema_name}.{schema.table_name}" if schema.schema_name else "",
                schema.table_ref,
                f"{schema.schema_name}.{schema.table_ref}" if schema.schema_name and schema.table_ref else "",
                schema.table_comment,
            )
        )
        if text
    }


def _mapping_source_references(item: Dict[str, Any]) -> List[Dict[str, Any]]:
    primary = item.get("source") if isinstance(item.get("source"), dict) else {}
    candidates: List[Dict[str, Any]] = []
    if primary:
        candidates.append(primary)
    candidates.extend(
        source
        for source in (item.get("source_fields") or [])
        if isinstance(source, dict)
    )
    mapping_ir = item.get("_mapping_ir") if isinstance(item.get("_mapping_ir"), dict) else {}
    candidates.extend(
        source
        for source in (mapping_ir.get("source_refs") or [])
        if isinstance(source, dict)
    )
    for step in mapping_ir.get("execution_plan") or []:
        if not isinstance(step, dict):
            continue
        candidates.extend(
            source
            for source in (step.get("input_refs") or [])
            if isinstance(source, dict)
        )

    references: List[Dict[str, Any]] = []
    seen: set[Tuple[int, str, str]] = set()
    for candidate in candidates:
        try:
            datasource_id = int(
                candidate.get("datasource_id")
                or candidate.get("datasourceId")
                or primary.get("datasource_id")
                or 0
            )
        except (TypeError, ValueError):
            continue
        table_name = str(
            candidate.get("table_name")
            or candidate.get("tableName")
            or candidate.get("table")
            or primary.get("table_name")
            or ""
        ).strip()
        field_name = str(
            candidate.get("field_name")
            or candidate.get("fieldName")
            or candidate.get("field")
            or ""
        ).strip()
        if datasource_id <= 0 or not table_name or not field_name:
            continue
        key = (datasource_id, table_name.casefold(), field_name.casefold())
        if key in seen:
            continue
        seen.add(key)
        references.append({
            **candidate,
            "datasource_id": datasource_id,
            "datasource_type": candidate.get("datasource_type") or primary.get("datasource_type"),
            "table_name": table_name,
            "field_name": field_name,
        })
    return references


class OntologyMappingPublishingMixin:
    """编译持久化本体和可执行映射规则事实，供数据同步使用。"""

    async def _identity_source_schema_blockers(
        self,
        db: AsyncSession,
        *,
        project_id: int,
        ontology_snapshot: Dict[str, Any],
    ) -> List[Dict[str, Any]]:
        """Check persisted object identity rules against the current project Schema."""
        identity_items = [
            item
            for item in ontology_snapshot.get("classes") or []
            if isinstance(item, dict)
            and (
                isinstance(item.get("identity_rule"), dict)
                or isinstance(item.get("primary_key"), dict)
            )
        ]
        if not identity_items:
            return []
        schema_rows = await db.execute(
            select(TableSchema, DataSource)
            .join(DataSource, DataSource.id == TableSchema.data_source_id)
            .where(DataSource.project_id == int(project_id))
        )
        schema_records: list[dict[str, Any]] = []
        for schema, datasource in schema_rows.all():
            raw_columns = schema.columns or []
            if isinstance(raw_columns, dict):
                raw_columns = raw_columns.get("columns") or raw_columns.get("fields") or []
            # 目标 ⑧：来源对象种类供 `execution_mode=derived` 判"来源必须是数据集/派生定义"
            # （与 `app/api/data_access/support/serializers.py` 的表出参同口径）。
            schema_metadata = getattr(schema, "semantic_metadata", None)
            schema_metadata = (
                schema_metadata if isinstance(schema_metadata, dict) else {}
            )
            schema_records.append(
                {
                    "datasource_id": int(datasource.id),
                    "source_object_kind": str(
                        schema_metadata.get("source_object_kind") or ""
                    ).strip().casefold(),
                    "table_aliases": {
                        str(value).strip().casefold()
                        for value in (
                            schema.table_name,
                            schema.table_ref,
                            f"{schema.schema_name}.{schema.table_name}"
                            if schema.schema_name
                            else "",
                        )
                        if str(value or "").strip()
                    },
                    "field_names": {
                        str(
                            column.get("name")
                            or column.get("field_name")
                            or column.get("column_name")
                            or column.get("field")
                            or column.get("key")
                            or ""
                        ).strip().casefold()
                        for column in raw_columns
                        if isinstance(column, dict)
                        and str(
                            column.get("name")
                            or column.get("field_name")
                            or column.get("column_name")
                            or column.get("field")
                            or column.get("key")
                            or ""
                        ).strip()
                    },
                }
            )

        blockers: List[Dict[str, Any]] = []
        for item in identity_items:
            if not isinstance(item, dict):
                continue
            identity_rule = (
                dict(item.get("identity_rule"))
                if isinstance(item.get("identity_rule"), dict)
                else dict(item.get("primary_key"))
                if isinstance(item.get("primary_key"), dict)
                else {}
            )
            if not identity_rule:
                continue
            source_refs = item.get("source_refs") or []
            source_refs = [source_refs] if isinstance(source_refs, dict) else source_refs
            for ref in source_refs if isinstance(source_refs, list) else []:
                if not isinstance(ref, dict):
                    continue
                table_name = str(
                    ref.get("table_name")
                    or ref.get("table")
                    or ""
                ).strip()
                primary_table = str(
                    identity_rule.get("primary_source_table") or ""
                ).strip()
                if table_name and (
                    not primary_table
                    or table_name.casefold() == primary_table.casefold()
                ):
                    if not identity_rule.get("datasource_id") and ref.get("datasource_id"):
                        identity_rule["datasource_id"] = ref.get("datasource_id")
                    break
            entity_key = str(
                item.get("entity_key")
                or item.get("class_name")
                or item.get("name_en")
                or ""
            ).strip()
            entity_name = str(
                item.get("name_zh")
                or item.get("class_alias")
                or item.get("name_en")
                or entity_key
            ).strip()
            blockers.extend(
                {
                    **issue,
                    "severity": "high",
                    "sync_policy": "block_invalid_mapping_publish_contract",
                    "sync_handling": "hard_blocked",
                    "sync_decision": "exclude",
                }
                for issue in identity_rule_schema_issues(
                    identity_rule,
                    schema_records=schema_records,
                    require_schema_evidence=True,
                    source_refs=item.get("source_refs"),
                    entity_key=entity_key,
                    entity_name=entity_name,
                    # 作用域事实（2026-09-21 口径归一化）：target 必须是**实体键**，与完成校验
                    # （`_issue(target_type="entity", target=entity_key)`）、`_missing_identity_rule_blockers`、
                    # 同步预检同一形状。此前这里传的是整个 class 字典 → 推出垃圾 token，
                    # 治理待办里忽略该对象后发布侧仍照拦（两步之间的口径漂移）。
                    target=entity_key,
                )
            )
        return blockers

    async def _attach_latest_mapping_rule_ir(
        self,
        db: AsyncSession,
        *,
        project_id: int,
        ontology_id: Optional[int],
        definitions: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        if not ontology_id:
            return definitions
        definition_ids = [
            str(
                item.get("id") or item.get("mapping_definition_id") or ""
            ).strip()
            for item in definitions or []
            if isinstance(item, dict)
            and str(
                item.get("id") or item.get("mapping_definition_id") or ""
            ).strip()
        ]
        if not definition_ids:
            return definitions
        rows = await db.execute(
            select(OntologyMappingRuleVersion)
            .distinct(OntologyMappingRuleVersion.mapping_definition_id)
            .where(
                OntologyMappingRuleVersion.project_id == project_id,
                OntologyMappingRuleVersion.ontology_id == ontology_id,
                OntologyMappingRuleVersion.mapping_definition_id.in_(definition_ids),
            )
            .order_by(
                OntologyMappingRuleVersion.mapping_definition_id.asc(),
                OntologyMappingRuleVersion.version_no.desc(),
                OntologyMappingRuleVersion.id.desc(),
            )
        )
        latest_versions: Dict[str, OntologyMappingRuleVersion] = {}
        for version in rows.scalars().all():
            definition_id = str(version.mapping_definition_id or "").strip()
            if definition_id and definition_id not in latest_versions:
                latest_versions[definition_id] = version
        executable_versions = {
            definition_id: version
            for definition_id, version in latest_versions.items()
            if str(version.status or "").strip().lower() in {"ready", "published"}
        }
        if not latest_versions:
            return definitions

        latest_validation_by_version: Dict[int, OntologyMappingRuleValidationRun] = {}
        if executable_versions:
            validation_rows = await db.execute(
                select(OntologyMappingRuleValidationRun)
                .distinct(OntologyMappingRuleValidationRun.rule_version_id)
                .where(
                    OntologyMappingRuleValidationRun.rule_version_id.in_(
                        [version.id for version in executable_versions.values()]
                    ),
                    OntologyMappingRuleValidationRun.run_type == "dry_run",
                )
                .order_by(
                    OntologyMappingRuleValidationRun.rule_version_id.asc(),
                    OntologyMappingRuleValidationRun.created_at.desc(),
                    OntologyMappingRuleValidationRun.id.desc(),
                )
            )
            for run in validation_rows.scalars().all():
                latest_validation_by_version.setdefault(int(run.rule_version_id), run)

        from app.services.mapping_rule_canvas_service import (
            mapping_rule_canvas_service,
        )

        scope_cache = {}
        attached: List[Dict[str, Any]] = []
        for item in definitions or []:
            if not isinstance(item, dict):
                attached.append(item)
                continue
            definition_id = str(
                item.get("id") or item.get("mapping_definition_id") or ""
            ).strip()
            version = latest_versions.get(definition_id)
            if version is None:
                attached.append(item)
                continue
            if str(version.status or "").strip().lower() not in {"ready", "published"}:
                next_item = dict(item)
                next_item["_mapping_rule_version_id"] = version.id
                next_item["_mapping_rule_status"] = version.status
                next_item["_mapping_rule_issues"] = [{
                    "code": "mapping_rule_version_not_executable",
                    "message": (
                        f"最新映射规则版本状态为 {version.status or 'unknown'}，"
                        "尚不可执行。"
                    ),
                    "recommended_action": "完成规则重新确认并保存可执行版本后再发布。",
                }]
                attached.append(next_item)
                continue
            snapshot = version.ir_snapshot or {}
            mapping_ir = (
                snapshot.get("mapping_ir")
                if isinstance(snapshot.get("mapping_ir"), dict)
                else {}
            )
            if not mapping_ir:
                attached.append(item)
                continue
            next_item = dict(item)
            contract_issues = mapping_rule_canvas_service.mapping_ir_contract_issues(
                mapping_ir
            )
            if contract_issues:
                next_item["_mapping_rule_issues"] = contract_issues
                attached.append(next_item)
                continue
            next_item["_mapping_ir"] = mapping_ir
            if snapshot.get("restored_from_rule_version_id"):
                next_item["_restored_from_rule_version_id"] = snapshot["restored_from_rule_version_id"]
            next_item["_mapping_rule_version_id"] = version.id
            next_item["_mapping_rule_status"] = version.status
            validation_run = latest_validation_by_version.get(int(version.id))
            validation_summary = (
                dict(validation_run.summary)
                if validation_run is not None
                and isinstance(validation_run.summary, dict)
                else {}
            )
            if validation_run is not None:
                run_status = str(validation_run.status or "not_run").strip().lower()
                summary_status = str(
                    validation_summary.get("status") or run_status
                ).strip().lower()
                validation_summary["status"] = (
                    "passed"
                    if run_status == "passed" and summary_status == "passed"
                    else (summary_status if run_status == "passed" else run_status) or "not_run"
                )
            next_item["_mapping_rule_validation_summary"] = await freeze_mapping_observation(db, project_id, version.id, validation_summary, scope_cache)
            next_item["_mapping_rule_source_hash"] = (
                snapshot.get("source_hash") or mapping_ir.get("source_hash")
            )
            attached.append(next_item)
        return attached

    @staticmethod
    def _require_executable_mapping_rules(
        definitions: List[Dict[str, Any]],
    ) -> None:
        blockers = _mapping_rule_blockers(definitions)
        if not blockers:
            return
        sample_ids = ", ".join(
            str(item.get("mapping_definition_id") or "unknown")
            for item in blockers[:10]
        )
        raise ValueError(
            f"执行被阻止：{len(blockers)} 个字段映射缺少可执行映射规则"
            f"（{sample_ids}）。请先完成简单规则批量编译或复杂规则画布保存。"
        )

    @staticmethod
    def _build_runtime_mapping_snapshot(
        definitions: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        rules: List[Dict[str, Any]] = []
        mapping_type_counts: Dict[str, int] = {}
        ready_rule_count = 0
        transformation_rule_count = 0
        for item in definitions or []:
            if not isinstance(item, dict):
                continue
            if mapping_definition_is_inactive(item):
                continue
            mapping_ir = (
                item.get("_mapping_ir")
                if isinstance(item.get("_mapping_ir"), dict)
                else {}
            )
            mapping_type = str(
                mapping_ir.get("mapping_type")
                or item.get("mapping_type")
                or "unknown"
            ).strip().lower() or "unknown"
            mapping_type_counts[mapping_type] = (
                mapping_type_counts.get(mapping_type, 0) + 1
            )
            if mapping_ir:
                ready_rule_count += 1
            execution_plan = (
                mapping_ir.get("execution_plan")
                if isinstance(mapping_ir.get("execution_plan"), list)
                else []
            )
            if execution_plan or mapping_type not in {"direct", "identity"}:
                transformation_rule_count += 1
            definition_id = (
                item.get("id")
                or item.get("mapping_key")
                or item.get("mapping_definition_id")
            )
            rules.append({
                "id": definition_id,
                "mapping_definition_id": definition_id,
                "mapping_type": mapping_type,
                "status": item.get("_mapping_rule_status") or "missing",
                "rule_version_id": item.get("_mapping_rule_version_id"),
                **({"restored_from_rule_version_id": item["_restored_from_rule_version_id"]} if item.get("_restored_from_rule_version_id") else {}),
                "source_hash": item.get("_mapping_rule_source_hash"),
                "mapping_ir": mapping_ir,
                "validation_summary": (
                    item.get("_mapping_rule_validation_summary")
                    if isinstance(item.get("_mapping_rule_validation_summary"), dict)
                    else {}
                ),
            })
        return {
            "contract": "mapping-ir-bundle/v1",
            "rule_count": len(rules),
            "ready_rule_count": ready_rule_count,
            "transformation_rule_count": transformation_rule_count,
            "mapping_type_counts": mapping_type_counts,
            "rules": rules,
        }

    async def _mapping_field_type_blockers(
        self,
        db: AsyncSession,
        *,
        definitions: List[Dict[str, Any]],
        project_id: Optional[int] = None,
        repair_draft: bool = True,
    ) -> List[Dict[str, Any]]:
        datasource_ids: set[int] = set()
        for item in definitions or []:
            if not isinstance(item, dict) or mapping_definition_is_inactive(item):
                continue
            datasource_ids.update(
                int(source["datasource_id"])
                for source in _mapping_source_references(item)
            )
        if not datasource_ids:
            return []

        # **判据同源**（2026-10-11 用户现场）：源字段类型契约比较的是"本体属性的**实时**类型"，
        # 不是映射定义里的 `target_type_final/draft` 快照 —— 否则属性类型已经被修正（人工或自愈），
        # 发布侧仍按旧快照报 `direct_mapping_type_mismatch`（"改了也不消失"）。
        # 编译侧本来就是"实时属性类型优先"（`ontology_mapping_service`），这里与它对齐。
        live_attribute_types: Dict[str, str] = {}
        live_generated_identity_mappings: set[str] = set()
        from services.generated_identity_attribute_contract import is_generated_identity_attribute
        definition_ids = [
            str(item.get("id") or item.get("mapping_definition_id") or "").strip()
            for item in definitions or []
            if isinstance(item, dict)
        ]
        definition_ids = [key for key in definition_ids if key]
        if definition_ids:
            from app.models import OntologyAttribute, OntologyFieldMapping

            try:
                query = (
                    select(OntologyFieldMapping.mapping_key, OntologyAttribute.data_type, OntologyAttribute.generation_spec)
                    .join(OntologyAttribute, OntologyAttribute.id == OntologyFieldMapping.attribute_id)
                    .where(OntologyFieldMapping.mapping_key.in_(definition_ids))
                )
                if project_id:
                    query = query.where(OntologyFieldMapping.project_id == int(project_id))
                attribute_rows = await db.execute(query)
                for row in attribute_rows.all():
                    mapping_key, data_type = row[0], row[1]
                    key = str(mapping_key or "").strip()
                    value = str(data_type or "").strip()
                    if key and value:
                        live_attribute_types[key] = value
                    if key and len(row) > 2 and is_generated_identity_attribute({"generation_spec": row[2]}):
                        live_generated_identity_mappings.add(key)
            except Exception as exc:  # noqa: BLE001
                # 取不到实时属性类型时退回"映射定义里的快照"（= 今天的口径），不能因为这次查询
                # 让整条发布校验失败。真实环境这里是普通两列查询，不会走到。
                logger.warning("[PublishPlan] 读取实时属性类型失败，退回计划快照：%s", exc)
                live_attribute_types = {}

        # 发布侧**类型契约自愈**（2026-10-11 用户拍板，默认开）必须在 schema_index 建好**之后**执行：
        # 自愈要用别名索引定位来源列（早前放在前面会 NameError 被 except 吞掉，门禁集成用例抓到了）。
        rows = await db.execute(
            select(TableSchema).where(TableSchema.data_source_id.in_(sorted(datasource_ids)))
        )
        schema_index: Dict[Tuple[int, str], List[TableSchema]] = {}
        for schema in rows.scalars().all():
            datasource_id = int(schema.data_source_id or 0)
            for alias in _schema_aliases(schema):
                schema_index.setdefault((datasource_id, alias), []).append(schema)

        # 这里只检查实时定义；冻结规则的加载和执行不调用画像刷新。
        from services.source_type_profile_refresh import TYPE_PROFILE_STALE_KEY, ensure_local_source_type_profiles_for_refs

        profile_refs = set()
        for definition in definitions:
            if not isinstance(definition, dict) or mapping_definition_is_inactive(definition):
                continue
            for source in _mapping_source_references(definition):
                source_id = int(source['datasource_id'])
                matches = schema_index.get((source_id, str(source.get('table_name') or '').strip().casefold()), [])
                if len(matches) == 1 and (getattr(matches[0], 'semantic_metadata', None) or {}).get(TYPE_PROFILE_STALE_KEY) is True:
                    profile_refs.add((source_id, matches[0].table_name))
        await ensure_local_source_type_profiles_for_refs(db, refs=profile_refs)

        columns_by_schema: dict[int, dict[str, list[dict]]] = {}

        # 自愈：把「属性类型 ≠ 已确认的源字段类型依据」按源类型依据自动对齐（写审计、可回滚），
        # 并收口同因的历史留痕。修不了（证据不 confirmed / 超出上限）才继续按阻断报。
        if repair_draft and definition_ids:
            try:
                from app.models import OntologyAttribute as _AttributeRow
                from app.models import OntologyFieldMapping as _MappingRow
                from services.type_contract_self_heal import heal_type_contract_mismatches

                mapping_query = select(_MappingRow).where(_MappingRow.mapping_key.in_(definition_ids))
                if project_id:
                    mapping_query = mapping_query.where(_MappingRow.project_id == int(project_id))
                mapping_rows = (await db.execute(mapping_query)).scalars().all()
                attribute_ids = {
                    int(row.attribute_id) for row in mapping_rows if getattr(row, "attribute_id", None)
                }
                attributes_by_id: Dict[int, Any] = {}
                if attribute_ids:
                    attribute_model_rows = (
                        await db.execute(
                            select(_AttributeRow).where(_AttributeRow.id.in_(sorted(attribute_ids)))
                        )
                    ).scalars().all()
                    attributes_by_id = {
                        int(row.id): row for row in attribute_model_rows if getattr(row, "id", None)
                    }
                if mapping_rows:
                    heals = await heal_type_contract_mismatches(
                        db,
                        project_id=int(project_id) if project_id else 0,
                        ontology_id=None,
                        mappings=mapping_rows,
                        attributes_by_id=attributes_by_id,
                        schemas_by_alias=schema_index,
                    )
                    for row in mapping_rows:
                        key = str(getattr(row, "mapping_key", "") or "").strip()
                        attribute = attributes_by_id.get(int(getattr(row, "attribute_id", 0) or 0))
                        live_type = str(getattr(attribute, "data_type", "") or "").strip()
                        if key and live_type:
                            live_attribute_types[key] = live_type
                        if key and attribute is not None and is_generated_identity_attribute(attribute):
                            live_generated_identity_mappings.add(key)
                    if heals.get("healed_count"):
                        logger.info(
                            "[PublishPlan] 发布前自愈 %s 条类型契约（项目 %s）",
                            heals.get("healed_count"),
                            project_id,
                        )
            except Exception as exc:  # noqa: BLE001
                logger.warning("[PublishPlan] 发布前类型契约自愈失败，按原判据继续：%s", exc)

        datasource_type_rows = await db.execute(
            select(DataSource.id, DataSource.type).where(
                DataSource.id.in_(sorted(datasource_ids))
            )
        )
        datasource_types: Dict[int, str] = {}
        for row in datasource_type_rows.all():
            try:
                datasource_id, datasource_type = row[0], row[1]
            except (TypeError, IndexError, KeyError):
                datasource_id = getattr(row, "id", None)
                datasource_type = getattr(row, "type", None)
            if datasource_id is not None:
                datasource_types[int(datasource_id)] = str(
                    datasource_type or ""
                ).strip().lower()

        blockers: List[Dict[str, Any]] = []
        for item in definitions or []:
            if not isinstance(item, dict) or mapping_definition_is_inactive(item):
                continue
            source = item.get("source") if isinstance(item.get("source"), dict) else {}
            target = item.get("target") if isinstance(item.get("target"), dict) else {}
            semantic = item.get("semantic_mapping") if isinstance(item.get("semantic_mapping"), dict) else {}
            definition_id = (
                item.get("id")
                or item.get("mapping_key")
                or item.get("mapping_definition_id")
            )
            mapping_type = (
                (
                    item.get("_mapping_ir")
                    if isinstance(item.get("_mapping_ir"), dict)
                    else {}
                ).get("mapping_type")
                or semantic.get("mapping_type")
            )
            mapping_ir = item.get("_mapping_ir") if isinstance(item.get("_mapping_ir"), dict) else {}
            explicit_transform_types = [
                str(step.get("type") or step.get("node_subtype") or "").strip().lower()
                for step in (mapping_ir.get("execution_plan") or [])
                if isinstance(step, dict)
                and str(step.get("type") or step.get("node_subtype") or "").strip()
            ]
            mapping_sources = _mapping_source_references(item)
            allow_numeric_identity_component = (
                str(mapping_type or "").strip().lower() == "identity"
                and len(mapping_sources) > 1
            )
            for source in mapping_sources:
                datasource_id = int(source["datasource_id"])
                table_name = str(source["table_name"])
                field_name = str(source["field_name"])
                schema_candidates = schema_index.get((datasource_id, table_name.casefold()), [])
                # 判据同源：优先用本体属性的**实时**类型（与编译侧一致），快照只作兜底
                resolved_target_type = (
                    live_attribute_types.get(definition_id)
                    or target.get("target_type_final")
                    or target.get("target_type_draft")
                )
                blocker_base = {
                    "severity": "high",
                    "mapping_definition_id": definition_id,
                    "datasource_id": datasource_id,
                    "table_name": table_name,
                    "field_name": field_name,
                    "source_field": field_name,
                    "target_field": target.get("attribute_name"),
                    "target_type": resolved_target_type,
                    "sync_policy": "block_invalid_mapping_publish_contract",
                    "sync_handling": "hard_blocked",
                    "sync_decision": "block",
                }
                if not schema_candidates:
                    blockers.append({
                        **blocker_base,
                        "code": "source_schema_not_found",
                        "reason": (
                            f"字段映射引用的来源表 {table_name} 在数据源 {datasource_id} 的当前 Schema 中不存在，"
                            "请刷新数据源结构后重新确认映射。"
                        ),
                    })
                    continue
                if len(schema_candidates) > 1:
                    blockers.append({
                        **blocker_base,
                        "code": "source_schema_ambiguous",
                        "reason": (
                            f"字段映射中的来源表标识 {table_name} 同时匹配多个表，"
                            "请改用唯一的物理表名重新确认映射。"
                        ),
                        "candidate_tables": sorted({
                            str(schema.table_name or schema.table_ref or "").strip()
                            for schema in schema_candidates
                            if str(schema.table_name or schema.table_ref or "").strip()
                        }),
                    })
                    continue
                schema = schema_candidates[0]
                schema_columns = columns_by_schema.get(id(schema))
                if schema_columns is None:
                    schema_columns = {}
                    for column in schema.columns or []:
                        if isinstance(column, dict):
                            for alias in _column_aliases(column):
                                schema_columns.setdefault(alias, []).append(column)
                    columns_by_schema[id(schema)] = schema_columns
                column_matches = schema_columns.get(field_name.casefold(), [])
                if not column_matches:
                    blockers.append({
                        **blocker_base,
                        "code": "source_field_not_found",
                        "reason": (
                            f"字段映射引用的来源字段 {table_name}.{field_name} 在当前 Schema 中不存在，"
                            "请刷新数据源结构后重新确认映射。"
                        ),
                    })
                    continue
                if len(column_matches) > 1:
                    blockers.append({
                        **blocker_base,
                        "code": "source_field_ambiguous",
                        "reason": (
                            f"字段映射中的来源字段标识 {table_name}.{field_name} 同时匹配多个物理列，"
                            "请按物理列坐标消除重复表头或重新确认映射。"
                        ),
                        "candidate_columns": [
                            {
                                "name": str(
                                    column.get("name")
                                    or column.get("field_name")
                                    or column.get("column_name")
                                    or ""
                                ).strip(),
                                "column_index": (
                                    column.get("source_ref", {}).get("column_index")
                                    if isinstance(column.get("source_ref"), dict)
                                    else None
                                ),
                            }
                            for column in column_matches
                        ],
                    })
                    continue
                source_column = column_matches[0]
                datasource_type = (
                    datasource_types.get(datasource_id)
                    or str(source.get("datasource_type") or "").strip().lower()
                )
                source_evidence = source_column.get("type_evidence")
                if (
                    not isinstance(source_evidence, dict)
                    or source_evidence.get("contract") != TYPE_EVIDENCE_CONTRACT
                ):
                    source_ref = (
                        source_column.get("source_ref")
                        if isinstance(source_column.get("source_ref"), dict)
                        else {}
                    )
                    datasource_type = (
                        datasource_types.get(datasource_id)
                        or str(source.get("datasource_type") or "").strip().lower()
                    )
                    if (
                        datasource_type not in LOCAL_STRUCTURED_SOURCE_TYPES
                        and not source_ref.get("sheet_name")
                    ):
                        continue
                    issue = {
                        "code": "source_type_evidence_missing",
                        "source_type": source_column.get("type") or source_column.get("data_type"),
                        "target_type": resolved_target_type,
                        "message": (
                            "文件型源字段缺少 field_type_evidence/v1 的语义与值域双重验证，"
                            "请重新执行数据源结构识别并补齐字段类型语义后再发布。"
                        ),
                    }
                else:
                    issue = validate_mapping_type_contract(
                        source_evidence=source_evidence,
                        source_kind=datasource_type,
                        target_type=resolved_target_type,
                        mapping_type=mapping_type,
                        explicit_transform_types=explicit_transform_types,
                        allow_implicit_identity_string_cast=True,
                        allow_numeric_identity_component=(
                            allow_numeric_identity_component
                        ),
                        allow_generated_identity_component=str(definition_id or "") in live_generated_identity_mappings,
                    )
                if issue:
                    sample_values = (
                        list(source_evidence.get("sample_values") or [])[:10]
                        if isinstance(source_evidence, dict)
                        else []
                    )
                    affected_row_count = (
                        int(source_evidence.get("non_null_count") or 0)
                        if isinstance(source_evidence, dict)
                        else 0
                    )
                    issue_code = str(issue.get("code") or "").strip()
                    if issue_code == "direct_mapping_type_mismatch":
                        resolution_options = [
                            {
                                "action": "revise_target_type",
                                "label": "按业务语义和值域依据修正目标属性类型",
                            },
                            {
                                "action": "add_explicit_transform",
                                "label": "生成明确的类型或日期转换规则并完成样例试跑",
                            },
                        ]
                    elif issue_code in {
                        "source_representation_requires_transform",
                        "mapping_type_does_not_resolve_type_mismatch",
                        "source_type_evidence_conflict",
                    }:
                        resolution_options = [
                            {
                                "action": "add_explicit_transform",
                                "label": "增加能够处理实际异常值的明确转换规则并完成样例试跑",
                            },
                            {
                                "action": "correct_source_values",
                                "label": "修正源数据中的异常值后重新执行结构识别与映射检查",
                            },
                        ]
                    else:
                        resolution_options = [
                            {
                                "action": "rerun_schema_recognition",
                                "label": "重新识别数据源结构并补齐字段语义和值域依据",
                            }
                        ]
                    blockers.append({
                        **blocker_base,
                        "code": issue_code,
                        "reason": issue.get("message"),
                        "table_name": schema_candidates[0].table_name or table_name,
                        "source_type": issue.get("source_type"),
                        "target_type": issue.get("target_type"),
                        "affected_row_count": affected_row_count or None,
                        "sample_values": sample_values,
                        "resolution_options": resolution_options,
                        "recommendation": resolution_options[0]["label"],
                    })
        return blockers

    async def build_publication_mapping_plan(
        self,
        db: AsyncSession,
        project_id: int,
        publish_namespace: Optional[str] = None,
        *,
        ontology_snapshot: Dict[str, Any],
        compile_missing_simple_rules: bool = False,
    ) -> Optional[Dict[str, Any]]:
        """Build executable mapping-rule metadata without reading source rows.

        Runtime publication contexts may request an idempotent compilation pass
        for persisted simple mappings.  The pass only materializes deterministic
        direct/identity/type/date/null rules; complex mappings remain the
        Harness Agent's responsibility and are never guessed here.
        """
        ontology, _ = await self.get_model_json(db, project_id)
        if ontology is None:
            return None
        raw_definitions = [
            item.model_dump(exclude_none=True)
            for item in await self.list_mapping_definitions(
                db,
                project_id,
                ontology.id,
            )
        ]
        active_definitions = [
            item for item in raw_definitions
            if not mapping_definition_is_inactive(item)
        ]
        if compile_missing_simple_rules and active_definitions:
            simple_mapping_types = {
                "direct",
                "identity",
                "type_cast",
                "date_format",
                "null_normalize",
            }

            def _simple_mapping_type(item: Dict[str, Any]) -> str:
                semantic = item.get("semantic_mapping")
                semantic = semantic if isinstance(semantic, dict) else {}
                return str(
                    semantic.get("mapping_type")
                    or item.get("mapping_type")
                    or "direct"
                ).strip().lower()

            simple_definitions = [
                item
                for item in active_definitions
                if _simple_mapping_type(item) in simple_mapping_types
            ]
            if simple_definitions:
                await self.compile_selected_rule_canvases(
                    db,
                    project_id=project_id,
                    ontology_id=ontology.id,
                    definitions=simple_definitions,
                    updated_by="publication_preflight",
                )
        definitions = await self._attach_latest_mapping_rule_ir(
            db,
            project_id=project_id,
            ontology_id=ontology.id,
            definitions=active_definitions,
        )
        effective_namespace = str(
            publish_namespace
            or ontology.namespace
            or ontology_snapshot.get("namespace")
            or ""
        ).strip()
        # 治理待办里被忽略的作用域：工作稿/预览路径的**全部**阻断项都按它过滤
        # （2026-09-21 口径归一化：此前只有候选 execution 路径读了忽略作用域，
        # 预览路径漏传 → 用户忽略后预览仍报"M3 合同/身份规则/缺少可执行映射规则/目标类型漂移"）。
        from services.ontology_governance_dispositions import partition_by_waiver

        publish_ignored_waiver_tokens = await _load_ignored_waiver_tokens_safe(
            db, project_id=int(project_id)
        )
        # 机器可读作用域可推的 M3 合同阻断项（关系 key / 规则 id）按忽略作用域过滤；
        # 无作用域可推的命名类阻断项（见 identity_contract 模块说明）保持无条件阻断。
        identity_blockers, _identity_waived = partition_by_waiver(
            collect_m3_identity_contract_blockers(
                ontology_snapshot,
                definitions,
                namespace=effective_namespace,
            ),
            publish_ignored_waiver_tokens,
        )
        if identity_blockers:
            details = "；".join(
                str(item.get("reason") or "M3 技术标识合同不完整")
                for item in identity_blockers[:10]
            )
            raise MappingPublishBlockedError(
                project_id=project_id,
                publish_namespace=effective_namespace,
                message=f"执行被阻止：M3 技术标识与映射合同校验失败。{details}",
                blockers=identity_blockers,
            )
        # 身份规则来源 Schema 阻断项：形状是 `target_type="entity" + target=<对象 key>`，
        # 与治理待办的身份聚合项（scope_entity_keys）推出同一批 `entity:<key>`。
        identity_schema_blockers, _identity_schema_waived = partition_by_waiver(
            await self._identity_source_schema_blockers(
                db,
                project_id=project_id,
                ontology_snapshot=ontology_snapshot,
            ),
            publish_ignored_waiver_tokens,
        )
        from services.ontology_release_candidate_service import release_issue_is_publish_advisory

        identity_advisories = [issue for issue in identity_schema_blockers if release_issue_is_publish_advisory(issue)]
        identity_advisories.extend(_missing_identity_rule_blockers(
            ontology_snapshot, ignored_waiver_tokens=publish_ignored_waiver_tokens,
        ))
        identity_schema_blockers = [issue for issue in identity_schema_blockers if not release_issue_is_publish_advisory(issue)]
        if identity_schema_blockers:
            details = "；".join(
                str(item.get("message") or item.get("reason") or "身份规则引用的 Schema 不存在")
                for item in identity_schema_blockers[:10]
            )
            raise MappingPublishBlockedError(
                project_id=project_id,
                publish_namespace=effective_namespace,
                message=f"执行被阻止：对象身份规则与当前 Schema 不一致。{details}",
                blockers=identity_schema_blockers,
            )
        relationship_blockers = _relationship_materialization_blockers(
            ontology_snapshot,
            # 用户忽略过作用域的关系问题不再拦住这次发布（同一口径，2026-09-21）
            ignored_waiver_tokens=publish_ignored_waiver_tokens,
        )
        relationship_advisories = [issue for issue in relationship_blockers if release_issue_is_publish_advisory(issue)]
        relationship_blockers = [issue for issue in relationship_blockers if not release_issue_is_publish_advisory(issue)]
        if relationship_blockers:
            raise MappingPublishBlockedError(
                project_id=project_id,
                publish_namespace=effective_namespace,
                message=(
                    "执行被阻止：本体关系没有确定由哪张来源表产生关系数据。"
                    "请补全 relationship_rule.materialization_driver.table。"
                ),
                blockers=relationship_blockers,
            )
        type_blockers = await self._mapping_field_type_blockers(
            db,
            definitions=definitions,
            project_id=int(project_id),
        )
        # 治理待办里被忽略的来源/类型类问题，在这条**工作稿/预览**路径上同样不再阻断
        # （2026-09-21 口径归一化）。作用域事实来自 blocker 自带的
        # mapping_definition_id / datasource_id+table_name+field_name。
        type_blockers, _type_waived = partition_by_waiver(
            type_blockers, publish_ignored_waiver_tokens
        )
        if type_blockers:
            raise MappingPublishBlockedError(
                project_id=project_id,
                publish_namespace=effective_namespace,
                message=(
                    "执行被阻止：字段映射类型合同校验失败。"
                    f"发现 {len(type_blockers)} 个字段需要补充转换或核对。"
                ),
                blockers=type_blockers,
            )
        stale_target_type_blockers = _mapping_ir_target_type_blockers(
            definitions,
            ignored_waiver_tokens=publish_ignored_waiver_tokens,
        )
        if stale_target_type_blockers:
            raise MappingPublishBlockedError(
                project_id=project_id,
                publish_namespace=effective_namespace,
                message=(
                    "执行被阻止：已编译映射规则的目标类型与当前本体属性不一致。"
                    "请重新生成受影响规则并完成真实样本验证。"
                ),
                blockers=stale_target_type_blockers,
            )
        blockers = _mapping_rule_blockers(
            definitions,
            ignored_waiver_tokens=publish_ignored_waiver_tokens,
        )
        mapping_advisories = [issue for issue in blockers if release_issue_is_publish_advisory(issue)]
        blockers = [issue for issue in blockers if not release_issue_is_publish_advisory(issue)]
        if blockers:
            sample_ids = ", ".join(
                str(item.get("mapping_definition_id") or "unknown")
                for item in blockers[:10]
            )
            raise MappingPublishBlockedError(
                project_id=project_id,
                publish_namespace=publish_namespace,
                message=(
                    f"执行被阻止：{len(blockers)} 个字段映射缺少可执行映射规则"
                    f"（{sample_ids}）。"
                ),
                blockers=blockers,
            )

        mapping_snapshot = self._build_runtime_mapping_snapshot(definitions)
        # 来源准备度类问题（数据源未完成导入 / 表解析不了 / 无 fingerprint）：先收集，
        # 再按忽略作用域过滤 —— 用户忽略过的照旧放过（只留提示），没忽略的照旧阻断（① 2026-09-21）。
        source_blockers: List[Dict[str, Any]] = []
        sources = await self._build_publication_source_scans(
            db,
            project_id=project_id,
            definitions=definitions,
            ontology_snapshot=ontology_snapshot,
            blockers_out=source_blockers,
        )
        from services.ontology_governance_dispositions import partition_by_waiver

        source_blockers, _source_waived = partition_by_waiver(
            source_blockers, publish_ignored_waiver_tokens
        )
        if source_blockers:
            raise MappingPublishBlockedError(
                project_id=project_id,
                publish_namespace=publish_namespace,
                message=(
                    "执行被阻止：发布来源准备度校验失败。"
                    + "；".join(str(item.get("message") or "") for item in source_blockers[:10])
                ),
                blockers=source_blockers,
            )
        coherence_blockers, _coherence_waived = partition_by_waiver(
            mapping_source_coherence_blockers(ontology_snapshot, mapping_snapshot, sources),
            publish_ignored_waiver_tokens,
        )
        coherence_advisories = [issue for issue in coherence_blockers if release_issue_is_publish_advisory(issue)]
        coherence_blockers = [issue for issue in coherence_blockers if not release_issue_is_publish_advisory(issue)]
        if coherence_blockers:
            raise MappingPublishBlockedError(
                project_id=project_id,
                publish_namespace=effective_namespace,
                message="执行被阻止：属性映射与对象身份无法使用同一来源行。",
                blockers=coherence_blockers,
            )
        advisories = [*identity_advisories, *relationship_advisories, *mapping_advisories, *coherence_advisories]
        mapped = len(definitions)
        return {
            "mapping_snapshot": mapping_snapshot,
            "sources": sources,
            "scope_skips": _release_scope_skips(advisories),
            "quality_summary": {
                "publish_readiness": "ready_for_execution",
                "coverage_rate": (
                    round(mapped / len(raw_definitions) * 100, 1)
                    if raw_definitions
                    else 0
                ),
                "mapped_field_count": mapped,
            },
            "quality_policy": {
                "on_identity_error": "block_run_before_sink",
                "on_conversion_error": "block_run_before_sink",
                "on_relation_error": "block_run_before_sink",
                "max_error_samples": 100,
                "warnings": [_classify_release_issue(issue) for issue in advisories],
            },
            "source_snapshot": {
                "ontology_model_id": ontology.id,
                "ontology_version": ontology.version,
                "built_from": "ontology_field_mappings_and_mapping_ir",
                "publish_namespace": publish_namespace,
                "total_source_fields": len(raw_definitions),
                "active_source_fields": mapped,
            },
        }

    async def _build_publication_source_scans(
        self,
        db: AsyncSession,
        *,
        project_id: int,
        definitions: List[Dict[str, Any]],
        ontology_snapshot: Optional[Dict[str, Any]] = None,
        blockers_out: Optional[List[Dict[str, Any]]] = None,
    ) -> List[Dict[str, Any]]:
        """生成发布来源扫描。

        `blockers_out`（2026-09-21 ①）：可豁免类来源问题（数据源未完成正式导入 / 表解析不了 /
        Schema 快照没有 fingerprint）在给了这个出参时**收集**成结构化阻断项并跳过该来源，
        由调用方按治理待办的忽略作用域决定是否阻断；不给时保持原有"直接抛错"的失败关闭语义。
        API 缺资源绑定在有出参时按精确表级作用域收集，不影响其它可用来源；
        无出参时仍抛错。表名歧义、不支持的类型与行范围错误仍直接抛错。
        **例外**（用户 2026-10-16，审计 P0）：`mapping_source_datasource_missing`
        （映射引用了已删数据源）也走"收集 + 跳过"——它是**存量残留**引起的，原本直接抛错会让
        发布预览永久失败且无从忽略（错误不进 blockers、待办也没有对应条目）；给作用域后
        至少可在治理待办按 `datasource:<id>` 忽略，或去字段映射清理这条映射。
        """
        references: Dict[Tuple[int, str], set[str]] = {}
        materialization_references: set[Tuple[int, str]] = set()
        lookup_references: set[Tuple[int, str]] = set()
        composite_lookup_references: set[Tuple[int, str]] = set()
        lookup_locators: Dict[Tuple[int, str], set[Tuple[str, str]]] = {}
        table_hints: Dict[str, set[str]] = {}

        def add_table_hint(table_name: Any, field_name: Any = None) -> None:
            table = str(table_name or "").strip()
            if not table:
                return
            fields = table_hints.setdefault(table.lower(), set())
            field = str(field_name or "").strip()
            if field:
                fields.add(field)

        def add_expression_hints(expression: Any) -> None:
            for token in re.findall(r"\{([^{}]+)\}", str(expression or "")):
                token = token.strip()
                if token == "namespace" or "." not in token:
                    continue
                table, field = token.split(".", 1)
                add_table_hint(table, field)

        def _skip_ignorable_source_issue(
            *,
            code: str,
            message: str,
            datasource_id: int,
            table_name: str,
            datasource_name: str = "",
            recommendation: str = "",
            datasource_scope: bool = True,
        ) -> bool:
            """「数据源/表还没准备好」类来源问题：可被治理待办的忽略作用域豁免。

            作用域用**数据源级**（`scope_datasource_ids` → `datasource:<id>`）：它与待办
            `source_schema_recognition_incomplete`（完成校验带 `details.datasource_ids`）同 token，
            所以用户在待办里忽略"这个数据源没导入/没识别完"后，这里不再拦住发布。
            `datasource_scope=False` 仅使用该数据源与表的精确作用域（例如某个 API 资源缺绑定）。
            返回 True 表示问题已收集、调用方应跳过该来源；没有出参时直接抛错，是否豁免由上层决定。

            `recommendation`（用户 2026-10-16）：不同来源问题给不同的处置建议 ——
            "引用已删数据源"要引导用户去清理/修正映射，而不是去数据接入重新导入。
            """
            blocker = {
                "code": code,
                "severity": "error",
                "message": message,
                "reason": message,
                "datasource_id": int(datasource_id),
                "datasource_name": datasource_name,
                "table_name": str(table_name or "").strip(),
                **({"scope_datasource_ids": [int(datasource_id)]} if datasource_scope else {}),
                "recommendation": recommendation or (
                    "先在数据接入里完成该数据源的结构识别与数据导入；"
                    "确实不需要同步这张表时，在治理待办里忽略这条问题。"
                ),
            }
            if blockers_out is None:
                raise ValueError(message)
            blockers_out.append(blocker)
            return True

        def add_join_hints(value: Any) -> None:
            if isinstance(value, str):
                for table, field in re.findall(
                    r"([A-Za-z_][\w$]*)\.([A-Za-z_][\w$]*)",
                    value,
                ):
                    add_table_hint(table, field)
                return
            if isinstance(value, dict):
                for table_key, field_key in (
                    ("from_table", "from_field"),
                    ("to_table", "to_field"),
                    ("left_table", "left_field"),
                    ("right_table", "right_field"),
                ):
                    add_table_hint(value.get(table_key), value.get(field_key))
                for key in ("condition", "expression", "join"):
                    if value.get(key):
                        add_join_hints(value.get(key))
                return
            if isinstance(value, list):
                for item in value:
                    add_join_hints(item)

        def add_reference(value: Any, *, lookup: bool = False) -> None:
            if not isinstance(value, dict):
                return
            try:
                datasource_id = int(
                    value.get("datasource_id")
                    or value.get("datasourceId")
                    or 0
                )
            except (TypeError, ValueError):
                return
            table_name = str(
                value.get("table_name")
                or value.get("tableName")
                or value.get("table")
                or ""
            ).strip()
            field_name = str(
                value.get("field_name")
                or value.get("fieldName")
                or value.get("field")
                or ""
            ).strip()
            if datasource_id <= 0 or not table_name:
                add_table_hint(table_name, field_name)
                return
            references.setdefault((datasource_id, table_name), set())
            (lookup_references if lookup else materialization_references).add((datasource_id, table_name))
            if lookup:
                lookup_locators.setdefault((datasource_id, table_name), set()).add((
                    str(value.get("schema_name") or "").strip(), str(value.get("table_ref") or "").strip(),
                ))
            if field_name:
                references[(datasource_id, table_name)].add(field_name)
            add_table_hint(table_name, field_name)

        # 目标 ⑧：**对象级执行后端**。`execution_mode=virtual` 的对象只发布结构（本体/属性），
        # 不参与数据同步——它的属性映射不得把来源表拉进数据扫描，否则"虚拟对象"照样会去物化数据。
        # `materialized`（默认，等价旧行为）与 `derived`（来源本身是数据集/派生定义）照常扫描。
        snapshot = ontology_snapshot if isinstance(ontology_snapshot, dict) else {}
        virtual_classes: set[str] = set()
        for item in snapshot.get("classes") or []:
            if not isinstance(item, dict):
                continue
            rule = item.get("identity_rule") if isinstance(item.get("identity_rule"), dict) else {}
            if str(rule.get("execution_mode") or "").strip().lower() != "virtual":
                continue
            for key in ("class_name", "entity_key", "name", "name_en"):
                name = str(item.get(key) or "").strip().lower()
                if name:
                    virtual_classes.add(name)

        def definition_class_key(definition: Dict[str, Any]) -> str:
            """从映射定义里取它所属的对象键（多处兜底，虚拟集合只含显式声明的名字，误判风险低）。"""

            target = definition.get("target") if isinstance(definition.get("target"), dict) else {}
            mapping_ir = definition.get("_mapping_ir") if isinstance(definition.get("_mapping_ir"), dict) else {}
            target_ref = mapping_ir.get("target_ref") if isinstance(mapping_ir.get("target_ref"), dict) else {}
            for value in (
                target.get("entity_key"),
                target.get("class_name"),
                target.get("object_key"),
                definition.get("entity_key"),
                definition.get("class_name"),
                target_ref.get("entity_key"),
                target_ref.get("class_name"),
            ):
                name = str(value or "").strip().lower()
                if name:
                    return name
            return ""

        for definition in definitions or []:
            if not isinstance(definition, dict) or mapping_definition_is_inactive(definition):
                continue
            if definition_class_key(definition) in virtual_classes:
                continue  # ⑧ virtual：只发布结构，不进数据扫描
            add_reference(definition.get("source"))
            mapping_ir = (
                definition.get("_mapping_ir")
                if isinstance(definition.get("_mapping_ir"), dict)
                else {}
            )
            for ref in mapping_ir.get("source_refs") or []:
                add_reference(ref)
            for step in mapping_ir.get("execution_plan") or []:
                if not isinstance(step, dict):
                    continue
                for ref in step.get("input_refs") or []:
                    add_reference(ref)
                if str(step.get("type") or "").strip().lower() == "lookup_map":
                    params = step.get("params") if isinstance(step.get("params"), dict) else {}
                    match_fields = params.get("match_fields") or [params.get("match_field")]
                    if params.get("table") and params.get("return_field") and all(match_fields):
                        if len(match_fields) > 1:
                            composite_lookup_references.add((int(params["datasource_id"]), str(params["table"]).strip()))
                        for field in (*match_fields, params["return_field"]):
                            add_reference({"datasource_id": params.get("datasource_id"),
                                           "table_name": params["table"], "field_name": field,
                                            "schema_name": params.get("schema_name"),
                                            "table_ref": params.get("table_ref")}, lookup=True)

        class_identity_rules: Dict[str, Dict[str, Any]] = {}
        for item in snapshot.get("classes") or []:
            if not isinstance(item, dict):
                continue
            identity = (
                item.get("identity_rule")
                if isinstance(item.get("identity_rule"), dict)
                else item.get("primary_key")
                if isinstance(item.get("primary_key"), dict)
                else {}
            )
            class_keys = {
                str(item.get(key) or "").strip().lower()
                for key in ("class_name", "entity_key", "name", "name_en")
            } - {""}
            for class_name in class_keys:
                class_identity_rules[class_name] = identity
            if class_keys & virtual_classes:
                # ⑧ virtual：连它自己的身份来源也不进数据扫描（否则"虚拟对象"照样会被物化）。
                # 该表若同时被别的 materialized 对象引用，仍会由那些对象的定义/hint 正常带上。
                continue
            composition = identity.get("composition") or {}
            if isinstance(composition, dict) and composition.get("kind") == "join":
                branches = {
                    f"{branch.get('datasource_id')}::{branch.get('table_name')}": branch
                    for branch in composition.get("sources") or [] if isinstance(branch, dict)
                }
                for condition in composition.get("joins") or []:
                    if not isinstance(condition, dict):
                        continue
                    for side in ("left", "right"):
                        branch = branches.get(condition.get(side + "Table"))
                        if branch:
                            projection = condition.get(side + "_projection") or {}
                            from services.mapping_lookup import table_lookup_source

                            for step in projection.get('execution_plan') or []:
                                if step.get('type') not in {'lookup_map', 'lookup', 'dictionary_lookup'}:
                                    continue
                                lookup = table_lookup_source(step.get('params') or {})
                                if lookup is None:
                                    continue
                                if len(lookup.match_fields) > 1:
                                    composite_lookup_references.add((lookup.datasource_id, lookup.table))
                                for field in (*lookup.match_fields, lookup.return_field):
                                    add_reference({'datasource_id': lookup.datasource_id, 'table_name': lookup.table,
                                                   'field_name': field, 'schema_name': lookup.schema_name,
                                                   'table_ref': lookup.table_ref}, lookup=True)
                            fields = projection.get("source_fields") or [condition.get(side + "Field")]
                            for field in fields:
                                add_reference({**branch, "field_name": field})
            add_table_hint(identity.get("primary_source_table"))
            add_expression_hints(identity.get("id_expression"))
            for mapping in identity.get("source_key_mappings") or []:
                if isinstance(mapping, dict):
                    add_table_hint(
                        mapping.get("table_name") or mapping.get("table"),
                        mapping.get("field_name") or mapping.get("field"),
                    )
                    if mapping.get("materialize_rows") is True:
                        for field in mapping.get("source_key_fields") or []:
                            add_reference({**mapping, "field_name": field})
            for source_ref in item.get("source_refs") or []:
                add_reference(source_ref)

        for relationship in (
            snapshot.get("relationships") or snapshot.get("relations") or []
        ):
            if not isinstance(relationship, dict):
                continue
            rule = (
                relationship.get("relationship_rule")
                if isinstance(relationship.get("relationship_rule"), dict)
                else {}
            )
            definition = relationship.get('relationship_definition') or {}
            if definition and definition.get('realization') != 'materialize':
                continue
            for projection in (rule.get('join_projections') or {}).values():
                from services.mapping_lookup import table_lookup_source

                for step in projection.get('execution_plan') or []:
                    if step.get('type') not in {'lookup_map', 'lookup', 'dictionary_lookup'}:
                        continue
                    lookup = table_lookup_source(step.get('params') or {})
                    if lookup is None:
                        continue
                    if len(lookup.match_fields) > 1:
                        composite_lookup_references.add((lookup.datasource_id, lookup.table))
                    for field in (*lookup.match_fields, lookup.return_field):
                        add_reference({'datasource_id': lookup.datasource_id, 'table_name': lookup.table,
                                       'field_name': field, 'schema_name': lookup.schema_name,
                                       'table_ref': lookup.table_ref}, lookup=True)
            if definition:
                from services.relationship_source_roles import relationship_table_sources
                sources = relationship_table_sources(rule)
                expressions = [rule.get('from_id_expression'), rule.get('to_id_expression'), rule.get('join_condition')]
                for expression in expressions:
                    for role, field in re.findall(r'([A-Za-z0-9_]+)\.([A-Za-z0-9_]+)', str(expression or '')):
                        source = sources.get(role)
                        if not source:
                            raise ValueError(f'对象关系角色 {role} 缺少明确来源绑定')
                        add_reference({**source, 'field_name': field})
                continue
            driver = rule.get("materialization_driver")
            if isinstance(driver, dict):
                add_table_hint(driver.get("table"))
            add_join_hints(rule.get("join_condition"))
            add_expression_hints(rule.get("from_id_expression"))
            add_expression_hints(rule.get("to_id_expression"))
            for endpoint_key in (
                "from_class",
                "fromClass",
                "source_class",
                "source_object",
                "from",
                "to_class",
                "toClass",
                "target_class",
                "target_object",
                "to",
            ):
                endpoint = str(
                    relationship.get(endpoint_key) or ""
                ).strip().lower()
                identity = class_identity_rules.get(endpoint) or {}
                add_table_hint(identity.get("primary_source_table"))
                add_expression_hints(identity.get("id_expression"))

        datasource_result = await db.execute(
            select(DataSource).where(DataSource.project_id == project_id)
        )
        datasources = {
            int(item.id): item for item in datasource_result.scalars().all()
        }
        if not datasources:
            return []
        schema_result = await db.execute(
            select(TableSchema).where(
                TableSchema.data_source_id.in_(sorted(datasources))
            )
        )
        schema_rows = schema_result.scalars().all()
        source_columns: Dict[int, set[str]] = {}
        for item in schema_rows:
            source_columns.setdefault(int(item.data_source_id), set()).update(
                str(column.get("name") or "").strip()
                for column in (item.columns or [])
                if isinstance(column, dict) and str(column.get("name") or "").strip()
            )
        schemas = {
            (int(item.data_source_id), str(item.table_name)): item
            for item in schema_rows
        }
        snapshot_result = await db.execute(
            select(SchemaSnapshot)
            .where(
                SchemaSnapshot.data_source_id.in_(sorted(datasources)),
                SchemaSnapshot.status == "accepted",
            )
            .order_by(SchemaSnapshot.id.desc())
        )
        schema_snapshots = {}
        for item in snapshot_result.scalars().all():
            schema_snapshots.setdefault(int(item.data_source_id), item)
        data_revision_result = await db.execute(
            select(SourceDataRevision)
            .where(
                SourceDataRevision.project_id == int(project_id),
                SourceDataRevision.datasource_id.in_(sorted(datasources)),
                SourceDataRevision.status == "accepted",
            )
            .order_by(SourceDataRevision.id.desc())
        )
        data_revisions = {}
        frozen_revision_ids = {
            ((getattr(schema, 'semantic_metadata', None) or {}).get('instance_derivation') or {}).get('data_revision_id')
            for schema in schema_rows
        }
        frozen_revisions = {}
        for item in data_revision_result.scalars().all():
            data_revisions.setdefault(int(item.datasource_id), item)
            if item.id in frozen_revision_ids:
                frozen_revisions[int(item.datasource_id), item.id] = item
        binding_result = await db.execute(
            select(ApiSourceResourceBinding).where(
                ApiSourceResourceBinding.project_id == project_id,
                ApiSourceResourceBinding.datasource_id.in_(sorted(datasources)),
            )
        )
        api_bindings = {
            (int(item.datasource_id), str(item.remote_resource_id)): item
            for item in binding_result.scalars().all()
        }
        schemas_by_table: Dict[str, List[TableSchema]] = {}
        for schema in schemas.values():
            schemas_by_table.setdefault(
                str(schema.table_name).strip().lower(),
                [],
            ).append(schema)
        for table_key, fields in table_hints.items():
            bound_references = [key for key in references if key[1].lower() == table_key]
            for reference in bound_references:
                bound_schema = schemas.get(reference)
                allowed_fields = {
                    str(column.get("name") or column.get("field_name") or column.get("column_name") or "")
                    for column in (getattr(bound_schema, "columns", None) or []) if isinstance(column, dict)
                }
                # 身份与连接列可能不发布为属性，但必须在正式扫描投影中可读。
                references[reference].update(fields & allowed_fields)
            if bound_references:
                continue
            candidates = schemas_by_table.get(table_key) or []
            if len(candidates) > 1:
                raise ValueError(
                    f"发布计划无法唯一确定来源表 {table_key} 对应的数据源，"
                    "请在映射或身份规则中补充 datasource_id"
                )
            if len(candidates) == 1:
                schema = candidates[0]
                references[(
                    int(schema.data_source_id),
                    str(schema.table_name),
                )] = set(fields)

        from services.release_validation_service import build_table_schema_fingerprint

        scans: List[Dict[str, Any]] = []
        for datasource_id, table_name in sorted(references):
            datasource = datasources.get(datasource_id)
            if datasource is None:
                # 用户 2026-10-16（审计 P0）：原来这里**直接抛错**（连候选路径也拦），
                # 而删掉数据源后残留的字段映射/规则会一直引用它 ⇒ 发布预览永久失败、
                # 错误也不进 blockers（无从忽略），这就是"消不掉的报错"。
                # 现在按来源问题收集成**带作用域**的结构化阻断项（`datasource:<id>`），
                # 由调用方按治理待办的忽略作用域决定是否阻断；跳过这条来源继续组装其余来源。
                # 注意：没有 `blockers_out` 出参的调用方仍保持"失败关闭"（抛错）。
                if _skip_ignorable_source_issue(
                    code="mapping_source_datasource_missing",
                    message=(
                        "字段映射引用了当前项目不存在的数据源："
                        f"datasource_id={datasource_id}（表 {table_name}）。"
                        "该数据源已被删除，但仍有映射/规则在引用它。"
                    ),
                    datasource_id=int(datasource_id),
                    table_name=str(table_name or ""),
                    recommendation=(
                        "到字段映射里删掉或改指这条映射（源字段已不存在），"
                        "或在治理待办里忽略该数据源的这条问题后再发布。"
                    ),
                ):
                    continue
            schema = schemas.get((datasource_id, table_name))
            locators = lookup_locators.get((datasource_id, table_name), set()) - {("", "")}
            if locators:
                candidates = [item for item in schema_rows
                              if int(item.data_source_id) == datasource_id and str(item.table_name) == table_name
                              and all((not name or str(item.schema_name or "") == name)
                                      and (not ref or str(item.table_ref or "") == ref) for name, ref in locators)]
                if len(candidates) != 1 or ((datasource_id, table_name) in materialization_references and schema is not candidates[0]):
                    raise ValueError(f"查表来源 {datasource_id}.{table_name} 无法绑定唯一的发布扫描")
                schema = candidates[0]
            # 展示名（table_ref）→ 物理表名兜底：来源引用里的 table_name 若为
            # 中文展示名（如 订单），按 datasource_id + table_ref 回找物理表名，
            # 避免 schema 查不到 → schema_fingerprint=null → data-sync 拒绝执行。
            resolved_table_name = table_name
            if schema is None:
                for (_ds_id, _physical), candidate_schema in schemas.items():
                    if _ds_id == datasource_id and str(
                        candidate_schema.table_ref or ""
                    ).strip() == table_name:
                        schema = candidate_schema
                        resolved_table_name = _physical
                        break
            datasource_type = str(datasource.type or "").strip().lower()
            if (datasource_id, table_name) in composite_lookup_references:
                from services.mapping_lookup import COMPOSITE_LOOKUP_SOURCE_TYPES

                if datasource_type not in COMPOSITE_LOOKUP_SOURCE_TYPES:
                    raise ValueError("复合键查表来源须为 PostgreSQL 或已导入的结构化文件")
            binding = api_bindings.get((datasource_id, table_name))
            if binding is not None:
                canonical_type, canonical_config = normalize_api_source_identity(
                    datasource_type,
                    datasource.config or {},
                )
                provider_key = str(
                    getattr(binding, "provider_key", None)
                    or canonical_config.get("provider_key")
                    or ""
                ).strip().lower() or None
                provider_version = str(
                    getattr(binding, "provider_version", None)
                    or canonical_config.get("provider_version")
                    or ""
                ).strip() or None
                scans.append({
                    "scan_id": f"binding-{binding.id}",
                    "datasource_id": datasource_id,
                    "datasource_type": canonical_type,
                    "table_name": table_name,
                    "table_ref": table_name,
                    "schema_name": None,
                    "fields": sorted(references[(datasource_id, table_name)]),
                    "row_count": None,
                    "storage": "api_source",
                    "cursor_field": "opaque",
                    "partitioning": "provider_page",
                    "source_ref": {
                        "datasource_id": datasource_id,
                        "resource_binding_id": binding.id,
                        "resource_id": binding.remote_resource_id,
                        "connector_key": canonical_type,
                        "connector_version": (
                            "1.0.0" if canonical_type == "http_api" else binding.connector_version
                        ),
                        "provider_key": provider_key,
                        "provider_version": provider_version,
                    },
                    "access_ref": {
                        "datasource_id": datasource_id,
                        "resource_binding_id": binding.id,
                    },
                    "schema_fingerprint": binding.schema_fingerprint,
                })
                continue
            if datasource_type in LOCAL_STRUCTURED_SOURCE_TYPES:
                from services.file_import_admission import (
                    file_import_formal_data_block_reason,
                )

                admission_reason = file_import_formal_data_block_reason(
                    datasource.config if isinstance(datasource.config, dict) else {},
                )
                if admission_reason:
                    if _skip_ignorable_source_issue(
                        code="source_import_not_admitted",
                        message=(
                            f"文件数据源 {datasource_id}.{table_name} {admission_reason}，"
                            "不能生成发布源扫描。"
                        ),
                        datasource_id=datasource_id,
                        table_name=table_name,
                        datasource_name=str(getattr(datasource, "name", "") or "").strip(),
                    ):
                        continue
                storage = "postgresql_view_v2"
                cursor_field = "row_key"
                partitioning = "row_index_range"
            elif datasource_type in DATABASE_SOURCE_TYPES:
                storage = "external_source"
                cursor_field = None
                partitioning = "server_cursor"
            elif datasource_type in API_SOURCE_TYPES:
                # API 接口数据源进入发布/同步前必须先有 resource binding（远端资源 +
                # 能力认证 + schema 指纹 + access_ref + dispatch 契约）。没有 binding 时
                # 旧文案把它误报成「数据同步不支持的数据源类型：http_api」，用户
                # 根本不知道该去补绑定（2026-10-20 真机项目 599 发布检查）。
                datasource_name = str(getattr(datasource, "name", "") or "").strip()
                if _skip_ignorable_source_issue(
                    code="source_scan_failed",
                    message=(
                        f"API 数据源「{datasource_name or datasource_id}」（id={datasource_id}）"
                        f"的资源 {table_name} 还没有完成远端资源绑定："
                        "接口型数据源必须先绑定接口资源并通过能力认证"
                        "（数据源详情 → 接口资源 / 绑定），再创建发布候选与同步批次。"
                    ),
                    datasource_id=datasource_id,
                    table_name=table_name,
                    datasource_name=datasource_name,
                    datasource_scope=False,
                    recommendation="恢复该接口资源的绑定与用户凭据，并通过能力认证后重新收集；不参与同步时仅豁免该来源。",
                ):
                    continue
            else:
                raise ValueError(
                    f"数据同步不支持的数据源类型：{datasource_type or '<empty>'}"
                )
            schema_snapshot = schema_snapshots.get(datasource_id)
            data_revision = data_revisions.get(datasource_id)
            if schema is None:
                if _skip_ignorable_source_issue(
                    code="source_schema_not_found",
                    message=(
                        f"发布计划无法解析来源表 {datasource_id}.{table_name}："
                        "该表名既不是物理表名也不是 table_ref 展示名，无法生成 Schema 指纹。"
                    ),
                    datasource_id=datasource_id,
                    table_name=table_name,
                    datasource_name=str(getattr(datasource, "name", "") or "").strip(),
                ):
                    continue
            schema_fingerprint = (
                schema_snapshot.fingerprint if schema_snapshot is not None else None
            ) or build_table_schema_fingerprint(schema.columns)
            if not schema_fingerprint:
                if _skip_ignorable_source_issue(
                    code="source_schema_fingerprint_unavailable",
                    message=(
                        f"数据源 {datasource_id}.{resolved_table_name} 有 Schema 快照但没有"
                        "可解析的 schema_fingerprint，不能生成发布计划来源条目。"
                    ),
                    datasource_id=datasource_id,
                    table_name=resolved_table_name,
                    datasource_name=str(getattr(datasource, "name", "") or "").strip(),
                ):
                    continue
            # 数据源「行范围」（排除条件）：文件源由 data-sync 直接查平台库视图，
            # 必须把**已编译好的保留谓词 SQL**带进发布计划（单一实现，避免两套口径）；
            # 在线源由主服务 SourceDataReader 读取时自动套用，无需此字段。
            row_filter_sql = None
            from services.source_row_scope import resolve_row_scope_from_config, validate_row_scope_columns
            row_scope = resolve_row_scope_from_config(datasource.config if isinstance(datasource.config, dict) else {})
            if row_scope:
                try:
                    validate_row_scope_columns(row_scope["exclusions"], source_columns.get(datasource_id, set()))
                except ValueError as exc:
                    raise ValueError(f"数据源 {datasource_id} 行范围无效（row_scope_invalid）：{exc}；请按当前Schema重新选择过滤字段。") from exc
            row_scope_fingerprint = hashlib.sha256(
                json.dumps(row_scope, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            ).hexdigest()
            if storage == "postgresql_view_v2":
                from services.source_row_scope import (
                    build_keep_jsonb_sql,
                    resolve_row_scope_from_config,
                )

                row_scope = resolve_row_scope_from_config(
                    datasource.config if isinstance(datasource.config, dict) else {}
                )
                if row_scope:
                    row_filter_sql = (
                        build_keep_jsonb_sql(
                            row_scope["exclusions"],
                            match_mode=row_scope["match_mode"],
                        )
                        or None
                    )
            derived = (getattr(schema, "semantic_metadata", None) or {}).get("instance_derivation") or {}
            materialization_scope = derived.get("materialization_scope") or {}
            prepared = {}
            if derived.get("result_fingerprint") and (derived.get("extraction_runtime_fingerprint") or derived.get("frozen_parent")):
                pinned_id = derived.get("data_revision_id")
                if pinned_id is not None:
                    data_revision = frozen_revisions.get((datasource_id, pinned_id))
                    if data_revision is None:
                        raise ValueError(f"来源表 {resolved_table_name} 保存的抽取数据版本不存在或与来源不符")
                prepared["prepared_extraction"] = {
                    "result_fingerprint": derived["result_fingerprint"],
                    "result_rows": derived.get("row_count"), "group_count": derived.get("group_count"),
                    "data_revision_id": derived.get("data_revision_id"),
                }
                if materialization_scope:
                    from services.sample_evidence import digest
                    prepared["materialization_scope"] = {
                        "kind": materialization_scope["kind"], "scope_fingerprint": digest(materialization_scope),
                        "absence_is_delete_evidence": materialization_scope.get("absence_is_delete_evidence") is True,
                    }
            scans.append({
                **prepared,
                "scan_id": f"ds-{datasource_id}-{resolved_table_name}",
                "datasource_id": datasource_id,
                "datasource_type": datasource_type,
                "table_name": resolved_table_name,
                "table_ref": schema.table_ref,
                "schema_name": schema.schema_name,
                "source_role": "lookup" if (datasource_id, table_name) in lookup_references
                and (datasource_id, table_name) not in materialization_references
                and not any(
                    str(rule.get("primary_source_table") or "").strip().lower()
                    in {str(table_name).lower(), str(resolved_table_name).lower(),
                        str(schema.table_ref or "").lower(), f"{schema.schema_name}.{resolved_table_name}".lower()}
                    and (not (rule.get("datasource_id") or rule.get("primary_source_datasource_id"))
                         or int(rule.get("datasource_id") or rule.get("primary_source_datasource_id")) == datasource_id)
                    for rule in class_identity_rules.values()
                ) else "materialization",
                "row_scope": row_scope,
                "row_scope_fingerprint": row_scope_fingerprint,
                "fields": sorted(references[(datasource_id, table_name)]),
                "row_count": int(schema.row_count or 0),
                "storage": storage,
                "cursor_field": cursor_field,
                "partitioning": partitioning,
                "access_ref": f"datasource:{datasource_id}",
                "schema_fingerprint": schema_fingerprint,
                "schema_snapshot_id": schema_snapshot.id if schema_snapshot is not None else None,
                "data_revision_id": data_revision.id if data_revision is not None else None,
                "data_fingerprint": data_revision.content_fingerprint if data_revision is not None else None,
                **({"row_filter_sql": row_filter_sql} if row_filter_sql else {}),
            })
        return scans


def _release_json_safe(value: Any) -> Any:
    """Convert persisted model values into deterministic JSON values."""

    if isinstance(value, dict):
        return {str(key): _release_json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_release_json_safe(item) for item in value]
    if hasattr(value, "isoformat"):
        return value.isoformat()
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _release_digest(value: Any) -> str:
    payload = json.dumps(
        _release_json_safe(value),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _mapping_definition_payload(item: Any) -> Dict[str, Any]:
    if isinstance(item, dict):
        return dict(item)
    dumper = getattr(item, "model_dump", None)
    if callable(dumper):
        try:
            value = dumper(exclude_none=True)
        except TypeError:
            value = dumper()
        return dict(value) if isinstance(value, dict) else {}
    return {
        key: getattr(item, key, None)
        for key in (
            "id",
            "mapping_definition_id",
            "status",
            "scope_suppressed",
            "mapping_type",
            "source",
            "target",
        )
        if hasattr(item, key)
    }


def _mapping_rule_ir_hash(rule: Dict[str, Any]) -> Optional[str]:
    mapping_ir = rule.get("mapping_ir")
    if not isinstance(mapping_ir, dict) or not mapping_ir:
        return None
    return _release_digest(mapping_ir)


def _runtime_mapping_snapshot_from_definitions(
    definitions: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Small fallback used by collection tests and degraded service adapters."""

    rules: List[Dict[str, Any]] = []
    type_counts: Dict[str, int] = {}
    ready_count = 0
    transform_count = 0
    for item in definitions or []:
        if not isinstance(item, dict) or mapping_definition_is_inactive(item):
            continue
        mapping_ir = item.get("_mapping_ir") if isinstance(item.get("_mapping_ir"), dict) else {}
        mapping_type = str(
            mapping_ir.get("mapping_type")
            or item.get("mapping_type")
            or (item.get("semantic_mapping") or {}).get("mapping_type")
            or "unknown"
        ).strip().lower() or "unknown"
        type_counts[mapping_type] = type_counts.get(mapping_type, 0) + 1
        if mapping_ir:
            ready_count += 1
        if mapping_ir.get("execution_plan") or mapping_type not in {"direct", "identity"}:
            transform_count += 1
        definition_id = item.get("id") or item.get("mapping_key") or item.get("mapping_definition_id")
        rules.append({
            "id": definition_id,
            "mapping_definition_id": definition_id,
            "mapping_type": mapping_type,
            "status": item.get("_mapping_rule_status") or item.get("status") or "missing",
            "rule_version_id": item.get("_mapping_rule_version_id"),
            "source_hash": item.get("_mapping_rule_source_hash"),
            "mapping_ir": mapping_ir,
            "validation_summary": item.get("_mapping_rule_validation_summary") if isinstance(item.get("_mapping_rule_validation_summary"), dict) else {},
        })
    return {
        "contract": "mapping-ir-bundle/v1",
        "rule_count": len(rules),
        "ready_rule_count": ready_count,
        "transformation_rule_count": transform_count,
        "mapping_type_counts": type_counts,
        "rules": rules,
    }


async def _attach_exact_mapping_rule_versions(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int,
    definitions: List[Dict[str, Any]],
    rule_version_ids: List[int],
) -> tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Attach the exact rule versions requested by a release candidate.

    A candidate is never allowed to silently fall back to the newest rule.  The
    returned issue rows make missing, cross-project, retired, or definition
    mismatches visible to the validation report while keeping the bundle
    collectable.
    """

    normalized_ids = sorted({int(item) for item in rule_version_ids if int(item) > 0})
    if not normalized_ids:
        return definitions, []
    rows = await db.execute(
        select(OntologyMappingRuleVersion).where(
            OntologyMappingRuleVersion.id.in_(normalized_ids),
            OntologyMappingRuleVersion.project_id == int(project_id),
            OntologyMappingRuleVersion.ontology_id == int(ontology_id),
        )
    )
    versions = {int(row.id): row for row in rows.scalars().all()}
    scope_cache = {}
    issues: List[Dict[str, Any]] = []
    missing = [item for item in normalized_ids if item not in versions]
    if missing:
        issues.append({
            "code": "mapping_rule_version_missing",
            "severity": "fatal",
            "target_type": "mapping_rule_version",
            "target": {"rule_version_ids": missing},
            "reason": "候选指定的映射规则版本不存在或不属于当前项目本体。",
            "recommendation": "重新收集发布候选，绑定仍然存在且属于当前本体的规则版本。",
        })
    by_definition: Dict[str, Any] = {}
    for version in versions.values():
        by_definition[str(version.mapping_definition_id or "").strip()] = version

    attached: List[Dict[str, Any]] = []
    for original in definitions:
        item = dict(original)
        definition_id = str(
            item.get("id") or item.get("mapping_definition_id") or ""
        ).strip()
        version = by_definition.get(definition_id)
        if version is None:
            attached.append(item)
            if definition_id:
                issues.append({
                    "code": "mapping_rule_version_unbound",
                    "severity": "error",
                    "mapping_definition_id": definition_id,
                    "target_type": "mapping_definition",
                    "target": {"mapping_definition_id": definition_id},
                    "reason": "候选指定的规则版本集合未覆盖该字段映射。",
                    "recommendation": "为每个活动字段映射绑定精确的可执行映射规则版本。",
                })
            continue
        status = str(version.status or "").strip().lower()
        item["_mapping_rule_version_id"] = int(version.id)
        item["_mapping_rule_status"] = str(version.status or "")
        if status not in {"ready", "published"}:
            item["_mapping_rule_issues"] = [{
                "code": "mapping_rule_version_not_executable",
                "message": (
                    f"候选绑定的映射规则版本状态为 {version.status or 'unknown'}，"
                    "尚不可执行。"
                ),
                "recommended_action": "重新确认并保存可执行规则版本后再生成发布候选。",
            }]
            issues.append({
                "code": "mapping_rule_version_not_executable",
                "severity": "error",
                "mapping_definition_id": definition_id,
                "target_type": "mapping_rule_version",
                "target": {
                    "mapping_definition_id": definition_id,
                    "rule_version_id": int(version.id),
                },
                "reason": (
                    f"候选绑定的映射规则版本状态为 {version.status or 'unknown'}，"
                    "尚不可执行。"
                ),
                "recommendation": "重新确认并保存可执行规则版本后再生成发布候选。",
            })
            attached.append(item)
            continue
        snapshot = version.ir_snapshot if isinstance(version.ir_snapshot, dict) else {}
        mapping_ir = snapshot.get("mapping_ir") if isinstance(snapshot.get("mapping_ir"), dict) else {}
        item["_mapping_ir"] = mapping_ir
        item["_mapping_rule_source_hash"] = snapshot.get("source_hash") or mapping_ir.get("source_hash")
        item["_mapping_rule_validation_summary"] = await freeze_mapping_observation(
            db, project_id, version.id, dict(version.validation_summary or {}), scope_cache)
        if not mapping_ir:
            issues.append({
                "code": "mapping_ir_missing",
                "severity": "error",
                "mapping_definition_id": definition_id,
                "target_type": "mapping_definition",
                "target": {"mapping_definition_id": definition_id, "rule_version_id": int(version.id)},
                "details": {"rule_version_id": int(version.id)},
                "reason": "候选绑定的映射规则版本没有可执行映射规则。",
                "recommendation": "重新保存规则画布并生成可执行映射规则。",
            })
        attached.append(item)
    return attached, issues


def _normalize_release_issue(issue: Any, *, fallback_code: str = "release_bundle_issue") -> Dict[str, Any]:
    if not isinstance(issue, dict):
        issue = {
            "code": fallback_code,
            "severity": "fatal",
            "reason": str(issue or "发布内容收集失败"),
            "recommendation": "修复发布内容收集错误后重新发起校验。",
        }
    result = dict(issue)
    result["code"] = str(result.get("code") or fallback_code).strip()
    severity = str(result.get("severity") or "error").strip().lower()
    result["severity"] = "error" if severity == "high" else severity
    result["reason"] = str(
        result.get("reason") or result.get("message") or "发布内容不满足组合版本要求。"
    ).strip()
    result["recommendation"] = str(
        result.get("recommendation") or result.get("next_action") or "按校验报告处理后重新校验。"
    ).strip()
    check = _ISSUE_CODE_TO_CHECK_KEY.get(result["code"], _UNCLASSIFIED_ISSUE_CHECK_KEY)
    result.update(rule_owner=f"ontology-release/{check}", change_basis=f"ontology-release/v1.yaml#{check}",
                  classification="registered" if result["code"] in _ISSUE_CODE_TO_CHECK_KEY else "unclassified_fallback")
    result.setdefault("target_ref", {
        key: result.get(key)
        for key in ("mapping_definition_id", "datasource_id", "table_name", "field_name", "target_object", "target_field")
        if result.get(key) not in (None, "")
    })
    target = result.get("target")
    target_ref = dict(result.get("target_ref") or {})
    if isinstance(target, dict) and target.get("rule_version_id") is not None:
        target_ref["rule_version_id"] = target["rule_version_id"]
    for key in ("mapping_definition_id", "relationship_key"):
        if result.get(key) not in (None, ""):
            target_ref.setdefault(key, result[key])
    if result.get("target_type") == "entity" and isinstance(target, str) and target:
        target_ref.setdefault("entity_key", target)
    result["target_ref"] = target_ref
    return result


def _classify_release_issue(issue: Any) -> Dict[str, Any]:
    from services.ontology_release_candidate_service import release_issue_is_publish_advisory

    result = _normalize_release_issue(issue)
    if release_issue_is_publish_advisory(result):
        if result["severity"] in {"error", "high", "fatal"}:
            result["severity"] = "warning"
        result.update(blocks_version_publish=False, blocks_data_sync=False, waivable=False)
        result.setdefault("impact", "当前本体可发布，相关数据准备工作可后续补齐。")
    return result


_RELEASE_SKIP_SCOPE = {
    **dict.fromkeys(INSTANCE_IDENTITY_ADVISORY_CODES, ("entity", "entity_key")),
    "generated_identity_attribute_upgrade_required": ("entity", "entity_key"),
    "mapping_ir_missing": ("mapping", "mapping_definition_id"),
    "mapping_rule_version_unbound": ("mapping", "mapping_definition_id"),
    "mapping_source_scan_mismatch": ("mapping", "mapping_definition_id"),
    "mapping_source_scan_ambiguous": ("mapping", "mapping_definition_id"),
    "mapping_source_scan_unresolved": ("mapping", "mapping_definition_id"),
    "competing_composition_mapping_sources": ("mapping", "mapping_definition_id"),
    "relationship_definition_binding_pending": ("relationship", "relationship_key"),
    "relationship_materialization_driver_missing": ("relationship", "relationship_key"),
    "relationship_endpoint_identity_missing": ("relationship", "relationship_key"),
}


def _release_scope_skips(issues: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """冻结可定位的执行缺口，供同步仅排除受影响的定义。"""
    from services.ontology_release_candidate_service import release_issue_is_publish_advisory

    rows = {}
    for raw in issues:
        issue = _normalize_release_issue(raw)
        code = issue["code"]
        if code not in _RELEASE_SKIP_SCOPE or not release_issue_is_publish_advisory(issue):
            continue
        scope_type, key = _RELEASE_SKIP_SCOPE[code]
        values = [issue["target_ref"].get(key)]
        if scope_type == "mapping":
            values.extend(issue.get("scope_mapping_ids") or [])
        for value in values:
            if value not in (None, ""):
                identifier = str(value)
                rows.setdefault((scope_type, identifier, code), {
                    "scope_type": scope_type, key: identifier, "code": code, "reason": issue["reason"],
                })
    return list(rows.values())


def _sample_data_condition_waived_issue(blocker: Dict[str, Any]) -> Dict[str, Any]:
    """数据条件（源表为空 / 没有可读持久化行）在候选里的留痕。

    它既不是"通过"，也不是"失败"，更不是"用户忽略过"（没有忽略记录可重新打开）：
    如实说明样例试跑未执行、不阻断发布与同步、无需用户决策（用户口径 2026-11-06）。
    """

    return _normalize_release_issue({
        "code": "mapping_rule_dry_run_sample_unavailable",
        "severity": "info",
        "sample_data_condition": True,
        "mapping_definition_id": blocker.get("mapping_definition_id"),
        "waivable": False,
        "blocks_version_publish": False,
        "blocks_data_sync": False,
        "reason": "源表当前没有可用于样例试跑的数据行，样例试跑未执行（数据条件，不阻断发布）。",
        "recommendation": "源表有数据后重新执行样例试跑即可；这不影响发布与同步，无需为此处理。",
    })


async def _ontology_structural_publish_blockers(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int,
) -> List[Dict[str, Any]]:
    """候选收集补齐本体结构类检查（与治理待办 can_publish 同口径）。

    此前对象/域结构、属性业务名重复、枚举说明、忽略映射契约、源结构识别只在
    治理待办中心阻断（can_publish=false），真实发布候选收集并不检查，出现
    “待办说不能发布，候选收集却能过”的口径漂移。这里补齐为发布候选级检查，
    issue code 映射到 release_validation_policies 的 check_key（见
    _ISSUE_CODE_TO_CHECK_KEY），可豁免、阻断正式版本发布。
    """
    from app.models import (
        DataSource,
        OntologyAttribute,
        OntologyDomain,
        OntologyEntity,
        OntologyFieldMapping,
    )
    from services.ontology_repository import normalize_ontology_attribute_business_name
    from services.tools.adapters.ontology import (
        _enum_attribute_description_issues,
        _ignored_mapping_attribute_visibility_conflicts,
        _issue,
        _project_schema_field_index,
    )

    issues: List[Dict[str, Any]] = []
    entities = (
        await db.execute(
            select(OntologyEntity).where(OntologyEntity.ontology_id == ontology_id).order_by(OntologyEntity.id)
        )
    ).scalars().all()
    attributes = (
        await db.execute(
            select(OntologyAttribute).where(OntologyAttribute.ontology_id == ontology_id).order_by(OntologyAttribute.id)
        )
    ).scalars().all()
    domains = (
        await db.execute(
            select(OntologyDomain).where(OntologyDomain.ontology_id == ontology_id).order_by(OntologyDomain.id)
        )
    ).scalars().all()
    mappings = (
        await db.execute(
            select(OntologyFieldMapping).where(
                OntologyFieldMapping.project_id == project_id,
                OntologyFieldMapping.ontology_id == ontology_id,
            )
        )
    ).scalars().all()

    from services.object_composition import competing_composition_mapping_sources

    datasource_ids = {row.datasource_id for row in mappings if row.datasource_id}
    if datasource_ids:
        schema_rows = (await db.execute(
            select(TableSchema).join(DataSource, DataSource.id == TableSchema.data_source_id).where(
                DataSource.project_id == project_id, TableSchema.data_source_id.in_(datasource_ids),
            )
        )).scalars().all()
        composition_tables = {
            (row.data_source_id, str(row.table_name or "").strip().casefold())
            for row in schema_rows
            if isinstance(row.semantic_metadata, dict) and row.semantic_metadata.get("composition")
        }
        for conflict in competing_composition_mapping_sources(attributes, mappings, composition_tables):
            attribute = conflict["attribute"]
            key = next((row.entity_key for row in entities if row.id == attribute.entity_id), "")
            issues.append({
                "code": "competing_composition_mapping_sources",
                "target_ref": {"entity_key": key, "field_name": conflict["attribute_key"]},
                "scope_mapping_ids": conflict["mapping_keys"],
                "reason": "中间表快照与原始来源表同时为这个属性供数，数据同步会跳过这些冲突的映射。",
                "recommendation": "如需同步该属性，请确定其取值来源并解除冲突映射。",
            })

    attrs_by_entity: dict[int, list[Any]] = {}
    for attribute in attributes:
        attrs_by_entity.setdefault(attribute.entity_id, []).append(attribute)
    domain_ids = {row.id for row in domains}
    entity_key_by_id = {row.id: row.entity_key for row in entities}

    for entity in entities:
        entity_key = str(entity.entity_key or "").strip()
        entity_name = str(entity.name_zh or "").strip() or entity_key or "未命名对象"
        if not attrs_by_entity.get(entity.id):
            # 用户 2026-10-11：空壳对象不再阻断发布（原本是 error，把"手动新建、还没建属性"的
            # 正常中间态判成发布阻断项；模型侧没有可填的"边界依据"入口，等于无法闭环）。
            # 降级为 warning：仍然报出来提醒，但不参与候选/发布的硬门禁。
            issues.append(
                _issue(
                    "entity_without_attributes",
                    "warning",
                    f"对象“{entity_name}”没有已落库属性。",
                    target_type="entity",
                    target=entity_key,
                    details={"recommended_action": "为对象补充属性；如果它只是暂时占位，可以先保留（不阻断发布）。"},
                )
            )
        if entity.domain_id is None:
            issues.append(
                _issue(
                    "unassigned_entities",
                    "error",
                    f"对象“{entity_name}”没有业务域归属。",
                    target_type="entity",
                    target=entity_key,
                    details={"recommended_action": "把对象分配到已有业务域。"},
                )
            )
        elif entity.domain_id not in domain_ids:
            issues.append(
                _issue(
                    "invalid_entity_domain",
                    "error",
                    f"对象“{entity_name}”归属的业务域不存在。",
                    target_type="entity",
                    target=entity_key,
                    details={"recommended_action": "把对象重新分配到已落库的业务域。"},
                )
            )
    for domain in domains:
        domain_name = str(domain.name_zh or "").strip()
        if domain.entity_count_cache == 0 and not any(
            entity.domain_id == domain.id for entity in entities
        ):
            issues.append(
                _issue(
                    "empty_domain",
                    "error",
                    f"业务域“{domain_name}”没有对象。",
                    target_type="domain",
                    target=domain.domain_key,
                    details={"recommended_action": "把对象分配到该业务域，或删除这个空业务域。"},
                )
            )

    attributes_by_business_name: dict[tuple[int, str], list[Any]] = {}
    for attribute in attributes:
        business_name = normalize_ontology_attribute_business_name(attribute.name_zh)
        if business_name:
            attributes_by_business_name.setdefault((attribute.entity_id, business_name), []).append(attribute)
    duplicate_targets = [
        f"{entity_key_by_id.get(entity_id, str(entity_id))}.{str(item.attr_key or '')}".strip(".")
        for (entity_id, _name), items in sorted(
            attributes_by_business_name.items(), key=lambda pair: (str(pair[0][0]), pair[0][1])
        )
        if len(items) > 1
        for item in items
    ]
    if duplicate_targets:
        issues.append(
            _issue(
                "duplicate_attribute_business_names",
                "error",
                "同一对象内存在中文业务名重复的属性。",
                target_type="ontology_attribute",
                target=ontology_id,
                details={
                    "duplicates": duplicate_targets[:20],
                    "recommended_action": "保留已有规范属性 key，合并来源与依据，删除重复属性。",
                },
            )
        )

    try:
        schema_field_index = await _project_schema_field_index(db, project_id=int(project_id))
        enum_issues = _enum_attribute_description_issues(
            attributes,
            schema_field_index,
            entity_key_by_id=entity_key_by_id,
        )
        if enum_issues:
            issues.append(
                _issue(
                    "enum_value_domain_description_incomplete",
                    "error",
                    "部分低基数枚举属性已有值域依据，但属性说明没有列出可选值、编码映射或样本已观察值。",
                    target_type="ontology_attribute",
                    target=ontology_id,
                    details={
                        "issue_count": len(enum_issues),
                        "examples": [
                            {
                                "entity_key": item.get("entity_key"),
                                "attribute_key": item.get("attribute_key"),
                            }
                            for item in enum_issues[:20]
                        ],
                        "recommended_action": "更新对应属性说明：完整值域写“可选值/值域”，只有样本时写“样本已观察值”。",
                    },
                )
            )
    except Exception as exc:
        logger.warning(
            "candidate collection enum/schema check unavailable for ontology %s: %s",
            int(ontology_id),
            str(exc)[:200],
        )

    # ignored 是字段级处置，纯技术字段不要求绑定隐藏属性（与
    # _normalize_ignored_field / coverage_completion_state 口径一致），
    # 因此不再报 ignored_mapping_without_attribute。
    attributes_by_id = {int(row.id): row for row in attributes if row.id}
    visible_conflicts = _ignored_mapping_attribute_visibility_conflicts(mappings, attributes_by_id)
    if visible_conflicts:
        issues.append(
            _issue(
                "ignored_mapping_attribute_visible",
                "error",
                "部分已标记不对外发布的源字段仍绑定可见本体属性。",
                target_type="field_mapping",
                target=ontology_id,
                details={
                    "count": len(visible_conflicts),
                    "recommended_action": "将对应本体属性设为 enabled=false；若字段应对外发布，则把该字段恢复为普通字段映射。",
                },
            )
        )

    try:
        from services.datasource_types import DOCUMENT_SOURCE_TYPES
        from services.ontology_modeling_scope import OntologyModelingScopeService

        structured_sources = (
            await db.execute(
                select(DataSource).where(
                    DataSource.project_id == project_id,
                    ~func.lower(DataSource.type).in_(sorted(DOCUMENT_SOURCE_TYPES)),
                )
            )
        ).scalars().all()
        schema_rows = (
            await db.execute(
                select(TableSchema).where(
                    TableSchema.data_source_id.in_([
                        int(item.id) for item in structured_sources if item.id is not None
                    ])
                )
            )
        ).scalars().all() if structured_sources else []
        schemas_by_datasource: dict[int, list[TableSchema]] = {}
        for schema_row in schema_rows:
            schemas_by_datasource.setdefault(int(schema_row.data_source_id), []).append(schema_row)
        completion_scope = await OntologyModelingScopeService(db).resolve_project(int(project_id))
        excluded_ids = {
            item.datasource_id
            for item in completion_scope.inventory
            if item.target_type == "datasource"
            and completion_scope.by_resource_key[item.resource_key].effective_state == "exclude"
            and completion_scope.by_resource_key[item.resource_key].descendant_state != "mixed"
        }
        incomplete_sources = []
        from services.data_access_schema_cache import local_datasources_with_rows
        from services.schema_field_semantics import datasource_data_import_status

        sources_with_rows = await local_datasources_with_rows(
            db, (source for source in structured_sources if source.id not in excluded_ids)
        )
        for datasource in structured_sources:
            if int(datasource.id) in excluded_ids:
                continue
            config = dict(datasource.config or {})
            # 「数据源数据导入」= 就绪门禁（2026-09-13 改口径）：文件源看业务行是否落库；
            # 库源看结构是否落库。字段中文语义不再阻断发布。
            import_state = datasource_data_import_status(
                config,
                datasource_type=str(datasource.type or ""),
                tables=schemas_by_datasource.get(int(datasource.id)),
                has_persisted_rows=datasource.id in sources_with_rows,
            )
            if import_state.get("blocking") is True:
                incomplete_sources.append({
                    "datasource_id": int(datasource.id),
                    "name": str(datasource.name or ""),
                    "import_status": import_state.get("status"),
                })
        if incomplete_sources:
            issues.append(
                _issue(
                    "source_schema_recognition_incomplete",
                    "error",
                    "项目中仍有数据源的数据尚未导入本系统，当前本体可能遗漏表、字段或没有可用数据。",
                    target_type="datasource",
                    target=project_id,
                    details={
                        "datasource_ids": [item["datasource_id"] for item in incomplete_sources],
                        "recommended_action": "先对这些数据源完成结构识别与数据导入，再继续本体建模。",
                    },
                )
            )
    except Exception as exc:
        logger.warning(
            "candidate collection schema recognition check unavailable for project %s: %s",
            int(project_id),
            str(exc)[:200],
        )

    return issues


async def collect_release_bundle(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int,
    semantic_revision_id: int,
    source_scans: List[Dict[str, Any]],
    mapping_rule_version_ids: Optional[List[int]] = None,
    ontology_snapshot: Optional[Dict[str, Any]] = None,
    mapping_snapshot: Optional[Dict[str, Any]] = None,
    compile_missing_simple_rules: bool = False,
) -> Dict[str, Any]:
    """Freeze all release inputs without short-circuiting on business defects.

    This is deliberately separate from :func:`build_publication_plan`: a
    candidate must be inspectable even when its executable mapping rules or source contract
    is incomplete.  The strict executable plan is built only after the
    validation/waiver gate has resolved every blocking issue.
    """

    from app.services.ontology_mapping_service import ontology_mapping_service
    from services.ontology_revision_service import content_hash

    issues: List[Dict[str, Any]] = []
    ontology, persisted_snapshot = await ontology_mapping_service.get_model_json(
        db,
        int(project_id),
        int(ontology_id),
    )
    snapshot = dict(ontology_snapshot or persisted_snapshot or {})
    if ontology is None:
        issues.append({
            "code": "ontology_model_missing",
            "severity": "fatal",
            "target_type": "ontology",
            "target": {"ontology_id": int(ontology_id)},
            "reason": "当前项目本体不存在，无法冻结组合版本。",
            "recommendation": "先完成本体建模并保存语义修订。",
        })
        snapshot.setdefault("ontology_id", int(ontology_id))
    else:
        snapshot.setdefault("ontology_id", int(getattr(ontology, "id", ontology_id)))
        snapshot.setdefault("ontology_version", getattr(ontology, "version", None))
        snapshot.setdefault("publish_namespace", getattr(ontology, "namespace", None))
    snapshot["semantic_revision_id"] = int(semantic_revision_id)
    snapshot.setdefault("semantic_revision_hash", content_hash(snapshot))

    # 结构体检（warning，不阻断）：把"业务编码身份 / 基数缺失 / 全单值关系"带进发布检查，
    # 避免它们在「身份可解析 + 映射全覆盖」的绿灯下溜过去（发布侧只读快照，不查 Schema）。
    structure_risk = _ontology_structure_risk_issue(snapshot)
    if structure_risk:
        issues.append(structure_risk)
    # 属性契约体检（度量口径 / 敏感标签）：与结构体检同属 warning 级提示，不阻断。
    attribute_contract_risk = _ontology_attribute_contract_issue(snapshot)
    if attribute_contract_risk:
        issues.append(attribute_contract_risk)

    raw_definitions = [
        _mapping_definition_payload(item)
        for item in await ontology_mapping_service.list_mapping_definitions(
            db,
            int(project_id),
            int(ontology_id),
        )
    ]
    active_definitions = [
        item for item in raw_definitions
        if not mapping_definition_is_inactive(item)
    ]
    # 忽略/未解决等「不活跃」字段处置也要随发布清单冻结，供版本回退时恢复；
    # 否则回退只恢复活跃映射，枚举表/测试表的「忽略」处置会丢失（变成未处置）。
    inactive_definitions = [
        item for item in raw_definitions
        if mapping_definition_is_inactive(item)
    ]
    if compile_missing_simple_rules and active_definitions:
        try:
            simple = [
                item for item in active_definitions
                if str(
                    (item.get("semantic_mapping") or {}).get("mapping_type")
                    if isinstance(item.get("semantic_mapping"), dict)
                    else item.get("mapping_type") or "direct"
                ).strip().lower()
                in {"direct", "identity", "type_cast", "date_format", "null_normalize"}
            ]
            if simple:
                await ontology_mapping_service.compile_selected_rule_canvases(
                    db,
                    project_id=int(project_id),
                    ontology_id=int(ontology_id),
                    definitions=simple,
                    updated_by="release_bundle_collection",
                )
        except Exception as exc:
            issues.append(_normalize_release_issue({
                "code": "mapping_rule_compile_failed",
                "severity": "fatal",
                "reason": f"简单映射规则编译失败：{exc}",
                "recommendation": "修复规则编译错误后重新收集发布候选。",
            }))

    try:
        if mapping_rule_version_ids:
            definitions, exact_issues = await _attach_exact_mapping_rule_versions(
                db,
                project_id=int(project_id),
                ontology_id=int(ontology_id),
                definitions=active_definitions,
                rule_version_ids=list(mapping_rule_version_ids),
            )
            issues.extend(exact_issues)
        else:
            definitions = await ontology_mapping_service._attach_latest_mapping_rule_ir(
                db,
                project_id=int(project_id),
                ontology_id=int(ontology_id),
                definitions=active_definitions,
            )
    except Exception as exc:
        definitions = active_definitions
        issues.append(_normalize_release_issue({
            "code": "mapping_rule_snapshot_failed",
            "severity": "fatal",
            "reason": f"映射规则版本快照收集失败：{exc}",
            "recommendation": "检查映射规则版本和数据库状态后重新收集候选。",
        }))

    # Executable mapping rules are checked independently from source/ontology checks so every
    # actionable defect survives in the frozen bundle.
    # 用户忽略过的作用域（治理待办的忽略处置）：同一口径在发布侧也不再阻断，只随包留痕。
    from services.ontology_governance_dispositions import (
        load_ignored_waiver_tokens,
        partition_by_waiver,
    )

    ignored_waiver_tokens = await load_ignored_waiver_tokens(db, project_id=int(project_id))
    waived_rule_blockers: List[Dict[str, Any]] = []
    issues.extend(
        _mapping_rule_blockers(
            definitions,
            ignored_waiver_tokens=ignored_waiver_tokens,
            waived_out=waived_rule_blockers,
        )
    )
    issues.extend(await _inline_lookup_capacity_issues(db, project_id, definitions))
    issues.extend(_mapping_ir_target_type_blockers(
        definitions,
        ignored_waiver_tokens=ignored_waiver_tokens,
        waived_out=waived_rule_blockers,
    ))
    try:
        m3_identity_issues, m3_identity_waived = partition_by_waiver(
            collect_m3_identity_contract_blockers(
                snapshot,
                definitions,
                namespace=str(snapshot.get("publish_namespace") or "").strip(),
            ),
            ignored_waiver_tokens,
        )
        issues.extend(m3_identity_issues)
        waived_rule_blockers.extend(m3_identity_waived)
    except Exception as exc:
        issues.append({"code": "ontology_identity_check_failed", "severity": "fatal", "reason": str(exc)})
    try:
        # 身份规则来源 Schema：blocker 形状为 `target_type="entity" + target=<对象 key>`
        # （2026-09-21 已与完成校验/待办对齐），按忽略作用域过滤后与预览路径同口径。
        identity_schema_issues, identity_schema_waived = partition_by_waiver(
            await ontology_mapping_service._identity_source_schema_blockers(
                db,
                project_id=int(project_id),
                ontology_snapshot=snapshot,
            ),
            ignored_waiver_tokens,
        )
        issues.extend(identity_schema_issues)
        waived_rule_blockers.extend(identity_schema_waived)
    except Exception as exc:
        # 数据源侧读取失败（2026-10-09）：归到 `source_reference`（error、可豁免、不连坐数据同步），
        # 不再按 fatal 挂在「发布内容完整性」下——那是"数据源的事"，错类别会把排查方向带偏。
        # 原始异常文案完整保留，用户据此定位是哪个数据源 / 哪张表。
        issues.append({
            "code": "source_schema_check_failed",
            "severity": "error",
            "reason": str(exc),
            "recommendation": "核对映射与身份规则引用的数据源是否仍存在、表名是否唯一；恢复后重新检查。",
        })
    try:
        issues.extend(
            partition_by_waiver(
                await ontology_mapping_service._mapping_field_type_blockers(
                    db,
                    definitions=definitions,
                    project_id=int(project_id),
                    repair_draft=False,
                ),
                ignored_waiver_tokens,
            )[0]
        )
    except Exception as exc:
        issues.append({"code": "mapping_type_check_failed", "severity": "fatal", "reason": str(exc)})
    issues.extend(_relationship_materialization_blockers(
        snapshot,
        ignored_waiver_tokens=ignored_waiver_tokens,
        waived_out=waived_rule_blockers,
        candidate_collection=True,
    ))
    issues.extend(_missing_identity_rule_blockers(
        snapshot,
        ignored_waiver_tokens=ignored_waiver_tokens,
        waived_out=waived_rule_blockers,
    ))
    issues.extend(
        await _collect_mapping_coverage_blockers(
            db,
            project_id=int(project_id),
            ontology_id=int(ontology_id),
            ignored_waiver_tokens=ignored_waiver_tokens,
            waived_out=waived_rule_blockers,
        )
    )
    # 本体结构类检查（对象/域结构、属性业务名重复、枚举说明、忽略映射契约、
    # 源结构识别）：与治理待办 can_publish 同口径，补齐候选收集的发布阻断。
    # 尽力而为：检查失败只记日志，不打断候选收集（已有 fatal 级完整性检查兜底）。
    try:
        from services.ontology_governance_dispositions import is_waived as _is_waived

        for structural_issue in await _ontology_structural_publish_blockers(
            db,
            project_id=int(project_id),
            ontology_id=int(ontology_id),
        ):
            # 本体结构类阻断项（对象/域结构、属性业务名重复、枚举说明、源结构识别…）
            # 同样按忽略作用域豁免：忽略过的结构问题不再拦住发布（2026-09-21 泛化口径）。
            if _is_waived(ignored_waiver_tokens, structural_issue):
                waived_rule_blockers.append(structural_issue)
                continue
            issues.append(structural_issue)
    except Exception as exc:
        logger.warning(
            "candidate collection structural publish blockers unavailable for ontology %s: %s",
            int(ontology_id),
            str(exc)[:200],
        )

    # **类型有损提示**（2026-10-11 P1）：有损映射不阻断发布，但必须在发布检查里看得见
    # （severity=warning、显式 blocks_*=False）。它不算"缺陷"，因此不参与豁免覆盖校验。
    try:
        for loss_issue in await _mapping_type_loss_issues(
            db,
            project_id=int(project_id),
            ontology_id=int(ontology_id),
        ):
            issues.append(_normalize_release_issue(loss_issue))
    except Exception as exc:
        logger.warning(
            "candidate collection type loss notices unavailable for ontology %s: %s",
            int(ontology_id),
            str(exc)[:200],
        )

    # 被忽略的阻断项统一留痕（severity=info、显式非阻断）：不拦住发布，但用户能在校验报告里
    # 看到"这条问题我忽略过、当前仍然存在"。放在所有批次之后而不是 `_mapping_rule_blockers`
    # 之后 —— 否则后置批次（M3 合同 / 身份规则 / 关系物化 / 覆盖率 / 本体结构）的豁免会被静默丢掉，
    # 校验报告里只剩"问题消失了"的错觉（2026-09-21 归一化时发现）。
    for waived in waived_rule_blockers:
        if waived.get("sample_data_condition"):
            # 数据条件（源表为空 / 没有可读持久化行）不是"用户忽略过"，也没有忽略记录可重新打开：
            # 单独留一条 info 说明「未执行（数据条件）」，既不说通过、也不当失败，且无需用户决策。
            issues.append(_sample_data_condition_waived_issue(waived))
            continue
        issues.append(_normalize_release_issue({
            "code": "governance_ignored_blocker_waived",
            "severity": "info",
            "mapping_definition_id": waived.get("mapping_definition_id"),
            "target_type": waived.get("target_type"),
            "target": waived.get("target"),
            # 显式声明非阻断：该 code 未登记到发布策略 check_key（finding 会归入 release_content_integrity
            # 那一行），不能靠声明默认值，必须自己说清"这是留痕、不是缺陷"。不阻断的依据是 severity=info：
            # `classify_quality_status` 只认 fatal/error，确认发布只认 severity∈{fatal,error}，
            # `ensure_waiver_covers_blocking_findings` 只要求 severity=error 的 finding 被豁免覆盖。
            "waivable": True,
            "blocks_version_publish": False,
            "blocks_data_sync": False,
            "reason": "该问题已在治理待办里被你忽略，不再阻断发布。",
            "recommendation": "如需重新处理，请在治理待办里「重新打开」这条问题。",
        }))

    if mapping_snapshot is None:
        snapshot_builder = getattr(ontology_mapping_service, "_build_runtime_mapping_snapshot", None)
        mapping_snapshot = (
            snapshot_builder(definitions)
            if callable(snapshot_builder)
            else _runtime_mapping_snapshot_from_definitions(definitions)
        )
    else:
        mapping_snapshot = dict(mapping_snapshot)
    rules = mapping_snapshot.get("rules") if isinstance(mapping_snapshot.get("rules"), list) else []
    for rule in rules:
        if isinstance(rule, dict):
            rule.setdefault("ir_hash", _mapping_rule_ir_hash(rule))
    mapping_snapshot["rules"] = rules
    from services.generated_identity_attribute_contract import publish_identity_writer_issues
    for issue in publish_identity_writer_issues(snapshot, mapping_snapshot):
        issues.append(_normalize_release_issue({
            **issue, "severity": "warning", "target": f"{issue['entity_key']}.{issue['attribute_key']}",
            "target_ref": {"entity_key": issue["entity_key"], "field_name": issue["attribute_key"]},
            "reason": "唯一标识的生成规则与对象定义不符，此对象的实例暂不写入。",
            "recommendation": "如需同步该对象的实例，请更新唯一标识生成规则。",
        }))
    mapping_snapshot.setdefault("contract", "mapping-ir-bundle/v1")
    mapping_snapshot["source_schema_refs"] = list(source_scans or [])
    resolved_sources = list(source_scans or [])
    if not resolved_sources:
        try:
            from services.ontology_governance_dispositions import is_waived

            # 来源准备度类问题：先收集成结构化阻断项，再按忽略作用域过滤（① 2026-09-21）。
            source_readiness_blockers: List[Dict[str, Any]] = []
            resolved_sources = await ontology_mapping_service._build_publication_source_scans(
                db,
                project_id=int(project_id),
                definitions=definitions,
                ontology_snapshot=snapshot,
                blockers_out=source_readiness_blockers,
            )
            for blocker in source_readiness_blockers:
                if is_waived(ignored_waiver_tokens, blocker):
                    # 来源收集晚于统一留痕循环，这里保留精确来源与原始故障原因。
                    issues.append(_normalize_release_issue({
                        **blocker,
                        "code": "governance_ignored_blocker_waived",
                        "original_code": blocker.get("code"),
                        "severity": "info",
                        "blocks_version_publish": False,
                        "blocks_data_sync": False,
                    }))
                    continue
                issues.append(_normalize_release_issue(blocker))
        except Exception as exc:
            # 同 `source_schema_check_failed`：来源引用收集本身失败属数据源侧事实，
            # 按 `source_reference`（error、可豁免）上报，不再 fatal。
            issues.append(_normalize_release_issue({
                "code": "source_scan_failed",
                "severity": "error",
                "reason": f"源 Schema 引用收集失败：{exc}",
                "recommendation": "核对映射引用的数据源与表名（存在、唯一、类型支持同步）后重新收集候选。",
            }))
    coherence_blockers, coherence_waived = partition_by_waiver(
        mapping_source_coherence_blockers(snapshot, mapping_snapshot, resolved_sources),
        ignored_waiver_tokens,
    )
    from services.ontology_release_candidate_service import coherence_issue_depends_on_unimported_source

    for blocker in coherence_blockers:
        if coherence_issue_depends_on_unimported_source(blocker, issues):
            blocker["details"] = {**blocker["details"], "source_import_pending": True}
        issues.append(blocker)
    for waived in coherence_waived:
        issues.append({
            **waived,
            "code": "governance_ignored_blocker_waived",
            "severity": "info",
            "blocks_version_publish": False,
            "blocks_data_sync": False,
            "reason": "该属性映射的问题已在治理待办里被忽略，执行计划将明确排除该规则。",
        })
    snapshot["semantic_revision_id"] = int(semantic_revision_id)
    rule_versions = [
        {
            "id": rule.get("rule_version_id"),
            "version_id": rule.get("rule_version_id"),
            "mapping_definition_id": rule.get("mapping_definition_id"),
            "ir_hash": rule.get("ir_hash") or _mapping_rule_ir_hash(rule),
            "source_hash": rule.get("source_hash"),
        }
        for rule in rules
        if isinstance(rule, dict) and rule.get("rule_version_id") is not None
    ]

    # 跨跳关系的「数据面可读性」（2026-10-15）：链路表可读时，计划下发的 relation_fetch_spec
    # 不该带「驱动表不在连接条件里」的错误条目（执行层会按连接键补 JOIN）。这里用 db 算一次，
    # 随 bundle 传给 build_executable_publication_plan；算不出来按「不可解析」保守处理。
    context_resolvable_relationship_keys: List[str] = []
    try:
        from services.relation_context_capability import resolvable_relationship_rule_keys

        snapshot_relationships = snapshot.get("relationships") or snapshot.get("relations") or []
        context_resolvable_relationship_keys = sorted(
            await resolvable_relationship_rule_keys(
                db,
                project_id=int(project_id),
                rules={
                    str(
                        item.get("relationship_key") or item.get("edge_name") or ""
                    ).strip(): item.get("relationship_rule")
                    if isinstance(item.get("relationship_rule"), dict)
                    else {}
                    for item in snapshot_relationships
                    if isinstance(item, dict)
                },
            )
        )
    except Exception as exc:  # noqa: BLE001 - 只是 spec 文案口径，失败不阻断发布
        logger.warning("关系上下文可读性判定失败，spec 按保守口径下发：%s", exc)

    classified_issues = [_classify_release_issue(item) for item in issues]
    bundle_record: Dict[str, Any] = {
        "status": "assembled",
        "project_id": int(project_id),
        "ontology_id": int(ontology_id),
        "semantic_revision_id": int(semantic_revision_id),
        "ontology_snapshot": snapshot,
        "ontology": snapshot,
        "context_resolvable_relationship_keys": context_resolvable_relationship_keys,
        "mapping_snapshot": mapping_snapshot,
        "mapping": mapping_snapshot,
        "mapping_rule_version_ids": sorted({int(item["id"]) for item in rule_versions if item.get("id") is not None}),
        "mapping_rule_versions": rule_versions,
        "mapping_definitions": [
            {
                key: value
                for key, value in item.items()
                if not str(key).startswith("_")
            }
            for item in definitions
            if isinstance(item, dict)
        ],
        "inactive_mapping_definitions": [
            {
                key: value
                for key, value in item.items()
                if not str(key).startswith("_")
            }
            for item in inactive_definitions
            if isinstance(item, dict)
        ],
        "source_scans": resolved_sources,
        "source_schema_refs": resolved_sources,
        "issues": classified_issues,
        "scope_skips": _release_scope_skips(classified_issues),
        "quality_policy": {
            "release_readiness": "blocked" if any(
                item["severity"] in {"error", "fatal"} for item in classified_issues
            ) else "ready",
            "on_identity_error": "block_run_before_sink",
            "on_conversion_error": "block_run_before_sink",
            "on_relation_error": "block_run_before_sink",
        },
    }
    bundle_record["mapping_bundle_manifest"] = {
        "mapping_snapshot": mapping_snapshot,
        "mapping_definitions": [
            {
                key: value
                for key, value in item.items()
                if not str(key).startswith("_")
            }
            for item in definitions
            if isinstance(item, dict)
        ],
        "mapping_rule_versions": rule_versions,
        "source_schema_refs": resolved_sources,
    }
    try:
        mapping_bundle = await build_mapping_bundle(
            db,
            project_id=int(project_id),
            ontology_id=int(ontology_id),
            semantic_revision_id=int(semantic_revision_id),
            manifest=bundle_record["mapping_bundle_manifest"],
            source_schema_refs=resolved_sources,
        )
        bundle_record["mapping_bundle"] = {
            "id": int(mapping_bundle.id),
            "bundle_no": int(mapping_bundle.bundle_no),
            "hash": str(mapping_bundle.content_hash),
        }
        bundle_record["mapping_bundle_id"] = int(mapping_bundle.id)
        snapshot["mapping_bundle_id"] = int(mapping_bundle.id)
        snapshot["mapping_bundle_no"] = int(mapping_bundle.bundle_no)
        snapshot["mapping_bundle_hash"] = str(mapping_bundle.content_hash)
    except Exception as exc:
        bundle_record["mapping_bundle"] = {}
        issues.append(_normalize_release_issue({
            "code": "mapping_bundle_missing",
            "severity": "fatal",
            "reason": f"不可变映射包创建失败：{exc}",
            "recommendation": "检查语义修订和映射包存储后重新收集候选。",
        }))
        bundle_record["issues"] = [_normalize_release_issue(item) for item in issues]

    from services.release_validation_service import build_release_content_hash

    bundle_record["release_content_hash"] = build_release_content_hash({
        "semantic_revision_id": int(semantic_revision_id),
        "semantic_revision_hash": snapshot.get("semantic_revision_hash"),
        "mapping_bundle_id": bundle_record.get("mapping_bundle_id"),
        "mapping_bundle_hash": (bundle_record.get("mapping_bundle") or {}).get("hash"),
        "mapping_rule_versions": rule_versions,
        "source_schema_refs": resolved_sources,
    })
    bundle_record["ontology_snapshot"] = snapshot
    bundle_record["ontology"] = snapshot
    # 用户忽略过的作用域随包冻结：执行计划生成时按同一口径豁免（不再阻断同步）。
    bundle_record["ignored_waiver_tokens"] = sorted(ignored_waiver_tokens)
    return bundle_record


# 收集阶段产生的每个 issue code 到发布策略项的确定性映射。
# 这里不再用子串/前缀模糊匹配，避免：
#  1) 同一个 issue 被 mapping_ir / mapping_dry_run / llm_structuring 重复生成；
#  2) 真实阻断（如 direct_mapping_type_mismatch、M3 命名类）因不匹配任何规则被静默丢弃。
# 任何未显式登记的 code 一律落到 release_content_integrity（fatal、不可豁免），
# 保证发布门禁在未知新 issue 面前保持失败关闭，而不是悄悄放行。
_ISSUE_CODE_TO_CHECK_KEY: Dict[str, str] = {
    # 组合发布内容完整性（fatal）
    "ontology_model_missing": "release_content_integrity",
    "mapping_bundle_missing": "release_content_integrity",
    "mapping_rule_snapshot_failed": "release_content_integrity",
    "mapping_rule_compile_failed": "release_content_integrity",
    "ontology_identity_check_failed": "release_content_integrity",
    "mapping_type_check_failed": "release_content_integrity",
    # 来源引用**收集本身失败**（2026-10-09 从 release_content_integrity 拆出）：表名歧义 /
    # 引用的数据源不存在 / 数据源类型不支持同步 / 读取 Schema 抛错——都是数据源侧事实，
    # 此前挂在「发布内容完整性」下当 fatal 且不可豁免，会以错误的类别硬卡本体发布与数据同步。
    # 现在单列 `source_reference`（error、可豁免、不连坐数据同步），原始异常文案仍作 reason 留痕。
    "source_scan_failed": "source_reference",
    "source_schema_check_failed": "source_reference",
    # 用户 2026-10-16（审计）："映射引用了**已删数据源**"从硬抛改为可豁免收集后，必须登记在这里，
    # 否则会落到 `_UNCLASSIFIED`（release_content_integrity：fatal + waivable:false）⇒
    # 我的 token 修好了"忽略"，"风险豁免"这条路仍走不通。归到 source_reference 同族
    # （数据源侧事实、error、可豁免、不连坐数据同步）。
    "mapping_source_datasource_missing": "source_reference",
    # 本体核心：身份规则与关系契约
    "identity_source_schema_unavailable": "ontology_core",
    "identity_source_schema_not_found": "ontology_core",
    "identity_source_schema_ambiguous": "ontology_core",
    "identity_source_field_not_found": "ontology_core",
    "identity_expression_field_not_found": "ontology_core",
    "missing_identity_rule": "ontology_core",
    "invalid_platform_identity": "ontology_core",
    "generated_identity_attribute_upgrade_required": "ontology_core",
    "relationship_endpoint_identity_missing": "ontology_core",
    "relationship_materialization_not_validated": "ontology_core",
    "relationship_materialization_driver_missing": "ontology_core",
    "missing_relationship_key": "ontology_core",
    "relationship_source_class_unresolved": "ontology_core",
    "relationship_target_class_unresolved": "ontology_core",
    # 本体结构类检查（候选收集与治理待办 can_publish 同口径）
    "entity_without_attributes": "ontology_core",
    "unassigned_entities": "ontology_core",
    "invalid_entity_domain": "ontology_core",
    "empty_domain": "ontology_core",
    # 用户 2026-10-16（审计 P0）：模型空壳族（完成校验 `adapters/ontology._issue` 产出的
    # `missing_entities` / `missing_attributes` / `missing_domains`）此前**没登记**，
    # 于是落到 `_UNCLASSIFIED` = release_content_integrity（fatal + waivable:false）⇒
    # 用户既忽略不了、也开不了风险豁免，还会连坐数据同步。它们是本体结构缺口（非内容/哈希），
    # 按同族归 `ontology_core`（error、可豁免、不连坐同步）。
    "missing_entities": "ontology_core",
    "missing_attributes": "ontology_core",
    "missing_domains": "ontology_core",
    "duplicate_attribute_business_names": "ontology_core",
    "enum_value_domain_description_incomplete": "ontology_core",
    "source_field_coverage_incomplete": "mapping_coverage",
    # 同上：完全没有任何字段映射 = 映射覆盖缺口，归 `mapping_coverage`（而不是 fatal 兜底类）
    "missing_field_mappings": "mapping_coverage",
    # 历史 code（候选收集已统一为 source_field_coverage_incomplete，旧 bundle 兼容）
    "mapping_coverage_incomplete": "mapping_coverage",
    "competing_composition_mapping_sources": "mapping_coverage",
    "ignored_mapping_without_attribute": "mapping_coverage",
    "ignored_mapping_attribute_visible": "mapping_coverage",
    # 可执行映射规则（IR、版本、目标类型与类型契约）
    "mapping_ir_missing": "mapping_ir",
    "mapping_ir_target_type_stale": "mapping_ir",
    "mapping_source_scan_mismatch": "mapping_ir",
    "mapping_source_scan_ambiguous": "mapping_ir",
    "mapping_source_scan_unresolved": "mapping_ir",
    "mapping_rule_version_missing": "mapping_ir",
    "mapping_rule_version_unbound": "mapping_ir",
    "mapping_rule_version_not_executable": "mapping_ir",
    "mapping_target_class_unresolved": "mapping_ir",
    "direct_mapping_type_mismatch": "mapping_ir",
    "source_representation_requires_transform": "mapping_ir",
    "mapping_type_does_not_resolve_type_mismatch": "mapping_ir",
    # 中高风险规则真实样例试跑
    "mapping_rule_dry_run_required": "mapping_dry_run",
    "mapping_rule_dry_run_failed": "mapping_dry_run",
    "mapping_rule_dry_run_provenance_unverified": "mapping_dry_run",
    # 数据条件（源表为空 / 没有可读持久化行）：样例试跑未执行，不是失败、不阻断。
    # 显式登记到 dry-run 行，避免落到未分类兜底（release_content_integrity / fatal 类别）
    # 把"数据条件"显示成"发布内容完整性"问题（门禁类别必须落在问题的所属方，见口径总纲 §4.2）。
    "mapping_rule_dry_run_sample_unavailable": "mapping_dry_run",
    # LLM 结构化
    "llm_structuring_source_not_text": "llm_structuring",
    # 来源准备度与类型依据
    "source_schema_not_found": "source_readiness",
    "source_schema_ambiguous": "source_readiness",
    "source_field_not_found": "source_readiness",
    "source_field_ambiguous": "source_readiness",
    "source_type_evidence_missing": "source_readiness",
    "source_type_evidence_conflict": "source_readiness",
    "source_type_evidence_insufficient": "source_readiness",
    "type_evidence_missing": "source_readiness",
    "source_schema_recognition_incomplete": "source_readiness",
    "source_import_not_admitted": "source_readiness",
    "source_field_unresolved_mass": "mapping_coverage",
    "source_backed_attribute_without_field_mapping": "mapping_coverage",
    "relationship_definition_binding_pending": "ontology_core",
    "relationship_materialization_data_blocked": "ontology_core",
    "relationship_materialization_contract_invalid": "ontology_core",
    "invalid_relationship_predicate": "ontology_core",
    "duplicate_entity_key": "ontology_core",
    "semantic_only_evidence_missing": "ontology_core",
    "isolated_entity_needs_closure_decision": "ontology_core",
    "isolated_entity_closure_action_pending": "ontology_core",
    "isolated_entity_closure_required": "ontology_core",
    "inline_lookup_capacity_exceeded": "mapping_ir",
    "missing_ready_mapping_rules": "mapping_ir",
    "questions_not_fully_validated": "ontology_core",
    # 目标兼容性（发布命名空间与 M3 命名）
    "missing_publish_namespace": "target_compatibility",
    "missing_m3_class_name": "target_compatibility",
    "ambiguous_m3_class_alias": "target_compatibility",
    "duplicate_m3_class_nickname": "target_compatibility",
    "duplicate_m3_relation_name": "target_compatibility",
    # 同步计划
    "publication_plan_not_ready": "publication_plan",
    # 结构体检（2026-11-01）：warning、不阻断、可豁免；必须显式登记，否则会落到
    # `_UNCLASSIFIED`（release_content_integrity：fatal + 不可豁免）把提示变成硬卡。
    "identity_contract_changed": "ontology_core",
    "ontology_structure_risk": "ontology_structure_risk",
    # 属性契约体检（度量口径不完整 / 敏感标签提示）：同样是 warning、不阻断。
    "ontology_attribute_contract_risk": "ontology_structure_risk",
}
_UNCLASSIFIED_ISSUE_CHECK_KEY = "release_content_integrity"


def validate_release_bundle(
    bundle: Dict[str, Any],
    *,
    policy: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """Turn collected business issues into complete user-facing Findings."""

    if policy is None:
        from services.release_validation_registry import load_release_validation_policy

        policy = load_release_validation_policy()
    checks = policy.get("checks") if isinstance(policy, dict) else []
    issues = [
        _classify_release_issue(item)
        for item in (bundle.get("issues") or [])
        if isinstance(item, dict)
    ]
    declaration_by_key = {
        str(declaration.get("check_key") or "").strip(): declaration
        for declaration in (checks if isinstance(checks, list) else [])
        if isinstance(declaration, dict)
    }

    issues_by_check: Dict[str, List[Dict[str, Any]]] = {}
    for issue in issues:
        code = str(issue.get("code") or "").strip().lower()
        check_key = _ISSUE_CODE_TO_CHECK_KEY.get(code, _UNCLASSIFIED_ISSUE_CHECK_KEY)
        issues_by_check.setdefault(check_key, []).append(issue)

    findings: List[Dict[str, Any]] = []
    for key, declaration in declaration_by_key.items():
        matching = issues_by_check.get(key, [])
        if not matching:
            findings.append({
                "check_key": key,
                "check_version": declaration.get("check_version") or policy.get("policy_version") or "v1",
                "category": declaration.get("category") or "未分类",
                "status": "passed",
                "severity": declaration.get("severity") or "info",
                "principle_code": declaration.get("principle_code") or key,
                "principle_title": declaration.get("principle_title") or key,
                "principle_description": declaration.get("principle_description") or "",
                "target_ref": {},
                "evidence_refs": [],
                "expected_result": {"status": "passed"},
                "actual_result": {"issue_count": 0},
                "impact": "",
                "recommendation": "继续保持当前发布合同。",
                "waivable": bool(declaration.get("waivable", False)),
                "blocks_version_publish": bool(declaration.get("blocks_version_publish", False)),
                "blocks_data_sync": bool(declaration.get("blocks_data_sync", False)),
            })
            continue
        for issue in matching:
            findings.append({
                "check_key": key,
                "check_version": declaration.get("check_version") or policy.get("policy_version") or "v1",
                "category": declaration.get("category") or "未分类",
                "status": "failed",
                "severity": issue.get("severity") or declaration.get("severity") or "error",
                "principle_code": declaration.get("principle_code") or key,
                "principle_title": declaration.get("principle_title") or key,
                "principle_description": declaration.get("principle_description") or "",
                "target_ref": issue.get("target_ref") or {},
                "evidence_refs": issue.get("evidence_refs") or [],
                "expected_result": {"status": "passed"},
                "actual_result": {
                    "code": issue.get("code"),
                    "message": issue.get("reason"),
                    "details": issue.get("details") if isinstance(issue.get("details"), dict) else {},
                },
                "impact": issue.get("impact") or "该问题会影响组合版本发布或数据同步资格。",
                "recommendation": issue.get("recommendation") or "按原则修复后重新校验。",
                "action_key": issue.get("action_key"),
                "action_payload": issue.get("action_payload") or {},
                "waivable": bool(issue.get("waivable", declaration.get("waivable", False))),
                "blocks_version_publish": bool(issue.get("blocks_version_publish", declaration.get("blocks_version_publish", False))),
                "blocks_data_sync": bool(issue.get("blocks_data_sync", declaration.get("blocks_data_sync", False))),
            })
    for row in findings:
        row["rule_owner"] = f"ontology-release/{row['check_key']}"
        row["change_basis"] = f"ontology-release/{policy.get('policy_version', 'v1')}.yaml#{row['check_key']}"
    return findings


def build_executable_publication_plan(
    bundle: Dict[str, Any],
    *,
    target: Dict[str, Any],
) -> Dict[str, Any]:
    """Build the strict data-sync contract from a resolved release bundle."""

    target_payload = target if isinstance(target, dict) else {}
    eligibility = target_payload.get("eligibility")
    if isinstance(eligibility, dict):
        target_key = str(target_payload.get("target_key") or "default").strip()
        eligibility = eligibility.get(target_key)
    if str(eligibility or "").strip().lower() != "ready":
        raise ValueError(
            "target eligibility 未达到 ready，不能生成可执行 publication plan"
        )
    mapping = bundle.get("mapping_snapshot") if isinstance(bundle.get("mapping_snapshot"), dict) else {}
    # 用户 2026-10-16（审计 P1）：这条"缺可执行映射规则"的硬 raise 原来排在下面传
    # `ignored_waiver_tokens` 之前 ⇒ 治理待办里忽略过也照样拦住（同族"读取侧 raise 在豁免之前"）。
    # 现在先按忽略作用域（`mapping:<id>`）过滤，被忽略的不再阻断。
    from services.ontology_governance_dispositions import partition_by_waiver
    from services.ontology_release_candidate_service import release_issue_is_publish_advisory

    missing_ir_rules: List[Dict[str, Any]] = []
    for rule in mapping.get("rules") or []:
        if not isinstance(rule, dict):
            continue
        if not isinstance(rule.get("mapping_ir"), dict) or not rule.get("mapping_ir"):
            mapping_id = str(rule.get("mapping_definition_id") or rule.get("id") or "")
            missing_ir_rules.append({
                "code": "mapping_ir_missing",
                "severity": "error",
                "message": (
                    f"映射规则 {mapping_id or '<unknown>'} 缺少可执行映射规则（mapping_ir_missing）"
                ),
                "reason": (
                    f"映射规则 {mapping_id or '<unknown>'} 缺少可执行映射规则（mapping_ir_missing）"
                ),
                "mapping_definition_id": mapping_id,
                "rule_version_id": rule.get("rule_version_id"),
                "mapping_targets": [{"mapping_definition_id": mapping_id}],
                "recommendation": "如需写入该属性，请重新生成并编译对应的映射规则。",
            })
    missing_ir_issues, _missing_ir_waived = partition_by_waiver(
        missing_ir_rules, bundle.get("ignored_waiver_tokens") or []
    )
    quality_policy = dict(bundle.get("quality_policy") or {})
    collected_issues = [_normalize_release_issue(item) for item in (bundle.get("issues") or [])]
    blocking = [
        item for item in [*collected_issues, *missing_ir_issues]
        if item["severity"] in {"fatal", "error"} and not release_issue_is_publish_advisory(item)
    ]
    scope_skips = bundle.get("scope_skips") or _release_scope_skips(collected_issues)
    skip_fields = {
        "entity": ("class", "class_name", "entity_key"),
        "relationship": ("relationship", "relationship_key", "relationship_key"),
        "mapping": ("attribute", "mapping_definition_id", "mapping_definition_id"),
    }
    projected = []
    for item in [*scope_skips, *_release_scope_skips(missing_ir_issues)]:
        if item.get("scope_type") in skip_fields:
            level, field, locator = skip_fields[item["scope_type"]]
            if item.get(locator):
                projected.append({
                    "level": level, field: item[locator], "code": item["code"], "message": item["reason"],
                })
    quality_policy["data_sync_skips"] = [*(quality_policy.get("data_sync_skips") or []), *projected]
    if str(quality_policy.get("release_readiness") or "").strip().lower() in {"blocked", "waiver_required"}:
        blocking.append({
            "code": "publication_plan_not_ready",
            "severity": "error",
            "reason": "组合版本校验尚未达到可执行状态。",
            "recommendation": "完成校验或按流程处理可豁免缺陷后再生成执行计划。",
        })
    if blocking:
        first = blocking[0]
        raise ValueError(f"{first.get('code')}: {first.get('reason')}")
    ontology_snapshot = dict(bundle.get("ontology_snapshot") or bundle.get("ontology") or {})
    plan = build_publication_plan(
        project_id=int(bundle.get("project_id") or 0),
        release_scope=dict(bundle.get("release_scope") or {"scope_type": "full"}),
        ontology_snapshot=ontology_snapshot,
        mapping_snapshot=mapping,
        source_scans=list(bundle.get("source_scans") or bundle.get("source_schema_refs") or []),
        quality_policy=quality_policy,
        # 治理待办里被忽略的作用域：同步计划侧同一口径豁免（不再阻断，只在计划里留痕）。
        ignored_waiver_tokens=bundle.get("ignored_waiver_tokens") or [],
        # 链路数据面可读的关系（collect_release_bundle 用 db 算好）：spec 不下发错误的规则问题。
        context_resolvable_relationship_keys=bundle.get("context_resolvable_relationship_keys") or [],
    )
    target_key = str(target_payload.get("target_key") or "default").strip()
    target_eligibility = dict(bundle.get("target_eligibility") or {})
    target_eligibility[target_key] = "ready"
    release_quality_status = str(
        bundle.get("release_quality_status") or "passed"
    ).strip().lower()
    if release_quality_status not in {"passed", "released_with_waiver"}:
        raise ValueError("当前本体版本发布质量状态不允许生成可执行 publication plan")
    validation = bundle.get("validation") if isinstance(bundle.get("validation"), dict) else {}
    return apply_release_validation_binding(
        plan,
        release_content_hash=str(bundle.get("release_content_hash") or ""),
        validation_snapshot_id=int(
            bundle.get("release_validation_snapshot_id")
            or bundle.get("validation_snapshot_id")
            or validation.get("snapshot_id")
            or 0
        ),
        validation_snapshot_hash=str(
            bundle.get("validation_snapshot_hash")
            or validation.get("snapshot_hash")
            or ""
        ),
        release_quality_status=release_quality_status,
        target_eligibility=target_eligibility,
    )
