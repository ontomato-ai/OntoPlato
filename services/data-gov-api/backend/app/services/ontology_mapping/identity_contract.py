"""Deterministic M3 identity checks for publication planning."""

from __future__ import annotations

import re
from typing import Any, Iterable, Mapping

from services.m3_identity import m3_class_nickname, m3_relation_name
from services.platform_object_id import ALGORITHM, parse_platform_identity_expression
from services.source_identity import canonical_field_token, canonical_source_token


_IDENTITY_EXPRESSION_TOKEN_RE = re.compile(r"\{([^{}]+)\}")
_IDENTITY_DYNAMIC_TOKENS = {
    "namespace",
    "row_index",
    "batch_id",
    "run_id",
    "current_time",
}


def _identity_schema_token(value: Any) -> str:
    return canonical_source_token(value)


def _identity_field_token(value: Any) -> str:
    return canonical_field_token(value)


def _identity_schema_records(
    schema_records: Iterable[Mapping[str, Any]] | None,
) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for raw in schema_records or []:
        if not isinstance(raw, Mapping):
            continue
        raw_table_aliases = raw.get("table_aliases") or []
        if isinstance(raw_table_aliases, (str, bytes)):
            raw_table_aliases = [raw_table_aliases]
        raw_field_names = raw.get("field_names") or []
        if isinstance(raw_field_names, (str, bytes)):
            raw_field_names = [raw_field_names]
        table_aliases = {
            _identity_schema_token(value)
            for value in raw_table_aliases
            if _identity_schema_token(value)
        }
        field_names = {
            _identity_field_token(value)
            for value in raw_field_names
            if _identity_field_token(value)
        }
        if not table_aliases:
            for key in ("table_name", "table_ref", "schema_name"):
                value = str(raw.get(key) or "").strip()
                if value:
                    table_aliases.add(_identity_schema_token(value))
        if not field_names:
            columns = raw.get("columns") or raw.get("fields") or []
            if isinstance(columns, Mapping):
                columns = columns.get("columns") or columns.get("fields") or []
            for column in columns if isinstance(columns, list) else []:
                if not isinstance(column, Mapping):
                    continue
                for key in ("name", "field_name", "column_name", "field", "key"):
                    value = column.get(key)
                    if str(value or "").strip():
                        field_names.add(_identity_field_token(value))
                        break
        if not table_aliases:
            continue
        records.append(
            {
                "datasource_id": raw.get("datasource_id") or raw.get("data_source_id"),
                # 保留原始物理表名，供 available_table_names 回显真实表名，
                # 帮助 Agent 从中文别名纠错到真实技术表名。
                "table_name": str(raw.get("table_name") or "").strip(),
                "table_aliases": table_aliases,
                "field_names": field_names,
                # 目标 ⑧：来源对象种类（table/view/sql_dataset/document_dataset…）。
                # `derived` 的"来源必须是数据集/派生定义"这条判据只认它，缺了就只能按未知处理（不猜）。
                "source_object_kind": _identity_source_object_kind(raw),
            }
        )
    return records


def _identity_source_object_kind(raw: Mapping[str, Any]) -> str:
    """从 schema 投影里取来源对象种类（顶层优先，其次 semantic_metadata）。"""

    metadata = raw.get("semantic_metadata")
    metadata = metadata if isinstance(metadata, Mapping) else {}
    return str(
        raw.get("source_object_kind")
        or metadata.get("source_object_kind")
        or ""
    ).strip().casefold()


# 目标 ⑧：能被 `execution_mode=derived` 认可为"派生来源"的对象种类。
# 与 `services/sql_dataset_service.DATASET_SOURCE_KIND / DOCUMENT_DATASET_SOURCE_KIND` 同口径；
# 这里写字面量是为了不让发布计划的身份契约反向依赖数据集服务（避免循环依赖）。
_DERIVED_SOURCE_OBJECT_KINDS = {"sql_dataset", "document_dataset"}

_EXECUTION_MODE_SOURCE_KEYS = {
    "virtual": "virtual_source",
    "derived": "derived_source",
}


