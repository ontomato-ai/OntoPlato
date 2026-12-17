"""Consumer-side validation for the metadata-only publication plan."""

from __future__ import annotations
from .relationship_validation_evidence import relationship_validation_is_nonblocking

import hashlib
import json
import re
from copy import deepcopy
from typing import Any

from .quality import validate_publish_policy_declarations
from .relationship_validation_evidence import effective_relationship_materialization_status, RelationshipEvidenceUpgradeRequired, published_release_is_legacy


CONTRACT = "data-sync-plan/v1"
FORBIDDEN_RUNTIME_KEYS = frozenset({"rows", "object_datasets", "relation_datasets", "mql"})
RELEASE_BINDING_KEYS = (
    "release_content_hash",
    "release_validation_snapshot_id",
    "validation_snapshot_hash",
    "release_quality_status",
    "target_eligibility",
)
TARGET_ELIGIBILITY_STATES = frozenset({"ready", "blocked", "stale", "not_evaluated"})
UNSAFE_FAILURE_POLICY_VALUES = frozenset({
    "record_and_continue",
    "continue",
    "skip",
    "skip_row",
    "ignore",
    "null",
    "set_null",
    "return_null",
    "keep",
    "keep_original",
    "default",
    "use_default",
    "mark_pending_review",
    "allow_partial",
})
_TECHNICAL_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_M3_ATTRIBUTE_FIELD_MAX_LENGTH = 64


def _validate_m3_attribute_field_name(value: Any) -> str:
    field_name = str(value or "").strip()
    if not _TECHNICAL_IDENTIFIER.fullmatch(field_name):
        raise ValueError(f"不是合法 M3 技术标识：{field_name or '<empty>'}")
    if len(field_name) > _M3_ATTRIBUTE_FIELD_MAX_LENGTH:
        raise ValueError(
            f"不是合法 M3 技术标识：长度 {len(field_name)} 超过 {_M3_ATTRIBUTE_FIELD_MAX_LENGTH}"
        )
    return field_name


def _canonical_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _release_binding_identity(plan: dict[str, Any]) -> dict[str, Any]:
    binding = {key: deepcopy(plan.get(key)) for key in RELEASE_BINDING_KEYS}
    if not any(value not in (None, "", [], {}) for value in binding.values()):
        return {}
    return binding


def _find_forbidden_runtime_key(value: Any, path: str = "$") -> str | None:
    if isinstance(value, dict):
        for key, item in value.items():
            key_text = str(key)
            if key_text in FORBIDDEN_RUNTIME_KEYS:
                return f"{path}.{key_text}"
            found = _find_forbidden_runtime_key(item, f"{path}.{key_text}")
            if found:
                return found
    elif isinstance(value, list):
        for index, item in enumerate(value):
            found = _find_forbidden_runtime_key(item, f"{path}[{index}]")
            if found:
                return found
    return None


def _publication_plan_identity(plan: dict[str, Any]) -> dict[str, Any]:
    identity = {
        key: deepcopy(plan.get(key))
        for key in (
            "contract",
            "project_id",
            "release_scope",
            "ontology",
            "mapping",
            "sources",
            "quality_policy",
        )
    }
    release_binding = _release_binding_identity(plan)
    if release_binding:
        identity["release_binding"] = release_binding
    if plan.get("lineage_binding") is not None:
        identity["lineage_binding"] = deepcopy(plan["lineage_binding"])
    return identity


def is_lineage_execution(plan: dict[str, Any]) -> bool:
    binding = plan.get("lineage_binding")
    if binding is None:
        return False
    facts = {key: plan.get(key) for key in ("project_id", "ontology", "mapping", "sources")}
    expected = hashlib.sha256(_canonical_bytes(facts)).hexdigest()
    if not isinstance(binding, dict) or binding.get("contract") != "data-sync-lineage/v1" or binding.get("checksum") != expected:
        raise ValueError("血缘快照校验失败")
    return True


