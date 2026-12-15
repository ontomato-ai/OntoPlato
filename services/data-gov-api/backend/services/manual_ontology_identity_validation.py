"""Deterministic source checks for manually configured ontology identities."""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
from typing import Any, Mapping

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import DataSource, TableSchema
from app.services.ontology_mapping.identity_contract import identity_rule_schema_issues
from services.source_data_reader import SourceDataReader
from services.source_schema_contract import (
    canonical_schema_document,
    canonical_schema_fingerprint,
)


def _text(value: Any) -> str:
    return str(value or "").strip()


def _key_fields(identity_rule: Mapping[str, Any]) -> list[str]:
    return [
        _text(field)
        for field in identity_rule.get("source_key_fields") or []
        if _text(field)
    ]


# ── 身份值/身份类型的"技术安全"判据（2026-10-10 用户口径）───────────────────────
#
# 生产现场（项目 12 / 同步记录 #50）：对象 RID 是
# `gc_energy2_weather_observation:2025-08-19 06:00` —— **拿日期时间当身份**，
# 值里还带空格。写入一路通过、真落进了 M3，最后在回读校验那一步报"节点 ID 无效"，
# 用户看到的是"跑到 100% 却失败"。
#
# 用户判断（本文件据此落地）：根因不是那条正则，而是**身份本身选错了**：
#   ① 时间戳是"事实"，不是"业务身份"——同一实体的更新会变成一个新对象，
#      而源侧格式/时区/补零一漂移，同一个实体就会被静默拆成两个 ID；
#   ② 身份值会原样进 RID，因此必须是可安全回查的 token（引号/反斜杠/星号/控制字符不行）。
# 判据分两档（都不影响保存，样本校验本来就不是保存门禁）：
#   · **blocking**：值含 M3 无法精确回查的字符 ⇒ 这条身份在目标端一定失败，必须改；
#   · **info**：含空格、或身份字段全部是日期时间型 ⇒ 能跑但要人拍板（给出两条出路）。
#
# ⚠️ 跨服务**镜像**（不能 import）：字符集必须与 data-sync 的
# `app/targets/m3/schema.py::M3_RID_SEGMENT_CLASS` / `m3_rid_token_issue()` 逐字同口径，
# 否则又会出现"平台放行、同步期才失败"。改一处必须改另一处（见 linked-changes.md）。
#
# 2026-10-19 放宽（真机实测，证据见 `docs/integration/m3-relation-mql-verification.md`）：
# 对象 id 在 MQL 里是**引号内的字面量**，只有真正会破坏字面量的字符才不可回查。
# `/`、`;`、`'`、全角标点等都能 write / `where id=` 精确查询 / 建关系 / 删除，不再阻断。
_M3_RID_FORBIDDEN_CHARS: tuple[tuple[str, str], ...] = (
    ('"', "双引号"),
    ("\\", "反斜杠"),
    ("*", "通配星号"),
)
_TEMPORAL_TYPE_TOKENS = ("timestamp", "datetime", "date", "time")


def _column_type_index(schema: Any) -> dict[str, str]:
    """从已缓存 Schema 里取"字段名 → 声明类型"（与平台其它取类型处同口径）。"""

    index: dict[str, str] = {}
    columns = getattr(schema, "columns", None) or []
    if isinstance(columns, dict):
        columns = columns.get("columns") or columns.get("fields") or []
    for column in columns if isinstance(columns, list) else []:
        if not isinstance(column, Mapping):
            continue
        name = _text(
            column.get("name")
            or column.get("field_name")
            or column.get("column_name")
            or column.get("field")
        )
        if not name:
            continue
        type_evidence = column.get("type_evidence")
        type_evidence = type_evidence if isinstance(type_evidence, Mapping) else {}
        declared = _text(
            type_evidence.get("recommended_type")
            or column.get("data_type")
            or column.get("type")
        ).lower()
        index[name.casefold()] = declared
    return index


