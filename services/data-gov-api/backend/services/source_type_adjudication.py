"""字段类型裁决（唯一口径）：导入后**自动定稿**，用户不参与；规则定不了的才交 AI 补判。

背景（用户 2026-10-11 拍板）：
- 导入（结构识别）一结束，就该把每一列的"最终类型"定下来并落库，而不是等到映射编译/发布预检
  才发现"属性类型 ≠ 源字段类型"；
- **不要让用户裁决**：判据本身是确定性的（声明类型 / 物理类型 / 值域画像），代码能定的代码定；
  只有"依据不足或规则无法裁决"的极少列才需要 AI 用工具补判断；
- 模板导入里有**带字段类型的模板**（`template_excel.TEMPLATE_KINDS["standard"]` 的三行表头
  「英文表头 / 字段类型 / 中文注释」，以及结构归一化产出的声明），这类**声明是权威输入**，不是猜测。

判据优先级（冲突时按此裁决）：
    ① 声明类型（模板/AI 归一化声明）
    ② 物理类型（Parquet / JSON / DDL 的真实类型）
    ③ 值域画像推荐（`field_type_evidence/v1` 的 `recommended_type`）
    ④ 兜底 `varchar`
**但声明/物理类型与数据不相容时以数据为准**（照声明写下去必然失败），同时把这次裁决写成
`issues` 留痕（例如"模板声明 int、值全是文字"），提示修正模板，而不是静默按声明落库。
"""

from __future__ import annotations

from typing import Any, Mapping

# 值域画像的 `recommended_type` 是**治理类型**（varchar/double/date…），
# `type_semantics.family` 要的是**语义族**（与 `field_type_contract._SEMANTIC_FAMILY_ALIASES`
# 的受控清单一致：identifier/numeric/date/timestamp/boolean/text）。换算只认这张显式表。
GOVERNANCE_TYPE_TO_SEMANTIC_FAMILY: dict[str, str] = {
    "varchar": "text",
    "text": "text",
    "string": "text",
    "int": "numeric",
    "bigint": "numeric",
    "double": "numeric",
    "decimal": "numeric",
    "numeric": "numeric",
    "float": "numeric",
    "date": "date",
    "timestamp": "timestamp",
    "datetime": "timestamp",
    "boolean": "boolean",
    "bool": "boolean",
}

DECISION_SOURCES = (
    "declared",              # 声明类型可用且与数据相容
    "profile_over_declared",  # 声明与数据不相容 ⇒ 以值域画像为准（留痕）
    "physical",              # 物理类型可用且与数据相容
    "profile_over_physical",  # 物理类型与数据不相容 ⇒ 以值域画像为准（留痕）
    "profile",               # 只有值域画像
    "fallback",              # 什么依据都没有 ⇒ varchar
    "user_declaration",      # 用户声明空值域的类型，不是验证结论
)
USER_TYPE_DECLARATION = "user_empty_domain_declaration"


def empty_domain_reason(evidence: Mapping[str, Any]) -> str:
    """区分全量扫描无非空值、没有活动行，以及根本没有可靠证据。"""
    if (evidence.get("contract") != "field_type_evidence/v1"
            or evidence.get("status") != "insufficient"
            or evidence.get("non_null_count") != 0
            or not isinstance(evidence.get("null_count"), int)):
        return ""
    if evidence["null_count"] > 0:
        return "no_non_null_values"
    value_tags = evidence.get("value_tags")
    if isinstance(value_tags, Mapping) and value_tags.get("basis") == "full_scan":
        return "no_active_rows"
    return ""


def semantic_family(governance_type: Any) -> str:
    """治理类型 → 语义族（未知类型返回空串，由调用方兜底）。"""

    from services.field_type_contract import canonical_governance_type

    canonical = canonical_governance_type(governance_type)
    return GOVERNANCE_TYPE_TO_SEMANTIC_FAMILY.get(str(canonical or "").strip().lower(), "")


def types_are_compatible(left: Any, right: Any) -> bool:
    """声明/物理类型 与 值域画像推荐 是否**相容**（能否直接落库）。

    判据：
    - 同一语义族即相容（`int` vs `bigint`、`varchar` vs `text`）；
    - **单向放宽相容**：声明 `timestamp`、观察值只有日期（画像推荐 `date`）⇒ 以声明为准
      （声明更宽，不会写失败）。反向（声明 `date`、观察值带时间）不算相容，以数据为准。
    - 无法归族时退化为"字面相同才算相容"，避免把未知类型当兼容。
    """

    from services.field_type_contract import canonical_governance_type

    left_canonical = canonical_governance_type(left)
    right_canonical = canonical_governance_type(right)
    left_family = semantic_family(left_canonical)
    right_family = semantic_family(right_canonical)
    if not left_family or not right_family:
        return bool(left_canonical) and left_canonical == right_canonical
    if left_family == right_family:
        return True
    return (left_family, right_family) in {("timestamp", "date")}