def recompute_publication_plan_checksum(plan: dict[str, Any]) -> dict[str, Any]:
    """Re-sign a plan after a deterministic release binding is added."""
    checksum = hashlib.sha256(_canonical_bytes(_publication_plan_identity(plan))).hexdigest()
    plan["plan_checksum"] = checksum
    plan["publication_plan_checksum"] = checksum
    plan["plan_id"] = f"dsp-{checksum[:32]}"
    return plan


def publication_target_key(target: dict[str, Any]) -> str:
    target = target if isinstance(target, dict) else {}
    target_type = str(target.get("target_type") or target.get("type") or "").strip().lower()
    normalized_type = "m3" if target_type == "onn" else target_type or "target"
    target_id = (
        target.get("id")
        or target.get("target_id")
        or target.get("target_key")
        or "primary"
    )
    return f"{normalized_type}:{target_id}"


def resolve_target_eligibility(plan: dict[str, Any], target_key: str) -> str:
    if is_lineage_execution(plan):
        declared = plan.get("target_eligibility") or {}
        return str(declared.get(target_key, declared.get("*", "not_evaluated")))
    quality_status = str(plan.get("release_quality_status") or "").strip().lower()
    if quality_status not in {"passed", "released_with_waiver"}:
        return "blocked"
    eligibility = plan.get("target_eligibility")
    if not isinstance(eligibility, dict):
        return "not_evaluated"
    value = eligibility.get(str(target_key or "").strip(), eligibility.get("*", "not_evaluated"))
    normalized = str(value or "not_evaluated").strip().lower()
    return normalized if normalized in TARGET_ELIGIBILITY_STATES else "not_evaluated"


def _waived_relationship_keys(waived_blocker_tokens: Any) -> frozenset[str]:
    """计划里被用户在治理待办里忽略的关系作用域（token `relationship:<key>`）。

    跨服务只传 token（`waived_blocker_tokens`），这里做字符串比对，不依赖平台代码。
    口径（2026-09-21 ③）：关系物化/端点身份这类问题被忽略后，消费侧**不再二次拦一遍**。
    """

    prefix = "relationship:"
    keys = {
        str(token or "").strip()[len(prefix):].strip()
        for token in (waived_blocker_tokens or [])
        if str(token or "").strip().startswith(prefix)
    }
    return frozenset(key for key in keys if key)


def _validate_relationship_materialization_drivers(
    ontology: dict[str, Any],
    *,
    waived_blocker_tokens: Any = None,
    allow_legacy_published: bool = False,
) -> None:
    waived_keys = _waived_relationship_keys(waived_blocker_tokens)
    relationships = ontology.get("relationships") or ontology.get("relations") or []
    for index, relationship in enumerate(relationships):
        if not isinstance(relationship, dict):
            raise ValueError(f"发布计划关系[{index}]必须是对象")
        relationship_key = str(
            relationship.get("relationship_key")
            or relationship.get("edge_name")
            or relationship.get("relation_name")
            or f"[{index}]"
        ).strip()
        definition = relationship.get("relationship_definition")
        if isinstance(definition, dict) and definition:
            # 延迟导入避免 context -> contracts 的模块初始化循环。
            from .context import is_materializable_relationship
            is_materializable_relationship(relationship, waived_relationship_keys=waived_keys)
            continue
        materialization_mode = str(
            relationship.get("materialization_mode") or "source_backed"
        ).strip().lower()
        if materialization_mode == "semantic_only":
            # Semantic edges are valid ontology facts but have no executable
            # relation dataset in a data-sync release.
            continue
        materialization_status = effective_relationship_materialization_status(
            relationship, allow_legacy_published=allow_legacy_published
        )
        # The producer persists this state for every relationship. Never
        # infer current validation from historical evidence when a malformed
        # or stale plan omits it; source-backed edges fail closed.
        if materialization_status != "validated" and not relationship_validation_is_nonblocking(relationship):
            if relationship_key in waived_keys:
                # 用户已在治理待办里忽略这条关系的问题 → 不再阻断（该关系不进入投影）
                continue
            if str(relationship.get("materialization_status") or "").strip().lower() == "validated":
                raise RelationshipEvidenceUpgradeRequired(relationship_key)
            raise ValueError(
                f"关系 {relationship_key} 的物化状态为 {materialization_status or '<empty>'}，"
                "必须先完成关系校验"
            )
        rule = relationship.get("relationship_rule")
        rule = rule if isinstance(rule, dict) else {}
        driver = rule.get("materialization_driver")
        driver = driver if isinstance(driver, dict) else {}
        if not str(driver.get("table") or "").strip():
            if relationship_key in waived_keys:
                continue
            raise ValueError(
                f"关系 {relationship_key} 缺少 "
                "relationship_rule.materialization_driver.table"
            )