def _unqueryable_identity_reason(value: str) -> str:
    """值里的哪个字符会让 M3 关系回查无法精确匹配（空串 = 可安全回查）。

    整体镜像 data-sync 的 `m3_rid_token_issue()`：控制字符 → 破坏字面量的字符 → 空片段。
    **黑名单**是权威判据（双引号 / 反斜杠 / 通配星号）：其余字符都只是 MQL 引号内的
    普通字面量，`/`、`;`、`'`、全角标点、空格都能安全回查（2026-10-19 真机实测）。
    新增禁用字符要两边一起加。
    """

    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        return "控制字符（换行/制表等）"
    for char, label in _M3_RID_FORBIDDEN_CHARS:
        if char in value:
            return label
    if value.startswith(":") or value.endswith(":") or "::" in value:
        return "连续的冒号（会产生空的身份片段）"
    return ""


def _identity_value_token_issues(
    rows: list[dict[str, Any]],
    fields: list[str],
    *,
    table_name: str,
) -> list[dict[str, Any]]:
    """用**真实样本值**检查身份值是不是可安全回查的 token。"""

    unqueryable: list[dict[str, str]] = []
    spaced: list[dict[str, str]] = []
    unqueryable_count = 0
    spaced_count = 0
    for row in rows:
        for field in fields:
            value = _text(row.get(field))
            if not value:
                continue
            reason = _unqueryable_identity_reason(value)
            if reason:
                unqueryable_count += 1
                if len(unqueryable) < 3:
                    unqueryable.append({"field": field, "value": value[:60], "reason": reason})
                continue
            if value != value.strip() or " " in value:
                spaced_count += 1
                if len(spaced) < 3:
                    spaced.append({"field": field, "value": value[:60]})
    issues: list[dict[str, Any]] = []
    if unqueryable_count:
        example = unqueryable[0]
        issues.append({
            "code": "identity_value_not_queryable_for_m3",
            # 2026-10-11 用户拍板的分级口径：写入对象**不阻断**（存量现场优先，M3 只把 RID 当字符串），
            # 但删除对象与关系端点/回读都是"按 RID 精确查询"⇒ 那些动作一定会失败。文案必须与
            # 数据面的真实行为一致（此前写的是"写入也会被拒"，分级后不再成立）。
            "message": (
                f"样本中有 {unqueryable_count} 个身份值含目标端无法精确回查的字符"
                f"（如字段 {example['field']} 的值「{example['value']}」含{example['reason']}）。"
                "这类值原样进对象 ID：**对象数据仍能写入**（目标端只把它当字符串存），"
                "但一旦该对象参与关系（关系回读要按 ID 精确匹配）或按 ID 删除，就会失败。"
                f"请改用稳定业务键，或用 hash_v1({table_name}.{example['field']}) 规范化。"
            ),
            "details": {"examples": unqueryable, "affected_value_count": unqueryable_count},
        })
    if spaced_count:
        example = spaced[0]
        issues.append({
            "code": "identity_value_contains_space",
            # 用户 2026-10-10 口径："不能够有这种带空格之类的身份标识" ⇒ 结论里算问题（不是 info），
            # 但执行面不阻断（写入/回查已同语法，存量项目不会因为这条突然跑不了）。
            "message": (
                f"样本中有 {spaced_count} 个身份值含空格（如字段 {example['field']} 的值「{example['value']}」）："
                "能同步，但**不是可推荐的身份**——空格（以及日期时间的秒/时区/补零形态）一旦在源侧格式变化，"
                "同一个实体就会静默产生一个新的对象 ID，历史上已经有项目因此把回读校验卡在最后一步。"
                f"请改用稳定业务键，或用 hash_v1({table_name}.{example['field']}) 规范化。"
            ),
            "details": {"examples": spaced, "affected_value_count": spaced_count},
        })
    return issues