def _execution_backend_source_ref(rule: Mapping[str, Any], key: str) -> dict[str, Any]:
    """读取 virtual/derived 的来源声明（兼容对象/字符串两种写法）。"""

    raw = rule.get(key)
    if isinstance(raw, Mapping):
        table_name = str(
            raw.get("table_name") or raw.get("table") or raw.get("table_ref") or ""
        ).strip()
        datasource_id = raw.get("datasource_id") or raw.get("data_source_id")
        return {"table_name": table_name, "datasource_id": datasource_id}
    text = str(raw or "").strip()
    if not text:
        return {"table_name": "", "datasource_id": None}
    # 字符串写法允许 `datasource_id:table_name` 与裸表名两种
    if ":" in text:
        left, right = text.split(":", 1)
        if left.strip().isdigit() and right.strip():
            return {"table_name": right.strip(), "datasource_id": int(left.strip())}
    return {"table_name": text, "datasource_id": None}


def _execution_backend_issues(
    rule: Mapping[str, Any],
    records: list[dict[str, Any]],
    *,
    entity_key: str,
    entity_name: str,
    target: Any,
) -> list[dict[str, Any]]:
    """`virtual` / `derived` 的**显式来源声明**门禁（目标 ⑧，2026-10-10）。

    口径（与 `docs/architecture/2026-09-25-虚拟查询与按需物化执行策略评估.md` 不冲突——
    那边把"下推查询引擎"列为暂不实现，这里只把**声明与可读路径**做成硬契约）：
    - `virtual`：只发布结构、不物化数据 ⇒ **必须**声明 `virtual_source`（按需查询的只读来源）；
      否则消费者拿不到任何行、也不知道该去哪儿读，就是"声明得比执行宽"。
    - `derived`：行来自**派生来源**（数据集/派生定义）⇒ **必须**声明 `derived_source`，
      且该来源的种类必须是数据集类；声明在普通在线表上应改用 `materialized`（否则与默认行为无从区分）。
    - Schema 依据不可用（`records` 为空）时只校验"声明了没有、形状对不对"，
      存在性与种类仍按平台既有惯例留给调用方的更宽门禁（**不臆造**）。
    """

    mode = str(rule.get("execution_mode") or "").strip().casefold()
    key = _EXECUTION_MODE_SOURCE_KEYS.get(mode)
    if not key:
        return []
    ref = _execution_backend_source_ref(rule, key)
    table_name = ref["table_name"]
    datasource_id = ref["datasource_id"]
    label = entity_name or entity_key or "该对象"
    if not table_name:
        return [
            {
                "code": "identity_execution_mode_source_missing",
                "severity": "error",
                "message": (
                    f"对象“{label}”的执行后端 execution_mode={mode}，**必须**在身份规则里声明 "
                    f"`{key}`（形如 {{\"datasource_id\": <数据源>, \"table_name\": <表/数据集>}}）："
                    + (
                        "虚拟对象只发布结构、不落数据，不声明按需查询来源，消费方既拿不到行也无处可读。"
                        if mode == "virtual"
                        else "派生对象的行来自数据集/派生定义，不声明来源就与默认物化无从区分。"
                    )
                ),
                "target_type": "entity",
                "target": target or entity_key,
                "details": {
                    "entity_key": entity_key,
                    "execution_mode": mode,
                    "required_key": key,
                },
            }
        ]
    if not records:
        return []
    table_token = _identity_schema_token(table_name)
    candidates = [
        record
        for record in records
        if table_token in record["table_aliases"]
        and (
            datasource_id in (None, "")
            or str(record.get("datasource_id") or "") == str(datasource_id)
        )
    ]
    if not candidates:
        return [
            {
                "code": "identity_execution_mode_source_unknown",
                "severity": "error",
                "message": (
                    f"对象“{label}”声明的 {key}={table_name} 不在当前项目 Schema 中。"
                ),
                "target_type": "entity",
                "target": target or entity_key,
                "details": {
                    "entity_key": entity_key,
                    "execution_mode": mode,
                    "datasource_id": datasource_id,
                    "table_name": table_name,
                    "available_table_names": sorted(
                        {
                            str(record.get("table_name") or "").strip()
                            for record in records
                            if str(record.get("table_name") or "").strip()
                        }
                    )[:30],
                },
            }
        ]
    if mode != "derived":
        return []
    record = candidates[0]
    kind = str(record.get("source_object_kind") or "").strip().casefold()
    if kind in _DERIVED_SOURCE_OBJECT_KINDS:
        # 派生对象的行来自这个数据集 ⇒ 身份也必须建在它上面（否则发布计划会同时扫
        # 原始在线表与数据集，行身份来自哪一边就说不清了）。
        primary_table = str(rule.get("primary_source_table") or "").strip()
        if primary_table and _identity_schema_token(primary_table) != table_token:
            return [
                {
                    "code": "identity_execution_mode_derived_source_mismatch",
                    "severity": "error",
                    "message": (
                        f"对象“{label}”的 derived_source={table_name} 与身份规则的主来源表 "
                        f"{primary_table} 不一致：派生对象的行与身份都必须来自那个数据集。"
                    ),
                    "target_type": "entity",
                    "target": target or entity_key,
                    "details": {
                        "entity_key": entity_key,
                        "execution_mode": mode,
                        "derived_source": table_name,
                        "primary_source_table": primary_table,
                    },
                }
            ]
        return []
    return [
        {
            "code": "identity_execution_mode_derived_source_not_dataset",
            "severity": "error",
            "message": (
                f"对象“{label}”声明 execution_mode=derived，但来源 {table_name} 的种类是 "
                f"{kind or '未知（来源结构未刷新，无法确认是数据集）'}（不是数据集/派生定义）。"
                "直接从在线表取数请用 materialized（默认）；来源是数据集请刷新该来源结构后重试。"
            ),
            "target_type": "entity",
            "target": target or entity_key,
            "details": {
                "entity_key": entity_key,
                "execution_mode": mode,
                "datasource_id": record.get("datasource_id"),
                "table_name": table_name,
                "source_object_kind": kind,
                "accepted_source_object_kinds": sorted(_DERIVED_SOURCE_OBJECT_KINDS),
            },
        }
    ]