def _validate_relationship_edge_names(ontology: dict[str, Any]) -> None:
    for index, relationship in enumerate(ontology.get("relationships") or []):
        if not isinstance(relationship, dict):
            continue
        relationship_key = str(
            relationship.get("relationship_key") or f"[{index}]"
        ).strip()
        edge_name = str(relationship.get("edge_name") or "").strip()
        if not edge_name:
            raise ValueError(f"关系 {relationship_key} 缺少发布计划必需的 edge_name")
        if not _TECHNICAL_IDENTIFIER.fullmatch(edge_name):
            raise ValueError(
                f"关系 {relationship_key} 的 edge_name 不是合法英文技术名：{edge_name}"
            )


def _validate_object_row_policies(ontology: dict[str, Any]) -> None:
    """校验对象行物化口径（``object_row_policy``）。

    用户 2026-10-09：宽表隐含维度的"按身份去重"（``distinct_by_identity``）与目标无关，
    必须由平台统一声明、统一收敛；这里只做**形状校验**，缺省视为 ``per_row``（向后兼容）。
    消费侧（pipeline/staging）按同一字段把同一身份的多行归并成一个对象 ——
    四个目标（M3/达梦/MySQL/PG）行为因此一致，禁止在 sink 里各写各的。
    """
    allowed = {"per_row", "distinct_by_identity"}
    for index, item in enumerate(ontology.get("classes") or []):
        if not isinstance(item, dict):
            continue
        raw = item.get("object_row_policy")
        if raw in (None, ""):
            continue
        value = str(raw).strip().lower()
        if value not in allowed:
            class_name = str(item.get("class_name") or f"[{index}]").strip()
            raise ValueError(
                f"本体对象 {class_name} 的 object_row_policy 取值非法：{raw!r}"
                f"（合法值：{sorted(allowed)}）"
            )


def _validate_ontology_technical_identifiers(ontology: dict[str, Any]) -> None:
    for index, item in enumerate(ontology.get("classes") or []):
        if not isinstance(item, dict):
            raise ValueError(f"发布计划本体对象[{index}]必须是对象")
        class_name = str(item.get("class_name") or "").strip()
        if not _TECHNICAL_IDENTIFIER.fullmatch(class_name):
            raise ValueError(
                f"本体对象技术标识不是合法标识：{class_name or '<empty>'}"
            )