def _temporal_only_identity_issue(
    fields: list[str],
    column_types: Mapping[str, str],
) -> dict[str, Any] | None:
    """身份字段**全部是日期时间型**时给出一条 info（不阻断，但要人说清）。"""

    types = [str(column_types.get(field.casefold()) or "") for field in fields]
    if not types or not all(
        any(token in value for token in _TEMPORAL_TYPE_TOKENS) for value in types
    ):
        return None
    return {
        "code": "identity_keys_all_temporal",
        "severity": "info",
        "message": (
            f"身份字段 {'、'.join(fields)} 全是日期/时间型：时间戳是**事实**而不是业务身份——"
            "同一实体的更新会变成一个新对象（改一条观测记录 = 新增一个对象，而不是更新它），"
            "源侧格式/时区/补零一变还会把同一个实体静默拆成两个 ID。"
            "建议与业务键（如设备/站点编号）组合成复合键，"
            "或改用 hash_v1(表.时间字段, 表.业务键) 规范化。"
            "若业务上确认「一次观测就是一个对象」，可以保留本规则。"
        ),
        "details": {"fields": list(fields), "column_types": {field: column_types.get(field.casefold()) or "" for field in fields}},
    }


def _result(
    *,
    status: str,
    issues: list[dict[str, Any]],
    identity_rule: Mapping[str, Any],
    metrics: dict[str, int] | None = None,
    source_evidence: dict[str, Any] | None = None,
) -> dict[str, Any]:
    passed = status == "passed"
    can_submit = status in {"passed", "empty_table", "object_not_observed"}
    validation_performed = bool((metrics or {}).get("present_object_count", (metrics or {}).get("scanned_row_count")))
    scan_scope = str((source_evidence or {}).get("scan_scope") or "none")
    validation_claim = (
        "identity_contract_observed_on_full_source"
        if status == "passed" and scan_scope == "full"
        else "identity_contract_observed_in_sample"
        if status == "passed"
        else "identity_contract_not_established"
    )
    from services.sample_evidence import digest, observation
    evidence = source_evidence or {}
    validation = {
        "status": status,
        "scan_scope": scan_scope,
        "validation_claim": validation_claim,
        "not_proven": [
            "business_key_immutability",
            "future_source_stability",
            "actual_target_write",
            *( ["full_source_uniqueness"] if scan_scope != "full" else [] ),
        ],
        "validated_at": datetime.now(timezone.utc).isoformat(),
        "metrics": dict(metrics or {}),
        "source_evidence": dict(source_evidence or {}),
        "issues": list(issues),
        "blocking": not can_submit,
        "can_submit": can_submit,
        "validation_performed": validation_performed,
    }
    validation["sample_evidence"] = observation(
        kind="identity", origin="controlled_source", sources=[evidence["source_version"]] if evidence.get("source_version") else [],
        subject={"rule_hash": digest({k:v for k,v in identity_rule.items() if k != "sample_validation"})},
        strategy=(evidence.get("sampling") or {}).get("strategy"), sampled_rows=(metrics or {}).get("scanned_row_count"),
        source_rows=(metrics or {}).get("total_row_count"), observed_at=validation["validated_at"],
        outcome={"status": status, "metrics": metrics or {}}, claim=validation_claim, sample_hash=evidence.get("sample_hash"),
    )
    return {
        "passed": passed,
        "blocking": not can_submit,
        "can_submit": can_submit,
        "validation_performed": validation_performed,
        "status": status,
        "issues": list(issues),
        "metrics": dict(metrics or {}),
        "source_evidence": dict(source_evidence or {}),
        "sample_validation": validation,
        "identity_rule": {**dict(identity_rule), "sample_validation": validation},
    }


def _confirmed_empty_persisted_source(read_result: Any, source_evidence: Mapping[str, Any], schema: Any) -> bool:
    """Only a successful, complete zero-row read corroborated by persisted facts.

    A sampled empty page, a failed read, or a schema claiming missing imported
    rows is not evidence that the source table is legitimately empty.
    """
    metadata = getattr(read_result, "sampling_meta", None) or {}
    consistency = metadata.get("row_count_consistency") or {}
    declared_count = getattr(schema, "row_count", None)
    return (
        getattr(read_result, "storage_mode", None) == "persisted_file_rows"
        and getattr(read_result, "sampled", None) is False
        and getattr(read_result, "total_count", None) == 0
        and source_evidence.get("row_count") == 0
        and (declared_count is None or declared_count == 0)
        and not metadata.get("has_more")
        and consistency.get("status") != "mismatch"
    )