def _text(value: Any) -> str:
    return str(value or "").strip()


def _samples(evidence: Mapping[str, Any]) -> list[str]:
    values = evidence.get("sample_values")
    if not isinstance(values, list):
        return []
    return [str(item) for item in values if item is not None][:5]


def adjudicate_column_type(
    *,
    declared_type: Any = "",
    physical_type: Any = "",
    evidence: Mapping[str, Any] | None = None,
    semantics: Mapping[str, Any] | None = None,
    declared_is_authoritative: bool = False,
) -> dict[str, Any]:
    """裁决一列的最终类型。返回：

    `{final_type, decision_source, confidence, needs_ai, issues[], declared_type,
      physical_type, recommended_type, family, evidence_status}`

    `declared_is_authoritative=True` 用于**关系型/在线数据源**：它们的列类型来自来源 DDL（权威声明），
    平台只做受控采样、没有本地落库行，所以"没有值域依据"不等于"类型不确定"——
    此时直接按声明定稿（confidence=high、needs_ai=False），只留一条 info 说明
    （2026-10-11：此前 8070 列全被标成"依据不足 + 需 AI"，把权威事实说成了不确定）。
    """

    from services.field_type_contract import canonical_governance_type

    evidence_map = evidence if isinstance(evidence, Mapping) else {}
    semantics_map = semantics if isinstance(semantics, Mapping) else {}
    declared = canonical_governance_type(declared_type)
    physical = canonical_governance_type(physical_type)
    recommended = canonical_governance_type(evidence_map.get("recommended_type"))
    evidence_status = _text(evidence_map.get("status")).lower()
    non_null = int(evidence_map.get("non_null_count") or 0)
    issues: list[dict[str, Any]] = []

    if declared_is_authoritative and declared:
        issues.append({
            "code": "declared_by_source_authoritative",
            "severity": "info",
            "message": "类型来自来源 DDL（权威声明），不需要值域画像确认。",
        })
        return {
            "final_type": declared,
            "family": semantic_family(declared) or _text(semantics_map.get("family")),
            "decision_source": "declared",
            "confidence": "high",
            "needs_ai": False,
            "issues": issues,
            "declared_type": declared,
            "physical_type": physical,
            "recommended_type": declared,
            "evidence_status": evidence_status,
        }

    def result(final: str, source: str, confidence: str, *, needs_ai: bool = False) -> dict[str, Any]:
        return {
            "final_type": final,
            "family": semantic_family(final) or _text(semantics_map.get("family")),
            "decision_source": source,
            "confidence": confidence,
            "needs_ai": needs_ai,
            "issues": list(issues),
            "declared_type": declared,
            "physical_type": physical,
            "recommended_type": recommended,
            "evidence_status": evidence_status,
        }

    def _no_profile_basis() -> dict[str, Any]:
        """没有任何值域依据（没数据 / 画像没给推荐类型）。"""

        if declared:
            issues.append({
                "code": "type_evidence_insufficient",
                "severity": "info",
                "message": f"暂按声明类型 {declared} 定稿：该列还没有可用的值域依据（样本非空 {non_null} 行）。",
            })
            return result(declared, "declared", "medium", needs_ai=True)
        if physical:
            issues.append({
                "code": "type_evidence_insufficient",
                "severity": "info",
                "message": f"暂按物理类型 {physical} 定稿：该列还没有可用的值域依据（样本非空 {non_null} 行）。",
            })
            return result(physical, "physical", "medium", needs_ai=True)
        issues.append({
            "code": "type_evidence_missing",
            "severity": "warning",
            "message": "该列既没有声明/物理类型，也没有值域依据，已按 varchar 兜底，建议补样本或让 AI 复核。",
        })
        return result("varchar", "fallback", "low", needs_ai=True)

    empty_reason = empty_domain_reason(evidence_map)
    if empty_reason:
        # 空值域的 recommended_type 只是画像兜底，不是观测到的类型。
        recommended = ""
        issues.append({
            "code": empty_reason,
            "severity": "info",
            "message": "该列没有非空业务值，暂未验证类型。" if empty_reason == "no_non_null_values"
                       else "该表没有活动数据行，暂未验证类型。",
        })
        user_declared = declared and (
            evidence_map.get("decision_source") == USER_TYPE_DECLARATION
            or semantics_map.get("decision_source") == USER_TYPE_DECLARATION
        )
        return result(declared or physical or "varchar",
                      "user_declaration" if user_declared else "declared" if declared else "physical" if physical else "fallback",
                      "low")

    # 声明优先（模板/AI 归一化声明）：只在"确实没有画像依据"时才无条件采用
    if declared:
        if not recommended:
            return _no_profile_basis()
        if types_are_compatible(declared, recommended):
            return result(declared, "declared", "high")
        issues.append({
            "code": "declared_type_conflicts_with_values",
            "severity": "warning",
            "message": (
                f"模板/声明指定为 {declared}，但该列的真实值域画像判定为 {recommended}"
                f"（已观察值：{'、'.join(_samples(evidence_map)) or '—'}）。"
                "按声明落库会在写入时失败，因此以数据为准定稿，请核对并修正模板声明。"
            ),
        })
        return result(recommended, "profile_over_declared", "high")

    # 物理类型（Parquet/JSON/DDL 等）：与声明同口径
    if physical:
        if not recommended:
            return _no_profile_basis()
        if types_are_compatible(physical, recommended):
            return result(physical, "physical", "high")
        issues.append({
            "code": "physical_type_conflicts_with_values",
            "severity": "warning",
            "message": (
                f"物理类型为 {physical}，但值域画像判定为 {recommended}"
                f"（已观察值：{'、'.join(_samples(evidence_map)) or '—'}）。以数据为准定稿。"
            ),
        })
        return result(recommended, "profile_over_physical", "high")

    # 只有值域画像
    if recommended:
        if evidence_status == "confirmed":
            return result(recommended, "profile", "high")
        issues.append({
            "code": "type_evidence_insufficient" if evidence_status else "type_evidence_missing",
            "severity": "info",
            "message": (
                f"按值域画像推荐 {recommended} 定稿（依据状态：{evidence_status or '未标注'}，"
                f"样本非空 {non_null} 行），证据不足时建议让 AI 复核。"
            ),
        })
        return result(recommended, "profile", "medium", needs_ai=True)

    return _no_profile_basis()