def _validate_attribute_field_contract(ontology: dict[str, Any]) -> None:
    """Validate the exact attribute schema consumed by M3 writers.

    L0/L2 契约：属性物理字段名必须是合法技术标识（field_name 是 attr_key
    的恒等拷贝），且同一对象内归一化后不得碰撞。
    """
    for index, class_item in enumerate(ontology.get("classes") or []):
        if not isinstance(class_item, dict):
            continue
        class_name = str(
            class_item.get("class_name") or class_item.get("entity_key") or f"[{index}]"
        ).strip()
        fields: set[str] = set()
        folded_fields: set[str] = set()
        physical_fields: dict[str, str] = {}
        for attr_index, attribute in enumerate(
            class_item.get("attributes")
            or class_item.get("properties")
            or class_item.get("attrs")
            or []
        ):
            if not isinstance(attribute, dict):
                continue
            attr_key = str(
                attribute.get("attr_key")
                or attribute.get("attribute_key")
                or f"[{attr_index}]"
            ).strip()
            field_name = str(
                attribute.get("field_name")
                or attribute.get("attr_key")
                or ""
            ).strip()
            if not field_name:
                raise ValueError(
                    f"本体属性 {class_name}.{attr_key} 缺少技术键 field_name/attr_key"
                )
            try:
                _validate_m3_attribute_field_name(field_name)
            except ValueError as exc:
                raise ValueError(
                    f"本体属性 {class_name}.{attr_key} 的 field_name {exc}"
                ) from exc
            folded_name = field_name.casefold()
            if folded_name in folded_fields:
                raise ValueError(
                    f"本体对象 {class_name} 存在重复 field_name：{field_name}"
                )
            fields.add(field_name)
            folded_fields.add(folded_name)
            physical_key = field_name.replace("_", "").casefold()
            conflict = physical_fields.get(physical_key)
            if conflict and conflict != field_name:
                raise ValueError(
                    f"本体对象 {class_name} 的字段 {conflict} 与 {field_name} "
                    "在 M3 物理字段归一化后冲突"
                )
            physical_fields[physical_key] = field_name


def _validate_quality_policy(value: Any, path: str = "$.quality_policy") -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            _validate_quality_policy(item, f"{path}.{key}")
        return
    if isinstance(value, list):
        for index, item in enumerate(value):
            _validate_quality_policy(item, f"{path}[{index}]")
        return
    normalized = str(value or "").strip().lower()
    if normalized in UNSAFE_FAILURE_POLICY_VALUES:
        raise ValueError(
            f"发布计划禁止通过 {path}={normalized} 静默跳过或部分发布失败数据"
        )


def _dry_run_unavailable_due_to_sample_data_condition(summary: dict[str, Any]) -> bool:
    """平台侧同一判据（口径归一化，2026-09-21）。

    源表里没有可读数据（空表 / 没有持久化行）导致 Dry Run 没跑成，是**数据条件**，
    不是规则错误：平台发布预检与同步计划都只提示不阻断，消费侧（本服务）也必须同口径，
    否则同一个计划"平台放过、data-sync 拦住"。
    """

    if str(summary.get("status") or "").strip().lower() != "not_run":
        return False
    if str(summary.get("reason") or "").strip().lower() != "sample_rows_empty":
        return False
    diagnostics = summary.get("sample_diagnostics")
    diagnostics = diagnostics if isinstance(diagnostics, dict) else {}
    status = str(diagnostics.get("source_binding_status") or "").strip().lower()
    return status in {"source_table_empty", "missing_persisted_rows"}


def _dry_run_has_sample_data_condition(summary: dict[str, Any]) -> bool:
    """与平台的 dry_run_has_sample_data_condition 保持同一跨服务判据。"""
    if _dry_run_unavailable_due_to_sample_data_condition(summary):
        return True
    if str(summary.get("status") or "").strip().lower() not in {"insufficient", "sample_insufficient"}:
        return False
    try:
        passed = int(summary.get("passed_rows") or 0)
        failed = int(summary.get("failed_rows") or 0)
        skipped = int(summary.get("skipped_rows") or 0)
    except (TypeError, ValueError):
        return False
    return passed == 0 and failed == 0 and (
        bool(summary.get("sample_insufficient")) or skipped > 0
    )