def _identity_rule_source_refs(identity_rule: Mapping[str, Any]) -> list[dict[str, Any]]:
    refs: list[dict[str, Any]] = []
    primary_table = str(identity_rule.get("primary_source_table") or "").strip()
    primary_datasource = identity_rule.get("datasource_id") or identity_rule.get("data_source_id")
    if primary_table:
        refs.append(
            {
                "table_name": primary_table,
                "datasource_id": primary_datasource,
                "source_key_fields": list(identity_rule.get("source_key_fields") or []),
                "role": "primary",
            }
        )
    for item in identity_rule.get("source_key_mappings") or []:
        if not isinstance(item, Mapping):
            continue
        table_name = str(item.get("table_name") or item.get("table") or "").strip()
        if not table_name:
            continue
        refs.append(
            {
                "table_name": table_name,
                "datasource_id": item.get("datasource_id") or item.get("data_source_id") or primary_datasource,
                "source_key_fields": list(item.get("source_key_fields") or []),
                "role": "mapping",
            }
        )
    return refs


def _has_union_branch_constant(rule: Mapping[str, Any], strategy: str) -> bool:
    """Recognize the exact virtual branch token injected by logical UNION execution."""
    if strategy != "multi_table_merge" or rule.get("object_id_algorithm") != ALGORITHM:
        return False
    composition = rule.get("composition")
    constants = rule.get("source_constants")
    if (not isinstance(composition, Mapping) or composition.get("contract") != "object-composition-lineage/v1"
            or composition.get("kind") != "union" or not isinstance(constants, Mapping)):
        return False
    primary = (rule.get("datasource_id") or rule.get("data_source_id"), rule.get("primary_source_table"))
    branch_id = constants.get("composition_source")
    branches = composition.get("sources")
    if not (isinstance(branch_id, str) and re.fullmatch(r"branch_[0-9a-f]{16}", branch_id)
            and isinstance(branches, list) and len(branches) >= 2):
        return False
    proof = branches[0]
    parsed = parse_platform_identity_expression(str(rule.get("id_expression") or ""))
    return (isinstance(proof, Mapping) and proof.get("branch_id") == branch_id
            and (proof.get("datasource_id"), proof.get("table_name")) == primary
            and parsed is not None and parsed[1][0] == (primary[1], "composition_source"))