def _fill_rule_from_source_refs(
    rule: dict[str, Any],
    source_refs: list[Any] | None,
) -> dict[str, Any]:
    """身份规则缺「主来源表 / 数据源」时，从对象来源引用里补齐。

    用户 2026-09-30 真机反馈：「主来源表明明选了，却报『请选择对象身份的主来源表』」。
    真机数据（entity 3047 / project 395）显示：主来源表信息**在** `ontology_entities.source_refs[]`
    （`datasource_id` + `table_name`），但 **不在** `identity_rule` 里 —— 校验侧只读后者 ⇒ 误报。
    这里按"以已声明的来源引用为准"补齐（只补**缺的**键，不覆盖已有值）：

    - `primary_source_table` ← ref.table_name（优先取 identity_rule 里已给的表名对应的 ref，否则第一个带表名的 ref）
    - `datasource_id` ← ref.datasource_id（同上）
    """

    filled = dict(rule or {})
    has_table = bool(_text(filled.get("primary_source_table")))
    has_datasource = bool(_text(filled.get("datasource_id") or filled.get("data_source_id")))
    if has_table and has_datasource:
        return filled
    refs = [ref for ref in (source_refs or []) if isinstance(ref, Mapping)]
    if not refs:
        return filled
    preferred_table = _text(filled.get("primary_source_table"))
    ordered = sorted(
        refs,
        key=lambda ref: 0 if preferred_table and _text(ref.get("table_name")) == preferred_table else 1,
    )
    if not has_table:
        for ref in ordered:
            table_name = _text(ref.get("table_name"))
            if table_name:
                filled["primary_source_table"] = table_name
                break
    if not has_datasource:
        for ref in ordered:
            try:
                datasource_id = int(ref.get("datasource_id") or 0)
            except (TypeError, ValueError):
                datasource_id = 0
            if datasource_id > 0:
                filled["datasource_id"] = datasource_id
                break
    return filled


def _configuration_issues(identity_rule: Mapping[str, Any]) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    if not _text(identity_rule.get("primary_source_table")):
        issues.append({"code": "identity_primary_source_table_required", "message": "请选择对象身份的主来源表。"})
    if not _key_fields(identity_rule):
        issues.append({"code": "identity_source_key_fields_required", "message": "请选择至少一个来源唯一字段。"})
    if not _text(identity_rule.get("id_expression")):
        issues.append({"code": "identity_expression_required", "message": "请补全对象 ID 表达式。"})
    try:
        datasource_id = int(identity_rule.get("datasource_id") or identity_rule.get("data_source_id") or 0)
    except (TypeError, ValueError):
        datasource_id = 0
    if datasource_id <= 0:
        issues.append({"code": "identity_datasource_required", "message": "请选择对象身份所属的数据源。"})
    return issues