def _mapping_ir_requires_dry_run(mapping_ir: dict[str, Any]) -> bool:
    """按映射 IR 的**风险合同**推导"是否需要真实样本 Dry Run"。

    与平台侧 `backend/services/mapping_rule_validation_contract.py::mapping_ir_requires_dry_run`
    **同源**：低风险（direct / identity / field_ignore / relationship_only / clean）不需要，
    其余（含未知、空壳 IR）按需要处理。

    为什么消费侧也要有一份（用户 2026-10-16：本体回退后这条"消不掉"）：老规则/老计划里
    `mapping_ir.validation_policy.required_before_publish` 可能缺失，原来这里直接 raise，
    而且**豁免判断在它之后** ⇒ 用户在治理待办里既看不到也忽略不了。
    新版平台会在下发计划前回填该字段（`data_sync_publication_plan._backfill_rule_validation_policy`），
    这份推导只用于兜住**旧计划**：能确定性推导就不该报错。
    改动本表必须同步平台侧那份，并用 `tests/test_publication_plan_contract.py` 的对齐用例兜住。
    """

    low_risk_types = {"direct", "identity", "field_ignore", "relationship_only", "clean"}
    mapping_type = str(mapping_ir.get("mapping_type") or "unknown").strip().lower()
    execution_plan = mapping_ir.get("execution_plan") if isinstance(mapping_ir.get("execution_plan"), list) else []
    step_types = {
        str(
            step.get("type")
            or step.get("node_subtype")
            or step.get("step_type")
            or ""
        ).strip().lower()
        for step in execution_plan
        if isinstance(step, dict)
    }
    if mapping_type == 'identity' and len(execution_plan) == 1 and step_types in ({'type_cast'}, {'cast'}):
        params = execution_plan[0].get('params') or {}
        if isinstance(params, dict) and str(params.get('target_type') or params.get('targetType') or '').strip().lower() in {'string','str','varchar','text'}:
            return False
    if step_types and step_types <= low_risk_types:
        return False
    if not step_types and mapping_type in low_risk_types:
        return False
    return True


def _validate_mapping_rule_dry_runs(
    mapping: dict[str, Any],
    *,
    waived_blocker_tokens: Any = None,
) -> None:
    waived = {
        str(item or "").strip()
        for item in (waived_blocker_tokens or [])
        if str(item or "").strip()
    }
    for rule in mapping.get("rules") or []:
        if not isinstance(rule, dict):
            continue
        mapping_ir = rule.get("mapping_ir") if isinstance(rule.get("mapping_ir"), dict) else {}
        mapping_id = rule.get("mapping_definition_id") or rule.get("id") or "<unknown>"
        validation_policy = (
            mapping_ir.get("validation_policy")
            if isinstance(mapping_ir.get("validation_policy"), dict)
            else {}
        )
        required_before_publish = validation_policy.get("required_before_publish")
        if not isinstance(required_before_publish, bool):
            # 用户 2026-10-16（现场：本体回退后发布被拦、忽略也无效）：新版平台会在下发计划前按契约
            # 回填这个字段（`_backfill_rule_validation_policy`），但**旧计划**仍可能缺。这里不再硬拦，
            # 改为**确定性推导**（与平台同一份风险合同）：
            #   · 低风险（direct/clean…）⇒ 本就不需要 Dry Run ⇒ 直接放行；
            #   · 需要 Dry Run ⇒ 走下面正常分支，`mapping:<id>` 的治理忽略照常生效。
            required_before_publish = _mapping_ir_requires_dry_run(mapping_ir)
        if not required_before_publish:
            continue
        summary = rule.get("validation_summary") if isinstance(rule.get("validation_summary"), dict) else {}
        from .sample_evidence import mapping_evidence_current, mapping_observation_invalidated
        if mapping_observation_invalidated(summary):
            raise ValueError(f"映射规则 {mapping_id} 的来源观察已失效，请重验并生成新计划")
        if str(summary.get("status") or "not_run").strip().lower() == "passed" or _dry_run_has_sample_data_condition(summary):
            if not mapping_evidence_current(summary, rule.get("rule_version_id")):
                raise ValueError(f"映射规则 {mapping_id} 缺少与当前版本绑定的受控样例试跑证据，请重验并生成新计划")
            continue
        # 计划里已记录"被用户在治理待办里忽略"的作用域（`waived_blocker_tokens`）→ 同口径放行
        if f"mapping:{mapping_id}" in waived:
            continue
        if summary.get('status') in {'failed','error'}:
            raise ValueError(f"映射规则 {mapping_id} 的样例试跑未通过，不能启动发布")
        raise ValueError(
            f"映射规则 {mapping_id} 尚未取得有效的样例试跑证据，不能启动发布"
        )