def identity_rule_schema_issues(
    identity_rule: Any,
    *,
    schema_records: Iterable[Mapping[str, Any]] | None,
    require_schema_evidence: bool = False,
    source_refs: Any = None,
    entity_key: str = "",
    entity_name: str = "",
    target: Any = None,
) -> list[dict[str, Any]]:
    """Validate identity source tables, key fields and qualified expression fields.

    ``schema_records`` is intentionally a small projection of the current
    project's TableSchema facts.  By default an empty projection means schema
    evidence is unavailable and is left to the caller's broader completion
    gate; publication callers can set ``require_schema_evidence=True`` to turn
    that absence into an explicit blocker. Document concepts do not reference
    database columns and are excluded.
    """
    rule = identity_rule if isinstance(identity_rule, Mapping) else {}
    # 目标 ⑧：对象级执行后端。取值写错时**必须报错**——写错会被当成默认 materialized 静默物化数据，
    # 与"虚拟对象只发布结构"的意图正好相反，属最危险的那类静默偏差。
    execution_mode = str(rule.get("execution_mode") or "").strip().casefold()
    if execution_mode and execution_mode not in {"materialized", "virtual", "derived"}:
        return [
            {
                "code": "identity_execution_mode_unknown",
                "severity": "error",
                "message": (
                    f"对象执行后端 execution_mode={rule.get('execution_mode')!r} 不支持；"
                    "只允许 materialized（默认，物化数据）/ virtual（只发布结构、不物化数据）/ "
                    "derived（来源是数据集或派生定义）。"
                ),
            }
        ]
    strategy = str(rule.get("strategy") or rule.get("rule_type") or "").strip().casefold()
    document_like = strategy == "document_concept" or str(
        rule.get("evidence_mode") or ""
    ).strip().casefold() in {
        "document_evidence",
        "document_source",
    }
    records = _identity_schema_records(schema_records)
    backend_issues = _execution_backend_issues(
        rule,
        records,
        entity_key=entity_key,
        entity_name=entity_name,
        target=target,
    )
    if document_like:
        # 文档概念不引用数据库列，但执行后端的**来源声明**门禁照样适用
        # （文档对象也可以声明 derived 来源是文档数据集）。
        return list(backend_issues)
    if not records:
        if not require_schema_evidence:
            return list(backend_issues)
        refs = _identity_rule_source_refs(rule)
        if not refs:
            return list(backend_issues)
        issues: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        for ref in refs:
            table_name = str(ref.get("table_name") or "").strip()
            if not table_name:
                continue
            datasource_id = ref.get("datasource_id")
            dedupe_key = (
                _identity_schema_token(table_name),
                str(datasource_id or "").strip(),
            )
            if dedupe_key in seen:
                continue
            seen.add(dedupe_key)
            issues.append(
                {
                    "code": "identity_source_schema_unavailable",
                    "severity": "error",
                    "message": (
                        f"对象“{entity_name or entity_key}”的唯一标识引用的来源表 "
                        f"{table_name} 当前没有可用的项目结构信息，无法核对标识字段。"
                    ),
                    "target_type": "entity",
                    "target": target or entity_key,
                    "details": {
                        "entity_key": entity_key,
                        "table_name": table_name,
                        "datasource_id": datasource_id,
                        "source_key_fields": [
                            str(field).strip()
                            for field in ref.get("source_key_fields") or []
                            if str(field or "").strip()
                        ],
                        "schema_record_count": 0,
                    },
                }
            )
        return [*backend_issues, *issues]

    issues: list[dict[str, Any]] = []
    if isinstance(source_refs, Mapping):
        nested_fields = source_refs.get("fields")
        source_ref_items = (
            [item for item in nested_fields if isinstance(item, Mapping)]
            if isinstance(nested_fields, list)
            else [source_refs]
        )
    else:
        source_ref_items = [
            item for item in source_refs or [] if isinstance(item, Mapping)
        ]
    if not rule.get("datasource_id") and not rule.get("data_source_id"):
        primary_table_token = _identity_schema_token(rule.get("primary_source_table"))
        for ref in source_ref_items:
            ref_table_token = _identity_schema_token(
                ref.get("table_name") or ref.get("table") or ref.get("source_table")
            )
            if primary_table_token and ref_table_token == primary_table_token:
                datasource_id = ref.get("datasource_id") or ref.get("data_source_id")
                if datasource_id not in (None, ""):
                    rule = {**rule, "datasource_id": datasource_id}
                    break
    refs = _identity_rule_source_refs(rule)
    def find_table_candidates(
        table_name: Any,
        datasource_id: Any,
    ) -> list[dict[str, Any]]:
        table_token = _identity_schema_token(table_name)
        if not table_token:
            return []
        return [
            record
            for record in records
            if table_token in record["table_aliases"]
            and (
                datasource_id in (None, "")
                or str(record.get("datasource_id") or "") == str(datasource_id)
            )
        ]

    for ref in refs:
        table_name = str(ref.get("table_name") or "").strip()
        table_token = _identity_schema_token(table_name)
        if not table_token:
            continue
        datasource_id = ref.get("datasource_id")
        candidates = find_table_candidates(table_name, datasource_id)
        if len(candidates) == 0:
            issues.append(
                {
                    "code": "identity_source_schema_not_found",
                    "severity": "error",
                    "message": (
                        f"对象“{entity_name or entity_key}”的唯一标识引用的来源表 "
                        f"{table_name} 不在当前项目里（可能已被移除或改名）。"
                    ),
                    "target_type": "entity",
                    "target": target or entity_key,
                    "details": {
                        "entity_key": entity_key,
                        "primary_source_table": str(rule.get("primary_source_table") or ""),
                        "table_name": table_name,
                        "datasource_id": datasource_id,
                        "source_key_fields": [
                            str(field).strip()
                            for field in ref.get("source_key_fields") or []
                            if str(field or "").strip()
                        ],
                        # 直接列出项目里真实可用的技术表名，避免 Agent 拿中文表注释当表名反复试错
                        "available_table_names": sorted(
                            {
                                str(record.get("table_name") or "").strip()
                                for record in records
                                if str(record.get("table_name") or "").strip()
                            }
                        )[:30],
                    },
                }
            )
            continue
        if len(candidates) > 1 and datasource_id in (None, ""):
            issues.append(
                {
                    "code": "identity_source_schema_ambiguous",
                    "severity": "error",
                    "message": (
                        f"对象“{entity_name or entity_key}”的唯一标识引用的来源表 "
                        f"{table_name} 在多个数据源里同名，请指明用哪个数据源。"
                    ),
                    "target_type": "entity",
                    "target": target or entity_key,
                    "details": {
                        "entity_key": entity_key,
                        "table_name": table_name,
                        "candidate_datasource_ids": [
                            record.get("datasource_id") for record in candidates
                        ],
                    },
                }
            )
            continue
        record = candidates[0]
        key_fields = [
            str(field).strip()
            for field in ref.get("source_key_fields") or []
            if str(field or "").strip()
        ]
        missing_fields = [
            field
            for field in key_fields
            if _identity_field_token(field) not in record["field_names"]
        ]
        if missing_fields:
            issues.append(
                {
                    "code": "identity_source_field_not_found",
                    "severity": "error",
                    "message": (
                        f"对象“{entity_name or entity_key}”的唯一标识引用的来源表 "
                        f"{table_name} 里没有这些字段：{', '.join(missing_fields)}。"
                    ),
                    "target_type": "entity",
                    "target": target or entity_key,
                    "details": {
                        "entity_key": entity_key,
                        "table_name": table_name,
                        "datasource_id": record.get("datasource_id"),
                        "source_key_fields": key_fields,
                        "missing_fields": missing_fields,
                        "available_fields": sorted(record["field_names"]),
                    },
                }
            )

    expression_fields: list[tuple[str, str]] = []
    for token in _IDENTITY_EXPRESSION_TOKEN_RE.findall(
        str(rule.get("id_expression") or "")
    ):
        token = str(token or "").strip()
        if token.casefold() in _IDENTITY_DYNAMIC_TOKENS or "." not in token:
            continue
        table_name, field_name = token.rsplit(".", 1)
        if table_name.strip() and field_name.strip():
            expression_fields.append((table_name.strip(), field_name.strip()))
    if expression_fields:
        virtual_union_branch = _has_union_branch_constant(rule, strategy)
        missing_expression_fields: list[str] = []
        unresolved_expression_tables: list[str] = []
        ambiguous_expression_tables: dict[str, list[Any]] = {}
        for table_name, field_name in expression_fields:
            table_token = _identity_schema_token(table_name)
            source_ref_datasource = next(
                (
                    ref.get("datasource_id")
                    for ref in source_ref_items
                    if _identity_schema_token(
                        ref.get("table_name")
                        or ref.get("table")
                        or ref.get("source_table")
                    )
                    == table_token
                    and ref.get("datasource_id") not in (None, "")
                ),
                None,
            )
            expression_datasource = (
                source_ref_datasource
                if source_ref_datasource not in (None, "")
                else rule.get("datasource_id") or rule.get("data_source_id")
            )
            candidates = find_table_candidates(table_name, expression_datasource)
            if len(candidates) == 0:
                unresolved_expression_tables.append(table_name)
                continue
            if len(candidates) > 1 and expression_datasource in (None, ""):
                ambiguous_expression_tables[table_name] = [
                    record.get("datasource_id") for record in candidates
                ]
                continue
            record = candidates[0]
            if virtual_union_branch and (table_name, field_name) == (rule.get("primary_source_table"), "composition_source"):
                continue
            if _identity_field_token(field_name) not in record["field_names"]:
                missing_expression_fields.append(f"{table_name}.{field_name}")
        if unresolved_expression_tables:
            missing_expression_fields.extend(
                f"{table}.*" for table in unresolved_expression_tables
            )
        if ambiguous_expression_tables:
            issues.append(
                {
                    "code": "identity_source_schema_ambiguous",
                    "severity": "error",
                    "message": (
                        f"对象“{entity_name or entity_key}”身份表达式引用的来源表 "
                        f"{', '.join(sorted(ambiguous_expression_tables))} 在当前项目中匹配多个数据源，请补充 datasource_id。"
                    ),
                    "target_type": "entity",
                    "target": target or entity_key,
                    "details": {
                        "entity_key": entity_key,
                        "expression_tables": ambiguous_expression_tables,
                        "id_expression": str(rule.get("id_expression") or ""),
                    },
                }
            )
        if missing_expression_fields:
            issues.append(
                {
                    "code": "identity_expression_field_not_found",
                    "severity": "error",
                    "message": (
                        f"对象“{entity_name or entity_key}”身份表达式引用了当前 Schema "
                        f"不存在的字段：{', '.join(missing_expression_fields)}。"
                    ),
                    "target_type": "entity",
                    "target": target or entity_key,
                    "details": {
                        "entity_key": entity_key,
                        "primary_source_table": str(rule.get("primary_source_table") or ""),
                        "missing_fields": missing_expression_fields,
                        "id_expression": str(rule.get("id_expression") or ""),
                        # 直接列出项目里真实可用的技术表名，避免 Agent 拿中文表注释当表名反复试错
                        "available_table_names": sorted(
                            {
                                str(record.get("table_name") or "").strip()
                                for record in records
                                if str(record.get("table_name") or "").strip()
                            }
                        )[:30],
                    },
                }
            )
    return [*backend_issues, *issues]