async def validate_manual_identity_rule(
    db: AsyncSession,
    *,
    project_id: int,
    identity_rule: Mapping[str, Any] | None,
    source_refs: list[Any] | None = None,
    sample_size: int = 200,
) -> dict[str, Any]:
    """Validate a user-selected identity against current Schema and bounded rows.

    The check never infers a key.  It only validates the explicit datasource,
    table, fields and expression supplied by the manual modeling form.
    """
    rule = _fill_rule_from_source_refs(dict(identity_rule or {}), source_refs)
    issues = _configuration_issues(rule)
    if issues:
        return _result(status="blocked", issues=issues, identity_rule=rule)

    datasource_id = int(rule.get("datasource_id") or rule.get("data_source_id"))
    table_name = _text(rule.get("primary_source_table"))
    datasource = await db.scalar(
        select(DataSource).where(
            DataSource.id == datasource_id,
            DataSource.project_id == int(project_id),
        )
    )
    if datasource is None:
        return _result(
            status="blocked",
            issues=[{
                "code": "identity_datasource_not_found",
                "message": "身份规则引用的数据源不存在或不属于当前项目。",
            }],
            identity_rule=rule,
        )

    schemas = (
        await db.execute(
            select(TableSchema).where(TableSchema.data_source_id == datasource_id)
        )
    ).scalars().all()
    schema_records = [
        {
            "datasource_id": datasource_id,
            "table_name": getattr(item, "table_name", ""),
            "table_ref": getattr(item, "table_ref", None),
            "schema_name": getattr(item, "schema_name", None),
            "columns": getattr(item, "columns", None) or [],
            "primary_key": getattr(item, "primary_key", None) or [],
            # 目标 ⑧：执行后端（virtual/derived）的来源声明门禁要判来源种类
            "source_object_kind": str(
                (getattr(item, "semantic_metadata", None) or {}).get("source_object_kind")
                if isinstance(getattr(item, "semantic_metadata", None), dict)
                else ""
            ).strip().casefold(),
        }
        for item in schemas
    ]
    requested_schema = _text(
        rule.get("source_schema")
        or rule.get("schema_name")
        or next(
            (
                ref.get("schema_name")
                for ref in (source_refs or [])
                if isinstance(ref, Mapping)
                and _text(ref.get("table_name") or ref.get("table"))
                .casefold() == table_name.casefold()
            ),
            "",
        )
    )
    matching_schema_rows = [
        item for item in schemas
        if _text(getattr(item, "table_name", "")).casefold() == table_name.casefold()
        and (not requested_schema or _text(getattr(item, "schema_name", "")).casefold() == requested_schema.casefold())
    ]
    if len(matching_schema_rows) != 1:
        return _result(
            status="blocked",
            issues=[{
                "code": "identity_source_schema_ambiguous" if len(matching_schema_rows) > 1 else "identity_source_schema_not_found",
                "message": (
                    "身份规则引用的来源表在当前数据源中匹配多个 Schema，请补充 Schema。"
                    if len(matching_schema_rows) > 1
                    else "身份规则引用的来源表不在当前 Schema 中。"
                ),
                "table_name": table_name,
                "schema_name": requested_schema or None,
            }],
            identity_rule=rule,
        )
    schema_issues = identity_rule_schema_issues(
        rule,
        schema_records=schema_records,
        require_schema_evidence=True,
        source_refs=source_refs or [],
    )
    if schema_issues:
        return _result(status="blocked", issues=schema_issues, identity_rule=rule)

    selected_schema = matching_schema_rows[0]
    schema_document = canonical_schema_document(
        [{
            "table_name": getattr(selected_schema, "table_name", ""),
            "table_ref": getattr(selected_schema, "table_ref", None),
            "schema_name": getattr(selected_schema, "schema_name", None),
            "columns": getattr(selected_schema, "columns", None) or [],
            "primary_key": getattr(selected_schema, "primary_key", None) or [],
        }],
        connector_type=str(datasource.type or ""),
    )
    from services.sample_source_scope import descriptor
    from services.sample_evidence import digest
    source_evidence = {
        "source_version": descriptor(datasource, selected_schema),
        "datasource_id": datasource_id,
        "datasource_name": _text(datasource.name),
        "datasource_type": _text(datasource.type),
        "schema_name": _text(getattr(selected_schema, "schema_name", "")) or None,
        "table_name": table_name,
        "table_ref": _text(getattr(selected_schema, "table_ref", "")) or None,
        "schema_fingerprint": canonical_schema_fingerprint(schema_document),
        "datasource_updated_at": str(getattr(datasource, "updated_at", None) or getattr(datasource, "created_at", None) or "") or None,
    }
    try:
        revision = await SourceDataReader(db).persisted_table_revision(
            project_id=int(project_id),
            datasource_id=datasource_id,
            table_name=table_name,
            schema_name=source_evidence["schema_name"],
            table_ref=source_evidence["table_ref"],
        )
        source_evidence["data_revision"] = revision.get("revision")
        source_evidence["row_count"] = revision.get("row_count")
    except Exception:
        # Live database/API sources do not expose persisted row revisions;
        # their schema and datasource timestamps remain the available evidence.
        pass
    identity_sample_limit = max(20, min(int(sample_size or 200), 1000))
    try:
        read_result = await SourceDataReader(db).read_table_sample(
            project_id=int(project_id),
            datasource_id=datasource_id,
            table_name=table_name,
            schema_name=source_evidence["schema_name"],
            table_ref=source_evidence["table_ref"],
            limit=identity_sample_limit,
            purpose="manual_ontology_identity_validation",
            strategy="spread",
        )
    except Exception as exc:
        return _result(
            status="unavailable",
            issues=[{
                "code": "identity_source_sample_unavailable",
                "message": f"读取身份规则来源样本失败：{str(exc)[:300]}",
            }],
            identity_rule=rule,
            source_evidence=source_evidence,
        )

    sampled_rows = [dict(item or {}) for item in list(read_result.rows or [])]
    presence_fields = rule.get("absence_if_all_blank") or []
    if not isinstance(presence_fields, list) or any(not isinstance(f, str) or not f.strip() for f in presence_fields):
        return _result(status="unavailable", issues=[{"code": "identity_presence_fields_invalid",
            "message": "业务存在性字段必须是当前来源的字段名数组。"}], identity_rule=rule, source_evidence=source_evidence)
    if any(field not in row for field in presence_fields for row in sampled_rows):
        return _result(status="unavailable", issues=[{"code": "identity_presence_field_unavailable",
            "message": "样本未提供判断业务对象是否产生的字段，请核对来源绑定。"}], identity_rule=rule, source_evidence=source_evidence)
    rows = [row for row in sampled_rows if not presence_fields or any(
        row[f] is not None and (not isinstance(row[f], str) or row[f].strip()) for f in presence_fields)]
    fields = _key_fields(rule)
    # 用户 2026-10-09：物化口径（写在身份规则里，随身份规则一起落库与下发）。
    #   per_row（默认）= 现状：每行一个身份，身份必须逐行唯一；
    #   distinct_by_identity = 维对象：源里同一身份多行，物化时按身份收敛为一行。
    # 口径归一化收敛到 object_row_policy（2026-11-04）：除显式 row_policy 外，
    # AI 常写的 strategy=distinct_values 等等价写法同样算「按身份去重」，
    # 否则维对象的重复身份会被当成错误阻断（真机项目 859）。
    from services.object_row_policy import entity_object_row_policy

    row_policy = entity_object_row_policy({"identity_rule": rule})
    dedupe_by_identity = row_policy == "distinct_by_identity"
    identities: list[tuple[str, ...]] = []
    empty_count = 0
    for row in rows:
        values = tuple(_text(row.get(field)) for field in fields)
        if any(not value for value in values):
            empty_count += 1
            continue
        identities.append(values)
    counts = Counter(identities)
    duplicate_count = sum(1 for count in counts.values() if count > 1)
    observed_total = getattr(read_result, "total_count", None)
    total_count = int(observed_total) if observed_total is not None else None
    scan_scope = "full" if (total_count == len(sampled_rows) and not getattr(read_result, "sampled", True)
                            and not (getattr(read_result, "sampling_meta", None) or {}).get("has_more")) else "sample"
    source_evidence.update({
        "sample_hash": digest(sampled_rows),
        "scan_scope": scan_scope,
        "storage_mode": getattr(read_result, "storage_mode", None),
        "sampling": {
            "strategy": "spread",
            "requested_limit": identity_sample_limit,
            "returned_row_count": len(sampled_rows),
            "sampled": bool(getattr(read_result, "sampled", True)),
            "sampling_meta": dict(getattr(read_result, "sampling_meta", None) or {}),
        },
    })
    metrics = {
        "scanned_row_count": len(sampled_rows),
        **({"absent_object_count": len(sampled_rows) - len(rows), "present_object_count": len(rows)} if presence_fields else {}),
        "total_row_count": total_count,
        "non_empty_identity_count": len(identities),
        "distinct_identity_count": len(counts),
        "duplicate_identity_count": duplicate_count,
        "empty_identity_count": empty_count,
        # 2026-10-10（目标 ⑦ 闭环）：**比率在服务端算**。
        # 此前只有计数、唯一率/空值率由前端现算（ObjectModal），于是结论没法落库、
        # 也没法被推荐与门禁复用。这里补上两个自描述比率（保留 4 位小数）。
        "unique_rate": (
            round(len(counts) / len(identities), 4) if identities else None
        ),
        "empty_rate": (
            round(empty_count / len(rows), 4) if rows else None
        ),
    }
    result_issues: list[dict[str, Any]] = []
    if not rows:
        if sampled_rows:
            return _result(status="object_not_observed", issues=[{"code": "identity_object_not_observed", "severity": "info",
                "message": "本次样本中的业务对象均未产生，尚无可验证的身份值。"}],
                identity_rule=rule, metrics=metrics, source_evidence=source_evidence)
        if _confirmed_empty_persisted_source(read_result, source_evidence, selected_schema):
            return _result(
                status="empty_table",
                issues=[{"code": "identity_source_table_empty", "severity": "info", "blocking": False,
                         "message": "来源表当前为0行，身份规则未进行数据验证；空表是正常数据条件，不阻断身份规则提交。"}],
                identity_rule=rule, metrics=metrics, source_evidence=source_evidence,
            )
        result_issues.append({"code": "identity_source_sample_empty", "message": "当前来源未返回可检查的样本记录。"})
    if empty_count:
        result_issues.append({"code": "identity_sample_contains_empty_keys", "message": f"样本中有 {empty_count} 行缺少身份字段值。"})
    # 2026-10-10 用户口径：**身份值本身要是可安全回查的 token，且不该拿时间戳当业务身份**
    # （生产项目 12 记录 #50 就是这么炸的）。这里用真实样本值 + Schema 声明类型判，
    # 结论随 sample_validation 一起落库，供推荐/门禁复用。
    result_issues.extend(
        _identity_value_token_issues(rows, fields, table_name=table_name)
    )
    temporal_issue = _temporal_only_identity_issue(
        fields,
        _column_type_index(selected_schema),
    )
    if temporal_issue is not None:
        result_issues.append(temporal_issue)
    # 用户 2026-10-09：**按身份去重的物化对象（维对象）**。
    # 身份规则显式声明 `row_policy=distinct_by_identity` 时，源里同一身份出现多行是**预期**的
    # —— 例如库存台账里隐含的仓库维度（项目343实测：500 行台账只有 329 个仓库），
    # 物化阶段会按身份收敛成一行。此时重复键**不再阻断**，只留一条 info 提示便于核对；
    # 默认 `row_policy=per_row` 时维持原有强校验（身份必须逐行唯一）。
    if duplicate_count:
        if dedupe_by_identity:
            result_issues.append({
                "code": "identity_duplicates_will_be_deduplicated",
                "severity": "info",
                "message": (
                    f"样本中发现 {duplicate_count} 个重复身份键；该对象声明按身份去重"
                    f"（row_policy=distinct_by_identity），物化时会按身份收敛为一条。"
                ),
            })
        else:
            result_issues.append({"code": "identity_sample_contains_duplicate_keys", "message": f"样本中发现 {duplicate_count} 个重复身份键。"})
    # 只有非 info 的问题才阻断（info 仅用于提示，不参与 passed/blocked 判定）。
    blocking_issues = [issue for issue in result_issues if str(issue.get("severity") or "").lower() != "info"]
    return _result(
        status="passed" if not blocking_issues else "blocked",
        issues=result_issues,
        identity_rule=rule,
        metrics=metrics,
        source_evidence=source_evidence,
    )


