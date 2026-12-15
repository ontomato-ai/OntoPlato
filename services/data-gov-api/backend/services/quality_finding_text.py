"""质量发现面向用户的文案整理助手（纯函数，只做展示层回译，不写库）。

历史留痕里存在三类“用户看不懂”的文案：老话术（编译器覆盖、错误码建议）、
“样例行”行号、以及同步服务的 limit=/observed= 原始字节数。这里的纯函数把
它们统一回译成业务视角的中文，供待办中心与集中质量中心共用，避免两处各写一套。
"""

from __future__ import annotations

import re
from typing import Any

from services.ontology_workbench_quality import _LIVE_RELATIONSHIP_KINDS

_LEGACY_EXISTING_CUSTOM_COMPLEX_RULE_MESSAGE = "已有人工或复杂规则，简单编译器不会覆盖。"
_LEGACY_MAPPING_RULE_RECOMMENDATION = "根据错误码、表、字段和目标属性修正规则后重新编译或发布。"
# 历史留痕里用过的旧「简单映射编译器」口径正文：工具更名为 batch_compile_mapping_rules
# 后，这些已落库的旧文案仍需回译到当前规范文案，避免旧记录继续暴露过时术语。
_LEGACY_EXISTING_CUSTOM_COMPLEX_RULE_MESSAGES = {
    _LEGACY_EXISTING_CUSTOM_COMPLEX_RULE_MESSAGE,
    "该字段已配置人工规则或复杂规则；简单映射编译器不会覆盖已有规则，请直接在规则画布中维护该规则。",
}
_LEGACY_EXISTING_CUSTOM_COMPLEX_RULE_RECOMMENDATIONS = {
    "该字段已配置人工规则或复杂规则，简单映射编译器不会自动覆盖；请在规则画布中直接检查并调整该规则。",
}
_LEGACY_MAPPING_SOURCE_SCAN_RE = re.compile(
    r"(?:(mapping_source_scan_(?:mismatch|ambiguous|unresolved)):\s*)?"
    r"映射规则 \S+ 的行级来源与对象 (.+?) 的身份主表不在同一可定位扫描。$"
)
_SAMPLE_ROW_TAIL_RE = re.compile(r"[，,；;]?\s*样例行[：:][^。]*。?$")
_SYNC_BUDGET_TAIL_RE = re.compile(r"[；;]\s*limit=(\d+)\s*,\s*observed=(\d+)\s*$")
_SOURCE_TYPE_EVIDENCE_MISSING_KIND = "source_type_evidence_missing"
_SOURCE_TYPE_EVIDENCE_MISSING_DESCRIPTION = (
    "这条映射引用的来源字段暂时无法确认类型：可能是字段名已经变化，"
    "也可能是该数据源还没有完成结构识别。"
)
_SOURCE_TYPE_EVIDENCE_MISSING_RECOMMENDATION = (
    "先确认该来源字段在当前数据源结构里存在；若数据源还没完成结构识别，"
    "重新执行结构识别后再编译和发布。"
)
_SOURCE_TYPE_EVIDENCE_MISSING_CAUSE = (
    "编译时没能在数据源结构里定位到该字段的类型依据（字段名可能已变化，"
    "或该数据源尚未完成结构识别）。"
)


def _existing_custom_complex_rule_texts() -> tuple[str, str]:
    # 与映射服务的规范文案保持单一事实源（延迟导入避免环）
    from app.services.ontology_mapping_service import (
        EXISTING_CUSTOM_COMPLEX_RULE_MESSAGE,
        EXISTING_CUSTOM_COMPLEX_RULE_RECOMMENDATION,
    )

    return EXISTING_CUSTOM_COMPLEX_RULE_MESSAGE, EXISTING_CUSTOM_COMPLEX_RULE_RECOMMENDATION


def _format_gb(value: str) -> str:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return value
    return f"约{number / (1024 ** 3):.1f} GB"