def _class_name_values(item: dict[str, Any]) -> list[str]:
    values: list[str] = []
    for key in (
        "class_name",
        "class_alias",
        "nickname",
        "name",
        "name_en",
        "name_zh",
        "entity_key",
        "id",
    ):
        value = str(item.get(key) or "").strip()
        if value and value not in values:
            values.append(value)
    raw = item.get("raw")
    if isinstance(raw, dict):
        for value in raw.values():
            text = str(value).strip() if isinstance(value, str) else ""
            if text and text not in values:
                values.append(text)
    return values


def _canonical_class_name(item: dict[str, Any]) -> str:
    return str(
        item.get("name_en")
        or item.get("class_name")
        or item.get("entity_key")
        or item.get("name")
        or item.get("id")
        or ""
    ).strip()


def _class_name_index(
    snapshot: dict[str, Any],
) -> tuple[dict[str, str], list[dict[str, Any]]]:
    index: dict[str, str] = {}
    conflicts: list[dict[str, Any]] = []
    for item in snapshot.get("classes") or []:
        if not isinstance(item, dict):
            continue
        canonical = _canonical_class_name(item)
        if not canonical:
            conflicts.append({
                "code": "missing_m3_class_name",
                "reason": "存在缺少英文技术名的本体对象，无法生成 M3 类 nickname。",
            })
            continue
        for alias in _class_name_values(item):
            key = alias.lower()
            previous = index.get(key)
            if previous and previous != canonical:
                conflicts.append({
                    "code": "ambiguous_m3_class_alias",
                    "reason": f"对象别名 {alias} 同时指向 {previous} 和 {canonical}。",
                    "alias": alias,
                })
            else:
                index[key] = canonical
    return index, conflicts