async def persist_identity_sample_validation(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int,
    class_name: str,
    validation_result: Mapping[str, Any],
) -> dict[str, Any]:
    """把一次样本校验的结论**落库**到对象的身份规则上（目标 ⑦，2026-10-10）。

    为什么要落库：样本校验算出来的唯一率/空值率/扫描范围是**可复用的依据**——
    推荐要按它排序、治理面要显示"这个身份规则什么时候验过、结论如何"、审计要能回看。
    此前它只是接口返回值：前端展示完就丢（保存前还会 `delete rule.sample_validation`），
    于是同一件事每次都要重算，历史结论无从追溯。

    落点：`ontology_entities.source_refs[].identity_rule.sample_validation`
    （身份规则的事实源就在 source_refs 里；对象表没有顶层 identity_rule 列）。
    只认**已存在**的身份规则：找不到就如实返回 persisted=False，不凭空造一个来源引用。
    """

    from app.models import OntologyEntity

    class_key = str(class_name or "").strip()
    if not class_key:
        return {"persisted": False, "reason": "缺少对象标识"}
    entity = (
        await db.execute(
            select(OntologyEntity).where(
                OntologyEntity.project_id == int(project_id),
                OntologyEntity.ontology_id == int(ontology_id),
                OntologyEntity.entity_key == class_key,
            )
        )
    ).scalars().first()
    if entity is None:
        entity = (
            await db.execute(
                select(OntologyEntity).where(
                    OntologyEntity.project_id == int(project_id),
                    OntologyEntity.ontology_id == int(ontology_id),
                    OntologyEntity.name_en == class_key,
                )
            )
        ).scalars().first()
    if entity is None:
        return {"persisted": False, "reason": f"对象 {class_key} 不存在于当前本体工作副本"}

    validation = (validation_result or {}).get("identity_rule") or {}
    sample_validation = (
        validation.get("sample_validation")
        if isinstance(validation, Mapping)
        else None
    )
    if not isinstance(sample_validation, Mapping):
        return {"persisted": False, "reason": "校验结果里没有 sample_validation"}

    validated_rule = validation_result.get("identity_rule") or {}
    expected_table = str(validated_rule.get("primary_source_table") or "").strip().lower()
    raw_refs = entity.source_refs if isinstance(entity.source_refs, list) else []
    refs = [dict(ref) if isinstance(ref, Mapping) else ref for ref in raw_refs]
    target_index: int | None = None
    fallback_index: int | None = None
    for index, ref in enumerate(refs):
        if not isinstance(ref, dict):
            continue
        rule = ref.get("identity_rule") if isinstance(ref.get("identity_rule"), dict) else {}
        if not rule:
            continue
        if fallback_index is None:
            fallback_index = index
        if expected_table and str(rule.get("primary_source_table") or "").strip().lower() == expected_table:
            target_index = index
            break
    index = target_index if target_index is not None else fallback_index
    if index is None:
        return {"persisted": False, "reason": "该对象还没有身份规则，先声明身份再校验"}

    ref = dict(refs[index])
    rule = dict(ref.get("identity_rule") or {})
    from services.ontology_repository import _identity_rule_signature
    from services.sample_evidence import valid_observation, digest
    from services.sample_source_scope import scope_is_current
    observed = sample_validation.get("sample_evidence")
    if (_identity_rule_signature(_fill_rule_from_source_refs(rule, [ref])) != _identity_rule_signature(validated_rule)
            or not valid_observation(observed, "identity") or observed.get('origin') != 'controlled_source'
            or not observed['sources'] or observed['subject'].get('rule_hash') != digest({k:v for k,v in validated_rule.items() if k != 'sample_validation'})
            or observed['outcome'] != {'status': sample_validation.get('status'), 'metrics': sample_validation.get('metrics') or {}}):
        return {"persisted": False, "reason": "身份规则已变化或缺少受控观察，请重新校验"}
    if not await scope_is_current(db, project_id, observed['sources'], {}):
        return {"persisted": False, "reason": "来源版本已变化，请重新校验"}
    rule["sample_validation"] = dict(sample_validation)
    ref["identity_rule"] = rule
    refs[index] = ref
    # JSON 列必须整体重新赋值才会被 SQLAlchemy 认作变更（原地改会被静默跳过）
    entity.source_refs = refs
    await db.flush()
    return {
        "persisted": True,
        "entity_key": str(entity.entity_key or ""),
        "primary_source_table": str(rule.get("primary_source_table") or ""),
        "status": str(sample_validation.get("status") or ""),
        "validated_at": str(sample_validation.get("validated_at") or ""),
    }


__all__ = ["persist_identity_sample_validation", "validate_manual_identity_rule"]