def friendly_finding_description(
    description: Any,
    *,
    source_type: Any = None,
    source_ref: Any = None,
) -> str:
    """把留痕中的原始说明整理成用户可读的中文说明。"""
    text = str(description or "").strip()
    source_ref = source_ref if isinstance(source_ref, dict) else {}
    code = str(source_ref.get("code") or "").strip()
    # 兼容已留存的发布预检说明，原始记录保留供追溯。
    legacy_scan = _LEGACY_MAPPING_SOURCE_SCAN_RE.search(text)
    if legacy_scan:
        from services.mapping_source_coherence import mapping_source_coherence_text

        scan_code = legacy_scan[1] or governance_finding_kind(source_ref)
        if scan_code in {"mapping_source_scan_mismatch", "mapping_source_scan_ambiguous", "mapping_source_scan_unresolved"}:
            description, _ = mapping_source_coherence_text(scan_code, attribute="")
            return f"对象「{legacy_scan[2]}」：{description}"
        return (
            f"系统无法确认对象「{legacy_scan[2]}」的属性取值表能否与对象主表对应。"
            "请核对字段映射和对象身份设置里的数据源与完整表名。"
        )
    # 预检把问题码附在说明前，页面只展示说明正文。
    text = re.sub(r"^mapping_source_scan_(?:mismatch|ambiguous|unresolved):\s*", "", text)
    # 老话术回译：编译器不会覆盖已有规则
    if code == "existing_custom_complex_rule" and text in _LEGACY_EXISTING_CUSTOM_COMPLEX_RULE_MESSAGES:
        message, _ = _existing_custom_complex_rule_texts()
        return message
    # 老话术回译：被标记忽略的映射不是失败，编译会跳过
    if code == "inactive_mapping" and text in {
        "字段映射不是当前可执行映射。",
        "该字段的映射已标记为忽略，不参与本次编译。",
    }:
        return "该字段的映射已标记为忽略（不参与建模），编译时自动跳过，无需处理。"
    # 来源字段类型依据（2026-09-17）：历史话术把「来源字段根本找不到」也写成
    # 「缺少受治理的类型依据，请先重新执行数据源结构识别」，还把内部契约名
    # （field_type_evidence/v1）暴露给用户，责任归错且看不懂。这里统一回译成
    # 「两种可能都提、并给出核对动作」的说法；新留痕已按定位结果分码
    # （source_field_not_found vs source_type_evidence_missing）。
    if code == _SOURCE_TYPE_EVIDENCE_MISSING_KIND or "缺少受治理的类型依据" in text:
        return _SOURCE_TYPE_EVIDENCE_MISSING_DESCRIPTION
    # 同步资源预算：把 limit=/observed= 原始字节数转成 GB
    if str(source_type or "").strip() == "remote_data_sync_run" or "字节数超过上限" in text:
        def _replace(match: re.Match) -> str:
            return f"（允许{_format_gb(match.group(1))}，实际{_format_gb(match.group(2))}）"
        text = _SYNC_BUDGET_TAIL_RE.sub(_replace, text)
    # 有效性类发现：把“样例行：0、1、2、3、4”这类行号尾巴去掉，
    # 真正的样例值已在处理建议中给出，避免行号被误读成异常取值
    if "不符合类型" in text:
        text = _SAMPLE_ROW_TAIL_RE.sub("", text).rstrip("，,；; ")
        if text and not text.endswith("。"):
            text += "。"
    return text


def friendly_finding_recommendation(
    recommendation: Any,
    *,
    source_type: Any = None,
    source_ref: Any = None,
) -> str:
    """把留痕中的处理建议整理成用户可读的中文建议。"""
    text = str(recommendation or "").strip()
    source_ref = source_ref if isinstance(source_ref, dict) else {}
    code = str(source_ref.get("code") or "").strip()
    if code == "existing_custom_complex_rule" and (
        text == _LEGACY_MAPPING_RULE_RECOMMENDATION
        or text in _LEGACY_EXISTING_CUSTOM_COMPLEX_RULE_RECOMMENDATIONS
    ):
        _, recommendation_text = _existing_custom_complex_rule_texts()
        return recommendation_text
    # 老话术回译：被忽略映射不需要“修正规则后重新编译”
    if code == "inactive_mapping" and text == _LEGACY_MAPPING_RULE_RECOMMENDATION:
        return "如需让该字段参与建模，请在数据映射中恢复该映射后重新编译。"
    # 来源字段类型依据：历史建议是编译器的笼统话术（"修正规则后重新编译"），
    # 与说明里的"重新执行结构识别"自相矛盾；统一成先核对字段、再按需重跑识别。
    if code == _SOURCE_TYPE_EVIDENCE_MISSING_KIND:
        return _SOURCE_TYPE_EVIDENCE_MISSING_RECOMMENDATION
    # 同步服务的“data 步骤日志”是执行器内部术语
    if str(source_type or "").strip() == "remote_data_sync_run" and "data 步骤" in text:
        return "查看该次同步运行的数据处理步骤日志，确认处理的数据范围是否超过单次运行上限，调整后重新执行对应数据范围。"
    return text


def friendly_finding_cause(
    cause: Any,
    *,
    source_type: Any = None,
    source_ref: Any = None,
) -> str:
    """把留痕里的原因整理成与说明口径一致的中文（避免"说明说 A、原因说 B"）。"""

    text = str(cause or "").strip()
    source_ref = source_ref if isinstance(source_ref, dict) else {}
    code = str(source_ref.get("code") or "").strip()
    if code == _SOURCE_TYPE_EVIDENCE_MISSING_KIND:
        return _SOURCE_TYPE_EVIDENCE_MISSING_CAUSE
    return text