def summarize_decisions(decisions: Any) -> dict[str, Any]:
    """给导入收尾用的汇总（落库/展示/日志都用这一份）。"""

    rows = [item for item in (decisions or []) if isinstance(item, Mapping)]
    by_source: dict[str, int] = {}
    for row in rows:
        key = _text(row.get("decision_source")) or "unknown"
        by_source[key] = by_source.get(key, 0) + 1
    return {
        "column_count": len(rows),
        "by_decision_source": by_source,
        "needs_ai_count": len([row for row in rows if row.get("needs_ai")]),
        "issue_count": sum(len(row.get("issues") or []) for row in rows),
    }


# 类型契约族的"历史改动"动作码：类型就绪摘要据此标"系统自动对齐过"，回滚也据此取原值。
TYPE_CHANGE_AUDIT_ACTIONS = (
    "type_adjudication",
    "type_contract_self_heal",
    "type_adjudication_cascade",
)


# 属性可选的治理类型（属性弹框「数据类型」下拉的候选；顺序=界面显示顺序）
ATTRIBUTE_TYPE_CANDIDATES: tuple[str, ...] = (
    "varchar",
    "text",
    "int",
    "bigint",
    "double",
    "decimal",
    "date",
    "timestamp",
    "boolean",
)


async def build_attribute_type_options(
    db: Any,
    *,
    project_id: int,
    ontology_id: int,
    attribute_id: int,
) -> dict[str, Any]:
    """**属性数据类型的三态选项**（2026-10-11 用户现场："选类型时看不到后果，怎么映射？"）。

    判据**只走既有唯一口径**：`validate_mapping_type_contract`（能不能直接映射）+
    `infer_explicit_transform`（不能直连时能不能给出经过样本验证的显式转换）。
    返回每个候选类型的状态：
    - `direct`：所有来源列都能直接映射（同族）；
    - `needs_transform`：需要显式转换，且能给出**覆盖全部样本**的转换建议（附 `transform_advice`）；
    - `blocked`：既不直连也推不出转换（附契约错误码与说明）；
    另外给出 `default_type`（= 来源列的裁决类型；用户不动就不会错）与 `source_summary`。
    """

    from sqlalchemy import select

    from app.models import OntologyAttribute, OntologyFieldMapping

    attribute = await db.get(OntologyAttribute, int(attribute_id))
    if attribute is None or int(getattr(attribute, "ontology_id", 0) or 0) != int(ontology_id):
        return {"status": "not_found", "attribute_id": int(attribute_id)}

    mappings = (
        await db.execute(
            select(OntologyFieldMapping).where(
                OntologyFieldMapping.project_id == int(project_id),
                OntologyFieldMapping.attribute_id == int(attribute_id),
            )
        )
    ).scalars().all()

    from services.type_contract_self_heal import _find_column, _mapping_source_refs, load_schema_alias_index
    from services.mapping_transform_advisor import infer_explicit_transform, _load_column_samples

    mapping_datasource_ids = {
        int(getattr(row, "datasource_id", 0) or 0) for row in mappings if getattr(row, "datasource_id", None)
    }
    schema_index = await load_schema_alias_index(
        db,
        datasource_ids=mapping_datasource_ids,
    )
    # 在线关系型/API 源：列类型来自来源 DDL（权威声明），按设计**不产出** `type_evidence`
    # （见 app/api/data_access/schema.py 的刷新口径：只写 `columns[].value_profile`）。
    # 因此这里必须按"声明类型权威"判断，不能把"没有值域证据"当成"无法映射"——
    # 否则 MySQL 属性弹框会整片报"类型对不上/缺少类型依据"（2026-10-19 真机）。
    from services.datasource_types import ONLINE_STRUCTURED_SOURCE_TYPES

    datasource_types: dict[int, str] = {}
    if mapping_datasource_ids:
        from app.models import DataSource

        rows = (
            await db.execute(
                select(DataSource.id, DataSource.type).where(DataSource.id.in_(mapping_datasource_ids))
            )
        ).all()
        datasource_types = {
            int(ds_id): str(ds_type or "").strip().lower() for ds_id, ds_type in rows
        }

    def _is_online_structured_datasource(ds_id: int) -> bool:
        return datasource_types.get(int(ds_id or 0), "") in ONLINE_STRUCTURED_SOURCE_TYPES

    def _raw_value_kind_of(governance_type: str) -> str:
        """声明类型 → `raw_value_types` 的取值种类（与值域画像同一套词）。"""
        return {
            "int": "integer",
            "bigint": "integer",
            "double": "decimal",
            "decimal": "decimal",
            "boolean": "boolean",
            "date": "date",
            "timestamp": "timestamp",
        }.get(governance_type, "text")

    sources: list[dict[str, Any]] = []
    for mapping in mappings:
        for ref in _mapping_source_refs(mapping):
            found = _find_column(
                schemas_by_alias=schema_index,
                datasource_id=int(ref["datasource_id"]),
                table_name=str(ref["table_name"]),
                field_name=str(ref["field_name"]),
            )
            ref_datasource_id = int(ref["datasource_id"])
            online_source = _is_online_structured_datasource(ref_datasource_id)
            if found is None:
                sources.append({
                    "datasource_id": ref_datasource_id,
                    "table_name": str(ref["table_name"]),
                    "field_name": str(ref["field_name"]),
                    "declared_type": "",
                    "evidence_type": "",
                    "evidence_status": "missing",
                    "mapping_type": str(getattr(mapping, "mapping_type", "") or ""),
                    "missing_column": True,
                })
                continue
            _schema, _index, column = found
            evidence = column.get("type_evidence")
            evidence = evidence if isinstance(evidence, Mapping) else {}
            declared_type = _text(column.get("type") or column.get("data_type"))
            authoritative = False
            unmappable_declared = False
            if not evidence and online_source and declared_type:
                # 关系型/在线源的列类型就是来源 DDL 声明（权威事实）：与自动映射/编译共用
                # `declared_source_type_evidence` 合成同一份证据（DDL + 受控样本画像），
                # 避免「自动映射说 int、属性弹框说缺依据」的两套口径。
                from services.declared_source_type_evidence import (
                    build_declared_source_evidence,
                )

                declared_evidence = build_declared_source_evidence(
                    column,
                    datasource_type=datasource_types.get(ref_datasource_id, ""),
                )
                if declared_evidence:
                    evidence = declared_evidence
                    authoritative = True
                else:
                    # 声明类型是平台还没登记的形态（如 PostgreSQL USER-DEFINED / Oracle XMLTYPE /
                    # SQL Server hierarchyid / MySQL point）：不能猜成某个治理类型，但也不能说
                    # "缺少类型依据"（依据就是来源 DDL，只是平台不支持这种类型）。
                    unmappable_declared = True
            samples = [] if online_source else await _load_column_samples(
                db,
                datasource_id=ref_datasource_id,
                table_name=str(ref["table_name"]),
                field_name=str(ref["field_name"]),
            )
            sources.append({
                "datasource_id": ref_datasource_id,
                "table_name": str(ref["table_name"]),
                "field_name": str(ref["field_name"]),
                "declared_type": declared_type,
                "evidence_type": _text(evidence.get("recommended_type")),
                "evidence_status": _text(evidence.get("status")),
                "mapping_type": _text(getattr(mapping, "mapping_type", "") or ""),
                "samples": samples[:8],
                "_evidence": evidence,
                "_samples": samples,
                "_authoritative": authoritative,
                "_unmappable_declared": unmappable_declared,
                "_datasource_type": datasource_types.get(ref_datasource_id, ""),
                "_source_kind": _text(
                    (column.get("source_ref") or {}).get("source_kind")
                    if isinstance(column.get("source_ref"), Mapping)
                    else ""
                ),
            })

    from services.field_type_contract import validate_mapping_type_contract

    if not sources:
        # **没有来源字段时不能假装"可直接映射"**（2026-10-11 自查发现）：属性还没映射任何来源，
        # 就没有任何依据能保证写入可用，全部候选如实标成"缺来源依据"。
        return {
            "status": "ok",
            "attribute_id": int(attribute_id),
            "current_type": _text(getattr(attribute, "data_type", "")),
            "default_type": _text(getattr(attribute, "data_type", "")) or "varchar",
            "source_summary": [],
            "source_count": 0,
            "options": [
                {
                    "value": candidate,
                    "label": candidate,
                    "state": "blocked",
                    "note": "该属性还没有映射来源字段：先建立字段映射，才能判断能否直连。",
                    "transform_advice": None,
                }
                for candidate in ATTRIBUTE_TYPE_CANDIDATES
            ],
        }

    default_type = _text(getattr(attribute, "data_type", "")) or "varchar"
    if len(sources) == 1:
        single = sources[0]
        decision = adjudicate_column_type(
            declared_type=single.get("declared_type") or "",
            evidence=single.get("_evidence") or {},
            declared_is_authoritative=bool(single.get("_authoritative")),
        )
        default_type = _text(decision.get("final_type")) or single.get("evidence_type") or default_type

    options: list[dict[str, Any]] = []
    for candidate in ATTRIBUTE_TYPE_CANDIDATES:
        state = "direct"
        note = ""
        advice: dict[str, Any] | None = None
        for source in sources:
            evidence = source.get("_evidence") or {}
            if source.get("_unmappable_declared"):
                state = "blocked"
                note = note or (
                    f"来源字段类型「{source['declared_type']}」暂不在平台可映射的治理类型内："
                    "请先在数据源侧改成受支持的类型，或该字段不要作为映射来源"
                )
                advice = None
                break
            if source.get("missing_column"):
                state = "blocked"
                note = note or (
                    f"映射里的来源字段「{source['table_name']}.{source['field_name']}」在数据源里找不到，"
                    "请先修正这条映射（表/字段名），或重新执行一次数据源结构识别"
                )
                advice = None
                break
            if not evidence:
                state = "blocked" if state == "direct" else state
                note = note or f"来源列 {source['field_name']} 缺少类型依据，无法判断能否映射"
                continue
            issue = validate_mapping_type_contract(
                source_evidence=evidence,
                source_kind=source.get("_source_kind") or "",
                target_type=candidate,
                mapping_type="direct",
            )
            if issue is None:
                continue
            code = _text(issue.get("code"))
            candidate_advice = infer_explicit_transform(
                target_type=candidate,
                samples=source.get("_samples") or [],
                source_kind=source.get("_source_kind") or "",
            )
            if code == "source_representation_requires_transform" and candidate_advice.get("transform"):
                if state == "direct":
                    state = "needs_transform"
                advice = advice or candidate_advice
                note = note or str(candidate_advice.get("message") or "")
            else:
                # 同族不相容但有确定性转换（典型：MySQL tinyint(1) 的 0/1 → boolean
                # 的 type_cast；自动映射会生成该转换）——不能报"类型对不上"。
                from services.field_type_contract import (
                    deterministic_transform_for_target,
                )

                source_kind = (
                    source.get("_datasource_type")
                    or source.get("_source_kind")
                    or ""
                )
                deterministic_transform = deterministic_transform_for_target(
                    source_evidence=evidence,
                    source_kind=source_kind,
                    target_type=candidate,
                )
                transform_issue = None
                if deterministic_transform:
                    transform_issue = validate_mapping_type_contract(
                        source_evidence=evidence,
                        source_kind=source_kind,
                        target_type=candidate,
                        mapping_type=deterministic_transform,
                    )
                if deterministic_transform and transform_issue is None:
                    if state == "direct":
                        state = "needs_transform"
                    mapped_type = _text(source.get("mapping_type")).lower()
                    declared_label = source.get("declared_type") or "未知"
                    if candidate == "boolean":
                        if evidence.get("boolean_like") is True:
                            detail = "0/1 → 是/否（布尔）"
                        elif evidence.get("boolean_text_like") is True:
                            detail = "是/否 → true/false（布尔）"
                        else:
                            detail = "转换为布尔值"
                    else:
                        detail = f"转换为 {candidate}"
                    if mapped_type == deterministic_transform:
                        note = note or (
                            f"来源字段声明类型为 {declared_label}，"
                            f"当前映射已使用 {deterministic_transform}（{detail}）"
                        )
                    else:
                        note = note or (
                            f"来源字段声明类型为 {declared_label}，"
                            f"保存后系统会自动生成 {deterministic_transform} 转换（{detail}）"
                        )
                    advice = None
                    continue
                state = "blocked"
                note = f"{_text(issue.get('message')) or code}"
                advice = None
                break
        options.append({
            "value": candidate,
            "label": candidate,
            "state": state,
            "note": note,
            "transform_advice": advice,
        })

    return {
        "status": "ok",
        "attribute_id": int(attribute_id),
        "current_type": _text(getattr(attribute, "data_type", "")),
        "default_type": default_type,
        "source_summary": [{k: v for k, v in source.items() if not k.startswith("_")} for source in sources],
        "source_count": len(sources),
        "options": options,
    }