def _validate_source_revision_context(sources: list[Any]) -> None:
    for index, source in enumerate(sources):
        if not isinstance(source, dict):
            raise ValueError(f"发布计划 sources[{index}]必须是对象")
        schema_snapshot_id = source.get("schema_snapshot_id")
        if schema_snapshot_id is not None:
            try:
                if int(schema_snapshot_id) <= 0:
                    raise ValueError
            except (TypeError, ValueError) as exc:
                raise ValueError(f"发布计划 sources[{index}].schema_snapshot_id 必须是正整数") from exc
            if not str(source.get("schema_fingerprint") or "").strip():
                raise ValueError(f"发布计划 sources[{index}]缺少 schema_fingerprint")
        data_revision_id = source.get("data_revision_id")
        if data_revision_id is not None:
            try:
                if int(data_revision_id) <= 0:
                    raise ValueError
            except (TypeError, ValueError) as exc:
                raise ValueError(f"发布计划 sources[{index}].data_revision_id 必须是正整数") from exc
            if not str(source.get("data_fingerprint") or "").strip():
                raise ValueError(f"发布计划 sources[{index}]缺少 data_fingerprint")
        delete_capability = str(source.get("delete_capability") or "none").strip().lower()
        if delete_capability not in {"none", "tombstone", "native"}:
            raise ValueError(f"发布计划 sources[{index}].delete_capability 无效")
        change_set_id = str(source.get("change_set_id") or "").strip()
        if change_set_id and not str(source.get("change_set_checksum") or "").strip():
            raise ValueError(f"发布计划 sources[{index}]缺少 change_set_checksum")


def plan_user_selected_candidate(plan: dict[str, Any]) -> bool:
    """用户是否在数据同步时显式选择了本体版本。

    显式选择即视为用户确认按所选版本同步：允许 superseded 历史版本，
    并允许携带已知缺陷的版本（release_quality_status 非 passed），
    由预检列出问题、用户决定跳过哪些受影响部分后继续同步。
    """
    release_scope = plan.get("release_scope")
    return bool(
        isinstance(release_scope, dict)
        and release_scope.get("user_selected_release_candidate")
    )