def _relationship_key(item: dict[str, Any]) -> str:
    return str(
        item.get("relationship_key")
        or item.get("relation_key")
        or item.get("edge_name")
        or item.get("relation_name")
        or item.get("name")
        or ""
    ).strip()


def collect_m3_identity_contract_blockers(
    snapshot: dict[str, Any],
    definitions: list[dict[str, Any]],
    *,
    namespace: str,
) -> list[dict[str, Any]]:
    """Return publication blockers for unresolved or colliding M3 identities.

    作用域口径（2026-09-21 归一化）：带**机器可读作用域**的阻断项（
    `relationship_source_class_unresolved` / `relationship_target_class_unresolved` /
    `duplicate_m3_relation_name` 带 `relationship_key`，`mapping_target_class_unresolved`
    带 `mapping_definition_id`）在发布两条路径上按治理待办的忽略作用域过滤；
    其余（`missing_publish_namespace` / `missing_m3_class_name` /
    `ambiguous_m3_class_alias` / `duplicate_m3_class_nickname` / `missing_relationship_key`）
    **设计上没有可安全对齐的作用域**（要么无作用域，要么作用域本身缺失就是问题本身），
    保持无条件阻断：这些是技术标识/命名冲突，改名或补 key 才能修好，不能用"忽略某个
    对象的其它问题"顺带放过。
    """
    blockers: list[dict[str, Any]] = []
    if not str(namespace or "").strip():
        blockers.append({
            "code": "missing_publish_namespace",
            "reason": "缺少发布命名空间，无法生成全局唯一的 M3 nickname。",
        })

    class_index, class_conflicts = _class_name_index(snapshot)
    blockers.extend(class_conflicts)
    canonical_classes = {value.lower() for value in class_index.values()}
    nickname_owners: dict[str, str] = {}
    structured_snapshot = False
    for item in snapshot.get("classes") or []:
        if not isinstance(item, dict):
            continue
        structured_snapshot = structured_snapshot or bool(
            item.get("entity_key") and item.get("name_en")
        )
        canonical = _canonical_class_name(item)
        if not canonical:
            continue
        nickname = m3_class_nickname(namespace, canonical)
        previous = nickname_owners.get(nickname)
        if previous and previous != canonical:
            blockers.append({
                "code": "duplicate_m3_class_nickname",
                "reason": f"对象 {previous} 与 {canonical} 归一化后得到同一个 M3 nickname：{nickname}。",
                "nickname": nickname,
            })
        else:
            nickname_owners[nickname] = canonical

    for definition in definitions or []:
        if not isinstance(definition, dict):
            continue
        if str(definition.get("status") or "").strip().lower() in {
            "ignored",
            "deleted",
            "rejected",
        }:
            continue
        target = definition.get("target") if isinstance(definition.get("target"), dict) else {}
        raw_class = str(target.get("class_name") or "").strip()
        if class_index and raw_class and raw_class.lower() not in class_index:
            blockers.append({
                "code": "mapping_target_class_unresolved",
                "reason": f"字段映射目标对象 {raw_class} 无法解析到本体快照中的 M3 类。",
                "class_name": raw_class,
                # 作用域事实（2026-09-21 口径归一化）：这条问题属于**这条映射规则**，
                # 治理待办里忽略该规则的问题后，发布候选侧同一作用域不再阻断（只留提示）。
                "mapping_definition_id": str(
                    definition.get("id") or definition.get("mapping_definition_id") or ""
                ).strip(),
            })

    relation_owners: dict[str, str] = {}
    relationships = snapshot.get("relationships") or snapshot.get("relations") or []
    for relationship in relationships:
        if not isinstance(relationship, dict):
            continue
        explicit_key = str(relationship.get("relationship_key") or "").strip()
        relationship_key = _relationship_key(relationship)
        if structured_snapshot and not explicit_key:
            blockers.append({
                "code": "missing_relationship_key",
                "reason": "结构化关系缺少稳定 relationship_key。",
            })
            continue
        if not relationship_key:
            blockers.append({
                "code": "missing_relationship_key",
                "reason": "存在缺少稳定 relationship_key 的关系，无法生成独立 M3 关系类型。",
            })
            continue
        source = str(
            class_index.get(
                str(
                    relationship.get("from_class")
                    or relationship.get("fromClass")
                    or relationship.get("source_class")
                    or ""
                ).strip().lower(),
                str(
                    relationship.get("from_class")
                    or relationship.get("fromClass")
                    or relationship.get("source_class")
                    or ""
                ).strip(),
            )
        )
        target_class = str(
            class_index.get(
                str(
                    relationship.get("to_class")
                    or relationship.get("toClass")
                    or relationship.get("target_class")
                    or ""
                ).strip().lower(),
                str(
                    relationship.get("to_class")
                    or relationship.get("toClass")
                    or relationship.get("target_class")
                    or ""
                ).strip(),
            )
        )
        if not source or source.lower() not in canonical_classes:
            blockers.append({
                "code": "relationship_source_class_unresolved",
                "reason": f"关系 {relationship_key} 的起点对象 {source or '未填写'} 无法解析。",
                "relationship_key": relationship_key,
            })
        if not target_class or target_class.lower() not in canonical_classes:
            blockers.append({
                "code": "relationship_target_class_unresolved",
                "reason": f"关系 {relationship_key} 的终点对象 {target_class or '未填写'} 无法解析。",
                "relationship_key": relationship_key,
            })
        technical_name = m3_relation_name(namespace, relationship_key)
        owner = f"{relationship_key}({source}->{target_class})"
        previous = relation_owners.get(technical_name)
        if previous:
            blockers.append({
                "code": "duplicate_m3_relation_name",
                "reason": f"关系 {previous} 与 {owner} 归一化后得到同一个 M3 关系名：{technical_name}。",
                "m3_relation_name": technical_name,
                # 作用域事实（2026-09-21 口径归一化）：按关系作用域比对，与同步预检/待办的
                # `relationship:<key>` 同一口径；仅当关系本身有可推的 key 时才有 token。
                "relationship_key": relationship_key,
            })
        else:
            relation_owners[technical_name] = owner
    return blockers


__all__ = [
    "collect_m3_identity_contract_blockers",
    "identity_rule_schema_issues",
]