def _compact_value_profile(raw: Any) -> dict[str, Any]:
    """精简值域画像（`value_profile` / `type_evidence.value_tags`）供界面与 AI 读。

    口径：**如实标注依据**（`basis=controlled_sample` + `sampled_rows`），
    关系型/在线源的采样画像**只是参考**，不参与类型契约判定（类型仍以来源 DDL 为权威）。
    """

    profile = raw if isinstance(raw, Mapping) else {}
    if not profile:
        return {}
    compact: dict[str, Any] = {
        "basis": _text(profile.get("basis")),
        "sampled_rows": int(profile.get("sampled_rows") or 0),
        "null_rate": profile.get("null_rate"),
        "distinct_ratio": profile.get("distinct_ratio"),
        "distinct_count": profile.get("distinct_count"),
    }
    enum = profile.get("enum") if isinstance(profile.get("enum"), Mapping) else {}
    if enum.get("suspected"):
        values = enum.get("values")
        compact["enum_suspected"] = True
        compact["enum_values"] = list(values)[:12] if isinstance(values, (list, tuple)) else []
    top_values = profile.get("top_values")
    if isinstance(top_values, list) and top_values:
        compact["top_values"] = [
            {"value": item.get("value"), "share": item.get("share")}
            for item in top_values[:3]
            if isinstance(item, Mapping)
        ]
    value_range = profile.get("range")
    if isinstance(value_range, Mapping) and (value_range.get("min") is not None or value_range.get("max") is not None):
        compact["range"] = {"min": value_range.get("min"), "max": value_range.get("max")}
    return {key: value for key, value in compact.items() if value not in (None, "", 0) or key == "sampled_rows"}