def friendly_finding_title(
    description: Any,
    *,
    table_name: Any = None,
    field_name: Any = None,
) -> str:
    """无表/字段定位的质量发现，用说明的首句作为可读标题，而不是笼统的“质量发现”。"""
    table_name = str(table_name or "").strip()
    field_name = str(field_name or "").strip()
    if table_name or field_name:
        return ""
    first = str(description or "").strip()
    for separator in ("：", ":", "。", "；", ";", "\n"):
        if separator in first:
            first = first.split(separator, 1)[0]
    first = first.strip()
    return first[:60] if first else ""


def governance_finding_kind(source_ref):
    """读取质量发现的留痕类型，兼容三种键：issue_kind（候选收集）/ issue_code（发布预检）/ finding_type。"""
    source_ref = source_ref if isinstance(source_ref, dict) else {}
    return str(
        source_ref.get("issue_kind")
        or source_ref.get("issue_code")
        or source_ref.get("finding_type")
        or ""
    ).strip()


def governance_finding_is_live_covered(source_ref, description=None):
    """该发现是否已被就绪度实时检查权威覆盖（治理待办/集中质量中心统一跳过，避免重复与「复活」）。"""
    kind = governance_finding_kind(source_ref)
    if kind in _LIVE_RELATIONSHIP_KINDS:
        return True
    if not isinstance(source_ref, dict) or source_ref.get("stage") != "mapping_publish_preflight":
        return False
    if kind in {"missing_relationship_materialization_driver_table", "mapping_rule_dry_run_provenance_unverified"}:
        return True  # 工作稿按当前规则重新检查，历史同步尝试仅用于追溯。
    # 旧同步计划会丢弃问题类型和定位，只识别已知的精确历史文案。
    return bool(kind == "publication_plan_contract_invalid"
                and source_ref.get("target_type") == "ontology"
                and re.fullmatch(
                    r"关系 \S+ (?:的数据状态为 [\w<>-]+，必须先完成关系校验|缺少 relationship_rule\.materialization_driver\.table)"
                    r"|映射规则 \S+ 的样例试跑缺少绑定当前版本的受控来源证据；请改用项目受控来源样本重新执行",
                    str(description or ""),
                ))


# 数据同步/发布的前置条件检查 —— 不进本体治理待办的「发布流程手续」族。
#
# 判定口径（新加发布预检 blocker 时按这一句归类，不要再逐个纠结）：
#   **它的修复动作是不是「改本体/映射内容」？**
#   - 不是（重新校验快照、重新发布、换/选版本、换个变更集）→ 属发布流程自身的操作
#     前置，登记到本集合：不进本体治理待办，原始提示留在同步预检响应与同步记录里。
#   - 是（补对象/属性/映射/身份/覆盖率）→ 是本体的内容缺陷，继续进本体治理待办
#     （多数已由就绪度实时检查权威覆盖，见 governance_finding_is_live_covered）。
#
# 为什么必须登记：留痕由 record_mapping_publish_failure 写死为 blocking，任何"条件已满足
# 但没人 resolve"的留痕都会以「本体治理阻断项」的形式长期挂着 —— 用户报过的
# 「没有已发布的本体版本候选」以及现网 11/31/41 三个项目的「发布校验快照已变化」都是这一族。
#
# 过期策略（两套，不需要逐条造判据）：
#   ① 通用：下一次同步预检成功时 record_mapping_publish_success 会把该项目的 sync_preflight
#      留痕统一 resolve（本族默认走这条）；
#   ② 条件型：只有「一条便宜查询就能判定事实」时才用（见 _RELEASE_CANDIDATE_PRECONDITION_KINDS）。
#      例如「发布校验快照是否仍然有效」要重算 scope hash + 内容哈希，贵且易漂移，故不加判据——
#      隐藏后留着 open 只是一条诚实的「当时被拦过」凭证，对用户零影响。
_SYNC_PRECONDITION_KINDS = {
    # 项目还没有本体 / 还没有可用的已发布版本
    "ontology_model_missing",
    "release_candidate_required",
    "release_candidate_not_found",
    "release_candidate_not_published",
    # 发布校验快照缺失、未完成或与正式版本不一致；建模范围在发布后变化
    "release_validation_stale",
    # 增量变更没能映射到已发布版本的来源表扫描范围
    "incremental_source_scope_empty",
    # 所选正式版本带已知缺陷或校验证据过期（由 data-sync 侧产生）
    "release_quality_not_syncable",
    # API 读取范围由专用同步入口生成，与本体字段/映射是否正确无关。
    # 历史预检留痕仍保留供追溯，不得反向阻止本体发布。
    "api_source_dispatch_key_required",
    # ── 目标侧结构冲突（2026-10-10 用户口径补登记）──────────────────────────
    # `m3_schema_type_mismatch`：目标命名空间已有同名字段，类型与当前本体不一致。
    # **按上面那句判据**：它的修复动作是「**新建命名空间 + 全量同步 + 切默认命名空间**」，
    # 不是「改本体/映射内容」（把本体属性类型改成 varchar 只是把差异抹平、丢掉原本要的
    # date 语义）。所以它属"发布流程自身的操作前置"，只该出现在数据同步（一键同步弹框讲清
    # 原因 + 命名空间管理里新建），**不该**在本体治理待办里冒充「数据质量阻断」。
    # 真机现场（项目现场截图 2026-10-10）：这条曾以 blocking 的数据质量发现挂在治理待办，
    # 用户明确指出"两个维度上的东西，不能塞一个新的阻断给前面的步骤"。
    "m3_schema_type_mismatch",
    "m3_schema_read_failed",
    "m3_namespace_conflict",
    "target_capability_blocked",
}