def _validate_version_binding(plan: dict[str, Any], *, require_published_candidate: bool = False) -> None:
    if is_lineage_execution(plan):
        return
    binding = plan.get("version_binding")
    if binding is None:
        if require_published_candidate:
            raise ValueError("执行计划必须绑定已发布的发布候选")
        return
    if not isinstance(binding, dict):
        raise ValueError("发布计划 version_binding 必须是对象")
    for key in (
        "ontology_id",
        "ontology_version",
        "semantic_revision_id",
        "mapping_bundle_id",
        "semantic_revision_hash",
        "mapping_bundle_hash",
        *RELEASE_BINDING_KEYS,
    ):
        top_value = plan.get(key)
        bound_value = binding.get(key)
        if top_value is None and key not in RELEASE_BINDING_KEYS:
            top_value = plan.get("ontology", {}).get(key)
        if top_value is not None and bound_value != top_value:
            raise ValueError(f"发布计划 version_binding.{key} 与固定版本字段不一致")

    candidate_values = {}
    for key in ("release_candidate_id", "release_candidate_status", "release_candidate_hash"):
        value = plan.get(key)
        if value is None:
            value = plan.get("ontology", {}).get(key)
        if value is None:
            value = binding.get(key)
        candidate_values[key] = value
        if value is not None and binding.get(key) != value:
            raise ValueError(f"发布计划 version_binding.{key} 与固定版本字段不一致")

    if require_published_candidate:
        top_level_values = {
            key: plan.get(key)
            for key in (
                "release_candidate_id",
                "release_candidate_status",
                "release_candidate_hash",
            )
        }
        if any(value in (None, "", [], {}) for value in top_level_values.values()):
            raise ValueError("执行计划缺少完整的发布候选摘要")
        try:
            valid_id = int(top_level_values["release_candidate_id"]) > 0
        except (TypeError, ValueError):
            valid_id = False
        if not valid_id:
            raise ValueError("执行计划必须包含有效的 release_candidate_id")
        candidate_status = str(
            top_level_values["release_candidate_status"] or ""
        ).strip().lower()
        user_selected = plan_user_selected_candidate(plan)
        allowed_candidate_statuses = (
            {"published", "superseded"} if user_selected else {"published"}
        )
        if candidate_status not in allowed_candidate_statuses:
            raise ValueError(
                "执行计划 release_candidate_status 必须为 published 或 superseded"
                if user_selected
                else "执行计划 release_candidate_status 必须为 published"
            )
        for key, top_value in top_level_values.items():
            ontology_value = plan.get("ontology", {}).get(key)
            bound_value = binding.get(key)
            if ontology_value != top_value or bound_value != top_value:
                raise ValueError(f"发布计划 {key} 与固定版本字段不一致")

        release_binding = {
            key: plan.get(key)
            for key in RELEASE_BINDING_KEYS
        }
        if any(value in (None, "", [], {}) for value in release_binding.values()):
            raise ValueError("执行计划缺少完整的发布校验快照和目标资格绑定")
        try:
            snapshot_id_valid = int(release_binding["release_validation_snapshot_id"]) > 0
        except (TypeError, ValueError):
            snapshot_id_valid = False
        if not snapshot_id_valid:
            raise ValueError("执行计划必须包含有效的 release_validation_snapshot_id")
        quality_status = str(release_binding["release_quality_status"] or "").strip().lower()
        if user_selected:
            # 用户显式选择版本：允许携带已知缺陷的版本，缺陷在预检中列出并交由用户决定跳过范围。
            if not quality_status:
                raise ValueError("执行计划 release_quality_status 不能为空")
        elif quality_status not in {"passed", "released_with_waiver"}:
            raise ValueError(
                "执行计划 release_quality_status 必须为 passed 或 released_with_waiver"
            )
        eligibility = release_binding["target_eligibility"]
        if not isinstance(eligibility, dict) or not eligibility:
            raise ValueError("执行计划 target_eligibility 必须是非空对象")
        for target_key, state in eligibility.items():
            normalized_key = str(target_key or "").strip()
            normalized_state = str(state or "").strip().lower()
            if not normalized_key or normalized_state not in TARGET_ELIGIBILITY_STATES:
                raise ValueError("执行计划 target_eligibility 包含无效目标状态")
        for key, top_value in release_binding.items():
            if binding.get(key) != top_value:
                raise ValueError(f"发布计划 version_binding.{key} 与固定版本字段不一致")


def _identity_payload(plan: dict[str, Any]) -> dict[str, Any]:
    return _publication_plan_identity(plan)