# 公开别名：其他模块（AI 读侧信号、质量/语义装配）应通过这个名字取精简画像。
compact_value_profile = _compact_value_profile


async def build_type_readiness(db: Any, *, project_id: int, datasource_id: int) -> dict[str, Any]:
    """**类型就绪摘要**（唯一口径）：编辑表信息弹框与数据源树徽标都读这一份。

    逐列给出：当前类型 / 裁决类型 / 定稿来源 / 依据状态 / 是否需 AI / 是否被系统自动对齐过 / 遗留问题；
    并汇总"待复核"（依据不足、声明与数据冲突、裁决认为该改但还没改）与"已自动对齐"。
    """

    from sqlalchemy import select

    from app.models import AuditLog, DataSource, TableSchema
    from services.datasource_types import LOCAL_STRUCTURED_SOURCE_TYPES

    datasource = await db.get(DataSource, int(datasource_id))
    datasource_type = _text(getattr(datasource, "type", "")).lower()
    # **关系型/在线数据源没有本地落库的行**（平台只做受控采样）⇒ 字段"依据缺失"不是 AI 能补的事，
    # 而是"该数据源还没生成字段依据"这一类来源级事实。此前会把 8070 列全算成"待 AI 判"
    # （2026-10-11 真机：MySQL 数据源 pending_ai_count = 全部列），属于口径噪声。
    evidence_expectation = "local_rows" if datasource_type in LOCAL_STRUCTURED_SOURCE_TYPES else "sampled_source"

    schemas = (
        await db.execute(
            select(TableSchema)
            .where(TableSchema.data_source_id == int(datasource_id))
            .order_by(TableSchema.table_name.asc())
        )
    ).scalars().all()

    audit_rows = (
        await db.execute(
            select(AuditLog)
            .where(
                AuditLog.action.in_(TYPE_CHANGE_AUDIT_ACTIONS),
                AuditLog.module.in_(("data_access", "ontology")),
            )
            .order_by(AuditLog.id.desc())
            .limit(500)
        )
    ).scalars().all()
    changes: dict[tuple[int, str, str], dict[str, Any]] = {}
    for row in audit_rows:
        new_value = row.new_value if isinstance(row.new_value, Mapping) else {}
        old_value = row.old_value if isinstance(row.old_value, Mapping) else {}
        row_datasource_id = int(new_value.get("datasource_id") or getattr(row, "resource_id", 0) or 0)
        table_name = _text(new_value.get("table_name"))
        field_name = _text(new_value.get("field_name"))
        if not (row_datasource_id and table_name and field_name):
            continue
        key = (row_datasource_id, table_name.casefold(), field_name.casefold())
        changes.setdefault(key, {
            "action": _text(row.action),
            "from": _text(old_value.get("data_type")),
            "to": _text(new_value.get("data_type")),
            "reason": _text(new_value.get("reason")),
            "at": row.created_at.isoformat() if getattr(row, "created_at", None) else "",
        })

    def _text_type(column: Mapping[str, Any]) -> str:
        from services.field_type_contract import canonical_governance_type

        return canonical_governance_type(column.get("data_type") or column.get("type"))

    from services.field_type_contract import type_disposition

    tables: list[dict[str, Any]] = []
    pending_review: list[dict[str, Any]] = []
    pending_ai: list[dict[str, Any]] = []
    total_columns = 0
    needs_ai_count = 0
    mentions_ai_count = 0
    auto_aligned_count = 0
    missing_evidence_count = 0
    value_profile_count = 0
    from services.source_type_profile_refresh import TYPE_PROFILE_STALE_KEY

    for schema in schemas:
        table_name = _text(getattr(schema, "table_name", ""))
        profile_stale = (getattr(schema, 'semantic_metadata', None) or {}).get(TYPE_PROFILE_STALE_KEY) is True
        columns_payload: list[dict[str, Any]] = []
        table_pending = 0
        for column in [item for item in (schema.columns or []) if isinstance(item, Mapping)]:
            name = _text(column.get("name") or column.get("field_name") or column.get("column_name"))
            if not name:
                continue
            total_columns += 1
            evidence = column.get("type_evidence")
            evidence = evidence if isinstance(evidence, Mapping) and not profile_stale else {}
            current = column.get("type") or column.get("data_type") or ""
            # 准备后文件的列类型是原始承载，不是模板声明；仅显式声明覆盖这一口径。
            prepared = isinstance((getattr(datasource, "config", None) or {}).get("prepared_table_import"), Mapping)
            declared = column.get("declared_type") or (current if not prepared or empty_domain_reason(evidence) else "")
            decision = adjudicate_column_type(
                declared_type=declared,
                physical_type=column.get("physical_type") or "",
                evidence=evidence,
                semantics=column.get("type_semantics"),
                # 采样型来源（关系型/在线）：列类型来自来源 DDL，是**权威声明**；
                # "没有值域依据"不是不确定，而是平台本来就不落这些行。
                declared_is_authoritative=(evidence_expectation == "sampled_source"),
            )
            current_type = _text_type(column)
            adjudicated = _text(decision.get("final_type"))
            change = changes.get((int(datasource_id), table_name.casefold(), name.casefold()))
            evidence_status = _text(evidence.get("status"))
            recommended_type = _text(decision.get("recommended_type"))
            empty_reason = empty_domain_reason(evidence) if evidence_expectation == "local_rows" else ""
            # **类型处置**（2026-10-11 P0）：带出"这个来源类型平台怎么处置、会不会有损"，
            # 供字段行展示（关系型源的 `column.type` 保留原始 DDL 类型，如 `jsonb`/`timestamptz`）。
            disposition = type_disposition(
                column.get("type") or column.get("physical_type") or column.get("data_type")
            )
            # **值域画像**（2026-10-11）：关系型/在线源平台只做受控采样，但**采样画像本来就有**
            # （`columns[].value_profile`，basis=controlled_sample）；文件源则并入
            # `type_evidence.value_tags`（basis=full_scan）。此前 `type-readiness` 不读它，
            # 界面上就只能显示"无依据"——现在如实端出来，并标明样本规模。
            value_profile = column.get("value_profile")
            if evidence.get('observation_only_refresh') or not isinstance(value_profile, Mapping) or not value_profile:
                value_profile = evidence.get("value_tags")
            compact_profile = {} if profile_stale else _compact_value_profile(value_profile)
            if compact_profile:
                value_profile_count += 1
            issues = list(decision.get("issues") or [])
            issue_codes = {_text(issue.get("code")) for issue in issues if isinstance(issue, Mapping)}
            # 口径（2026-10-11）：**不要让用户裁决**。
            # - 需要**人看**的只有"真冲突"：依据冲突、声明/物理类型与数据冲突、裁决认为该改但还没改；
            # - "依据不足/无依据/需 AI"属**AI 补判**场景，单独计数，不去打扰用户。
            reasons: list[str] = []
            ai_reasons: list[str] = []
            # **"当前类型已经和实际数据一致"就不再算待复核**（2026-10-11 用户现场反问：
            # "数据类型已经是文本了，这不是相符的吗？"——用户是对的）。证据状态可能是历史 conflict，
            # 但既然推荐类型与当前类型完全一致，用户没有任何可处理的事（直连映射也是通的），
            # 因此只留一条 info 说明，不进待复核/待 AI 计数。
            type_matches_values = bool(
                recommended_type and current_type
                and recommended_type.casefold() == current_type.casefold()
            )
            if evidence_status == "conflict" and not type_matches_values:
                reasons.append("evidence_conflict")
            if issue_codes & {"declared_type_conflicts_with_values", "physical_type_conflicts_with_values"}:
                reasons.append("declared_conflicts_with_values")
            if adjudicated and current_type and adjudicated.lower() != current_type.lower():
                reasons.append("adjudication_differs")
            if type_matches_values and evidence_status == "conflict":
                issues = [*issues, {
                    "code": "type_matches_values",
                    "severity": "info",
                    "message": "当前类型与实际数据一致，无需处理（依据状态为历史未确认）。",
                }]
            if not evidence:
                # 只有"本地有行"的文件型源才把依据缺失算 AI 待判；采样型来源单独汇总成来源级说明。
                if evidence_expectation == "local_rows":
                    ai_reasons.append("evidence_missing")
                else:
                    missing_evidence_count += 1
            elif evidence_status == "insufficient" and not empty_reason:
                ai_reasons.append("evidence_insufficient")
            # 裁决器的 needs_ai 也要按同一口径收口：采样源"完全没有依据"时不进 AI 待办
            # （否则 8070 列全变"待 AI"，这个数字就没有意义了）。
            if decision.get("needs_ai") and (evidence or evidence_expectation == "local_rows"):
                ai_reasons.append("needs_ai")
            if profile_stale:
                reasons = []
                ai_reasons = []
                issues = [{"code": "type_profile_stale", "severity": "info", "message": "数据已改变，值域画像待更新。"}]
                evidence_status = 'stale'
                adjudicated = current_type
            if change:
                auto_aligned_count += 1
            if ai_reasons:
                mentions_ai_count += 1
            if not profile_stale and decision.get("needs_ai"):
                needs_ai_count += 1
            if reasons or ai_reasons:
                entry = {
                    "table_name": table_name,
                    "table_ref": _text(getattr(schema, "table_ref", "")),
                    "field_name": name,
                    "display_name": _text(column.get("display_name") or column.get("description")),
                    "current_type": current_type,
                    "adjudicated_type": adjudicated,
                    "decision_source": _text(decision.get("decision_source")),
                    "evidence_status": evidence_status,
                    "reasons": reasons,
                    "ai_reasons": ai_reasons,
                    "issues": issues,
                }
                if reasons:
                    table_pending += 1
                    pending_review.append(entry)
                if ai_reasons:
                    pending_ai.append(entry)
            columns_payload.append({
                "name": name,
                "display_name": _text(column.get("display_name") or column.get("description")),
                "current_type": current_type,
                "adjudicated_type": adjudicated,
                "recommended_type": recommended_type,
                "decision_source": _text(decision.get("decision_source")),
                "confidence": _text(decision.get("confidence")),
                "evidence_status": evidence_status,
                "empty_domain_reason": empty_reason or None,
                "needs_ai": not profile_stale and bool(decision.get("needs_ai")),
                "issues": issues,
                "review_reasons": reasons,
                "ai_reasons": ai_reasons,
                "auto_aligned": change or None,
                # P0：来源类型的处置结论（direct/text_ok/lossy/excluded/unknown）+ 说明，
                # 界面据此在字段行标注「半结构化」「不参与同步」「精度可能降低」等。
                "source_disposition": disposition,
                # 值域画像（采样/全量，如实标注 basis 与样本规模）；**不参与类型契约判定**
                "value_profile": compact_profile,
            })
        tables.append({
            "table_name": table_name,
            "table_ref": _text(getattr(schema, "table_ref", "")),
            "row_count": int(getattr(schema, "row_count", 0) or 0),
            "column_count": len(columns_payload),
            "pending_review_count": table_pending,
            "pending_ai_count": sum(
                1 for column in columns_payload if column.get("ai_reasons")
            ),
            "columns": columns_payload,
        })

    return {
        "datasource_id": int(datasource_id),
        "tables": tables,
        "pending_review": pending_review,
        "pending_ai": pending_ai[:200],
        "summary": {
            "table_count": len(tables),
            "column_count": total_columns,
            "pending_review_count": len(pending_review),
            "pending_ai_count": len(pending_ai),
            "needs_ai_count": needs_ai_count,
            "auto_aligned_count": auto_aligned_count,
            "tables_with_pending_review": len({item["table_name"] for item in pending_review}),
            # 采样型来源（关系型/在线）里"没有字段依据"的列数：这是**来源级**事实
            # （该数据源还没生成字段依据），不是"待 AI 判"，所以单独计数、不混进 pending_ai。
            "missing_evidence_count": missing_evidence_count,
            "evidence_expectation": evidence_expectation,
            # 有值域画像的列数（关系型源=受控采样画像，文件源=全量标签）：
            # 用来区分"什么都没画像"与"有采样画像、但类型依据按 DDL 权威"。
            "columns_with_value_profile": value_profile_count,
        },
    }