# 目标侧结构冲突（M3 硬边界等）：与"发布流程手续"同族（都不进本体治理待办），
# 但单独成集，因为它们在**写入侧**也要被识别（不落库），并且要在同步弹框里给出专用出路。
TARGET_SIDE_SYNC_KINDS = {
    "m3_schema_type_mismatch",
    "m3_schema_read_failed",
    "m3_namespace_conflict",
    "target_capability_blocked",
}

# 其中「有没有可用的已发布版本」这一族：一旦项目发布了任意版本，这些留痕描述的条件
# 就不再成立，可以在读取待办时顺手 resolve（与 ontology_model_missing 同一机制）。
_RELEASE_CANDIDATE_PRECONDITION_KINDS = {
    "release_candidate_required",
    "release_candidate_not_found",
    "release_candidate_not_published",
}


def governance_finding_is_sync_precondition(source_ref):
    """该发现是否属于数据同步/发布的「流程手续」前置条件（而非本体质量问题）。

    这类发现来自数据同步预检，表达的是「这次同步能不能开始」的手续完备度（项目是否已有
    本体、是否已有可用的已发布版本、发布校验是否仍然有效、增量变更能不能找到扫描范围、
    目标端结构是否冲突），修复动作都不是改本体内容。它们应回到数据同步流程检查，
    不出现在本体治理待办中心。
    """
    return governance_finding_kind(source_ref) in _SYNC_PRECONDITION_KINDS


def governance_finding_is_target_side(source_ref):
    """该发现是否属于**目标侧**（目标能力 / 远端结构冲突），而不是本体/映射/数据质量。

    唯一事实源：本文件的 `TARGET_SIDE_SYNC_KINDS`（读侧隐藏与写侧不落库共用它，
    避免两处清单漂移）。写入侧的显式标记（`responsibility=target` / `target_side` /
    `sync_handling=target_capability`）由 `quality_governance_chain` 判，见那里的说明。
    """
    return governance_finding_kind(source_ref) in TARGET_SIDE_SYNC_KINDS


def governance_finding_sync_precondition_resolved(
    source_ref,
    *,
    has_ontology: bool,
    has_published_release_candidate: bool,
) -> bool:
    """前置条件类留痕是否已经过期（条件已满足，应在读取时 resolve）。

    条件与类型一一对应：`ontology_model_missing` 看项目有没有本体；
    `release_candidate_*` 看项目有没有已发布的本体版本。调用方一次拉取只查一次事实，
    避免多条留痕重复查询。
    """
    kind = governance_finding_kind(source_ref)
    if kind == "ontology_model_missing":
        return bool(has_ontology)
    if kind in _RELEASE_CANDIDATE_PRECONDITION_KINDS:
        return bool(has_ontology) and bool(has_published_release_candidate)
    return False


# 同步执行结果留痕：整批同步失败（remote_data_sync_run）与同步通过标记
# （remote_data_sync_check）不是「数据质量」发现——它们的原始错误/结果已在数据同步
# 模块的同步记录里展示，不应再进入数据质量中心或本体治理待办；行级失败
# （remote_data_sync_row_failure）才是数据值问题，仍走数据质量中心。
_SYNC_EXECUTION_SOURCE_TYPES = {
    "remote_data_sync_run",
    "remote_data_sync_check",
}


def governance_finding_is_sync_execution(source_type):
    """判断一条质量发现是否来自「同步执行结果」留痕（整批失败/通过标记）。"""
    return str(source_type or "").strip() in _SYNC_EXECUTION_SOURCE_TYPES