def validate_publication_plan(
    value: dict[str, Any],
    *,
    verify_checksum: bool = True,
    require_published_candidate: bool = False,
    deep_copy: bool = True,
) -> dict[str, Any]:
    """Validate one publication plan.

    Validation itself never mutates the input.  ``deep_copy=False`` lets
    read-only hot paths (e.g. re-validating a plan that was pinned and
    verified moments ago) skip the full-document copy, which costs tens of
    milliseconds for megabyte-sized plans.  Callers that intend to mutate the
    returned plan (e.g. ``bind_publication_plan_targets``) must keep the
    default copy.
    """
    if not isinstance(value, dict):
        raise ValueError("发布计划必须是对象")
    plan = deepcopy(value) if deep_copy else value
    if plan.get("contract") != CONTRACT:
        raise ValueError(f"不支持的发布计划合同：{plan.get('contract') or '<empty>'}")
    if int(plan.get("project_id") or 0) <= 0:
        raise ValueError("发布计划缺少有效 project_id")
    if not isinstance(plan.get("ontology"), dict):
        raise ValueError("发布计划 ontology 必须是对象")
    if not isinstance(plan.get("mapping"), dict):
        raise ValueError("发布计划 mapping 必须是对象")
    if not isinstance(plan.get("sources"), list):
        raise ValueError("发布计划 sources 必须是数组")
    _validate_source_revision_context(plan["sources"])
    _validate_ontology_technical_identifiers(plan["ontology"])
    _validate_object_row_policies(plan["ontology"])
    _validate_attribute_field_contract(plan["ontology"])
    # 计划里记录了"用户在治理待办里忽略过的作用域"：关系物化同样按 `relationship:<key>` 放行，
    # 避免平台已豁免、消费侧二次拦一遍（2026-09-21 ③）。
    # 关系实例执行条件在投影阶段按关系判定，结构计划可含仅定义的关系。
    _validate_relationship_edge_names(plan["ontology"])
    _validate_quality_policy(plan.get("quality_policy") or {})
    validate_publish_policy_declarations(plan.get("quality_policy") or {})
    # 样例观察随计划留痕，执行依赖由映射规则及来源合同决定。
    _validate_version_binding(
        plan,
        require_published_candidate=require_published_candidate,
    )
    forbidden_path = _find_forbidden_runtime_key(plan)
    if forbidden_path:
        raise ValueError(f"发布计划禁止包含运行期数据载荷：{forbidden_path}")
    if verify_checksum:
        expected = hashlib.sha256(_canonical_bytes(_identity_payload(plan))).hexdigest()
        if str(plan.get("plan_checksum") or "") != expected:
            raise ValueError("发布计划 checksum 不匹配")
        if str(plan.get("plan_id") or "") != f"dsp-{expected[:32]}":
            raise ValueError("发布计划 plan_id 不匹配")
        if require_published_candidate:
            publication_checksum = str(plan.get("publication_plan_checksum") or "")
            if not publication_checksum or publication_checksum != expected:
                raise ValueError("发布计划 publication_plan_checksum 与固定计划不一致")
    return plan


def bind_publication_plan_targets(
    value: dict[str, Any],
    targets: list[dict[str, Any]],
) -> dict[str, Any]:
    """Freeze the exact per-target eligibility map into a batch plan."""
    plan = validate_publication_plan(
        value,
        require_published_candidate=True,
    )
    if not isinstance(targets, list) or not targets:
        raise ValueError("同步批次没有可绑定的发布目标")
    declared = plan.get("target_eligibility")
    declared = declared if isinstance(declared, dict) else {}
    quality_status = str(plan.get("release_quality_status") or "").strip().lower()
    bound: dict[str, str] = {}
    for target in targets:
        key = publication_target_key(target)
        state = declared.get(key, declared.get("*", "not_evaluated"))
        state = str(state or "not_evaluated").strip().lower()
        if state not in TARGET_ELIGIBILITY_STATES:
            state = "not_evaluated"
        if quality_status not in {"passed", "released_with_waiver"} and not plan_user_selected_candidate(plan) and not is_lineage_execution(plan):
            # 用户显式选择版本时不再因发布质量状态强制阻断目标，
            # 缺陷由预检列出并交由用户决定跳过范围。
            state = "blocked"
        bound[key] = state
    plan["target_eligibility"] = bound
    plan["version_binding"] = {
        **dict(plan.get("version_binding") or {}),
        "target_eligibility": deepcopy(bound),
    }
    recompute_publication_plan_checksum(plan)
    return validate_publication_plan(
        plan,
        require_published_candidate=True,
    )


__all__ = [
    "CONTRACT",
    "FORBIDDEN_RUNTIME_KEYS",
    "RELEASE_BINDING_KEYS",
    "TARGET_ELIGIBILITY_STATES",
    "UNSAFE_FAILURE_POLICY_VALUES",
    "_validate_attribute_field_contract",
    "bind_publication_plan_targets",
    "publication_target_key",
    "recompute_publication_plan_checksum",
    "resolve_target_eligibility",
    "validate_publication_plan",
]
