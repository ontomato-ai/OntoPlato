"""Deterministic field evidence and lightweight modeling advice."""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Iterable
from datetime import timedelta
import re
from typing import Any, Mapping, TypedDict
from uuid import uuid4

from langgraph.graph import END, START, StateGraph
from langchain_core.runnables import RunnableConfig
from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import AsyncSessionLocal
from app.log_config import get_logger
from app.models import (
    DataSource,
    DatasourceRow,
    FieldModelingAdvice,
    LLMConfig,
    OntologyAttribute,
    OntologyEntity,
    OntologyFieldMapping,
    OntologyMappingRuleNode,
    OntologyMappingRuleVersion,
    OntologyModel,
    QualityReport,
    TableSchema,
)
from app.time_utils import utc_now
from services.model_gateway import ModelGateway
from services.ai_runtime.prompt_assets import load_builtin_prompt


logger = get_logger(__name__)


TREATMENT_LABELS = {
    "direct": "直接映射",
    "transform": "转换后映射",
    "split": "拆分到多个属性",
    "merge": "与其他字段合并",
    "discarded": "明确不参与建模",
    "unmapped": "尚未映射",
    "needs_review": "需要确认",
}

_DISCARD_TYPES = {"ignore", "ignored", "drop", "discard", "discarded", "exclude", "excluded", "not_modeling"}
_TRANSFORM_TYPES = {"transform", "conversion", "normalize", "script", "llm_structuring"}
_SPLIT_TYPES = {"split", "extract"}
_MERGE_TYPES = {"merge", "combine", "concat"}


def _value(row: Any, name: str, default: Any = None) -> Any:
    if isinstance(row, dict):
        return row.get(name, default)
    return getattr(row, name, default)


def _normalized_token(value: Any) -> str:
    return str(value or "").strip().lower().replace("-", "_")


def _missing_source_identity(value: Any) -> bool:
    return value is None or str(value).strip() in {"", "0"}


def _rule_node_tokens(rule: Any) -> set[str]:
    tokens: set[str] = set()
    for node in _value(rule, "nodes", []) or []:
        for key in ("node_type", "node_subtype", "type", "subtype", "operation", "action"):
            token = _normalized_token(_value(node, key))
            if token:
                tokens.add(token)
    return tokens


def _source_field_refs(mapping: Any) -> list[dict[str, Any]]:
    raw_payload = _value(mapping, "raw_payload", {}) or {}
    if not isinstance(raw_payload, dict):
        raw_payload = {}
    values = raw_payload.get("source_fields") or raw_payload.get("input_fields") or []
    if not values and isinstance(raw_payload.get("source"), (dict, str)):
        values = [raw_payload["source"]]
    if not values:
        table_name = str(_value(mapping, "table_name", "") or "").strip()
        field_name = str(_value(mapping, "field_name", "") or "").strip()
        if field_name:
            values = [
                {
                    "datasource_id": _value(mapping, "datasource_id"),
                    "table_name": table_name,
                    "field_name": field_name,
                }
            ]
    if not isinstance(values, list):
        values = [values]

    result: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for value in values:
        datasource_id: Any = None
        table_name = ""
        field_name = ""
        label = ""
        if isinstance(value, str):
            label = value.strip()
            parts = [part.strip() for part in label.split(".") if part.strip()]
            if parts:
                field_name = parts[-1]
            if len(parts) >= 2:
                table_name = parts[-2]
        elif isinstance(value, dict):
            datasource_id = next(
                (
                    value.get(key)
                    for key in ("datasource_id", "datasourceId", "data_source_id", "dataSourceId")
                    if value.get(key) is not None
                ),
                None,
            )
            table_name = str(
                next(
                    (
                        value.get(key)
                        for key in ("table_name", "tableName", "source_table", "sourceTable", "table")
                        if value.get(key)
                    ),
                    "",
                )
            ).strip()
            field_name = str(
                next(
                    (
                        value.get(key)
                        for key in ("field_name", "fieldName", "column_name", "columnName", "field", "name")
                        if value.get(key)
                    ),
                    "",
                )
            ).strip()
            label = str(value.get("label") or value.get("display_name") or value.get("displayName") or "").strip()
            if not label:
                label = ".".join(part for part in (table_name, field_name) if part)
        if _missing_source_identity(datasource_id):
            datasource_id = _value(mapping, "datasource_id")
        if not table_name:
            table_name = str(_value(mapping, "table_name", "") or "").strip()
        if not label:
            continue
        identity = (str(datasource_id or ""), table_name.casefold(), field_name.casefold() or label.casefold())
        if identity in seen:
            continue
        seen.add(identity)
        result.append(
            {
                "datasource_id": datasource_id,
                "table_name": table_name,
                "field_name": field_name,
                "label": label,
            }
        )
    return result


def _mapping_mentions_source(
    mapping: Any,
    *,
    datasource_id: int,
    table_name: str,
    field_name: str,
) -> bool:
    expected_table = str(table_name or "").strip().casefold()
    expected_field = str(field_name or "").strip().casefold()
    for source in _source_field_refs(mapping):
        source_datasource = source.get("datasource_id")
        source_table = str(source.get("table_name") or "").strip().casefold()
        source_field = str(source.get("field_name") or "").strip().casefold()
        datasource_matches = not _missing_source_identity(source_datasource) and str(source_datasource) == str(datasource_id)
        table_matches = bool(source_table) and source_table == expected_table
        if datasource_matches and table_matches and source_field == expected_field:
            return True
    return False


def _source_field_count(mapping: Any) -> int:
    return len(_source_field_refs(mapping))


def derive_current_treatment(field_mappings: list[Any] | None, related_rule_graphs: list[Any] | None) -> dict[str, Any]:
    """Classify the current treatment from persisted facts only."""

    mappings = list(field_mappings or [])
    rules = [rule for rule in (related_rule_graphs or []) if _value(rule, "related", True) is not False]
    active: list[Any] = []
    discarded: list[Any] = []
    for mapping in mappings:
        if bool(_value(mapping, "scope_suppressed", False)):
            continue
        mapping_type = _normalized_token(_value(mapping, "mapping_type"))
        status = _normalized_token(_value(mapping, "status"))
        raw_payload = _value(mapping, "raw_payload", {}) or {}
        decision = _normalized_token(raw_payload.get("decision") if isinstance(raw_payload, dict) else "")
        if {mapping_type, status, decision} & _DISCARD_TYPES:
            discarded.append(mapping)
        else:
            active.append(mapping)

    rule_tokens: set[str] = set()
    for rule in rules:
        rule_tokens.update(_rule_node_tokens(rule))
    explicit_rule_discard = bool(rule_tokens & _DISCARD_TYPES)

    if (discarded or explicit_rule_discard) and active:
        treatment_type = "needs_review"
    elif discarded or explicit_rule_discard:
        treatment_type = "discarded"
    else:
        target_ids = {
            (_value(item, "entity_id"), _value(item, "attribute_id"), _value(item, "target_path", ""))
            for item in active
            if _value(item, "attribute_id") is not None or str(_value(item, "target_path", "")).strip()
        }
        mapping_types = {_normalized_token(_value(item, "mapping_type")) for item in active}
        has_split = len(target_ids) > 1 or bool(mapping_types & _SPLIT_TYPES) or "split" in rule_tokens
        has_merge = any(_source_field_count(item) > 1 for item in active) or bool(mapping_types & _MERGE_TYPES) or bool(rule_tokens & _MERGE_TYPES)
        has_transform = (
            bool(mapping_types & _TRANSFORM_TYPES)
            or bool(rule_tokens & _TRANSFORM_TYPES)
            or any(token in {"transform", "filter", "expression", "advanced_script"} for token in rule_tokens)
        )
        if has_split:
            treatment_type = "split"
        elif has_merge:
            treatment_type = "merge"
        elif has_transform:
            treatment_type = "transform"
        elif active:
            treatment_type = "direct"
        elif rules:
            treatment_type = "needs_review"
        else:
            treatment_type = "unmapped"

    mapping_rows = []
    for mapping in mappings:
        if bool(_value(mapping, "scope_suppressed", False)):
            continue
        mapping_rows.append(
            {
                "target_path": str(_value(mapping, "target_path", "") or "").strip(),
                "mapping_type": _normalized_token(_value(mapping, "mapping_type")) or "direct",
                "status": str(_value(mapping, "status", "") or "").strip(),
                "confidence": _value(mapping, "confidence"),
                "source_fields": _source_field_refs(mapping),
            }
        )
    rule_rows = [
        {
            "mapping_definition_id": str(_value(rule, "mapping_definition_id", "") or ""),
            "status": str(_value(rule, "status", "") or ""),
            "summary": str(_value(rule, "summary", "") or ""),
            "operations": sorted(_rule_node_tokens(rule)),
        }
        for rule in rules
    ]
    return {
        "type": treatment_type,
        "label": TREATMENT_LABELS[treatment_type],
        "mapping_count": len(mappings),
        "rule_count": len(rules),
        "mappings": mapping_rows,
        "rules": rule_rows,
    }


_EMAIL_RE = re.compile(r"(?<![\w.-])([A-Za-z0-9])([A-Za-z0-9._%+-]*)@([A-Za-z0-9.-]+\.[A-Za-z]{2,})(?![\w.-])")
_PHONE_RE = re.compile(r"(?<!\d)(1\d{2})\d{4}(\d{4})(?!\d)")


def _mask_sample_value(value: Any, max_length: int) -> str:
    text = str(value if value is not None else "").strip()
    text = _EMAIL_RE.sub(lambda match: f"{match.group(1)}***@{match.group(3)}", text)
    text = _PHONE_RE.sub(lambda match: f"{match.group(1)}****{match.group(2)}", text)
    if len(text) > max_length:
        return text[: max(0, max_length - 3)].rstrip() + "..."
    return text


def build_sample_summary(
    column: dict[str, Any] | None,
    table_schema: dict[str, Any] | Any | None,
    *,
    max_values: int = 5,
    max_value_length: int = 120,
    relax_for_long_text: bool = False,
) -> dict[str, Any]:
    """Return a bounded and masked summary of already persisted samples.

    relax_for_long_text=True 时，若样本中存在超过默认截断长度的长文本值，
    自动放宽截断上限（上限 800），让 AI 能看到文本结构而非只看到被截断的
    短前缀。仍受掩码与去重约束，不泄露全量数据。
    """

    source = dict(column or {})
    raw_values = source.get("sample_values") or source.get("samples") or source.get("typical_values") or []
    if not isinstance(raw_values, list):
        raw_values = [raw_values]
    unique_values: list[Any] = []
    seen: set[str] = set()
    for value in raw_values:
        if value is None or (isinstance(value, str) and not value.strip()):
            continue
        identity = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
        if identity in seen:
            continue
        seen.add(identity)
        unique_values.append(value)
    effective_max_length = max_value_length
    if relax_for_long_text:
        for value in unique_values:
            if isinstance(value, str) and len(value) > effective_max_length:
                effective_max_length = min(800, max(effective_max_length, len(value) + 50))
    values = [_mask_sample_value(value, effective_max_length) for value in unique_values[:max_values]]
    row_count = _value(table_schema, "row_count")
    sample_source = str(source.get("sample_source") or "column_metadata")
    sampled_row_count = source.get("sampled_row_count")
    if sampled_row_count is None:
        sampled_row_count = len(raw_values)
    from_rows = sample_source == "datasource_rows"
    description = (
        f"从接入阶段持久化的 {sampled_row_count} 行样本中展示 {len(values)} 个典型值，非全量数据统计。"
        if from_rows
        else f"展示已持久化样本中的 {len(values)} 个典型值，非全量数据统计。"
    )
    return {
        "values": values,
        "observed_count": len(unique_values),
        "displayed_count": len(values),
        "scope": {
            "mode": "persisted_sample_rows" if from_rows else "persisted_sample",
            "sampled_row_count": sampled_row_count,
            "table_row_count": row_count,
            "description": description,
        },
        "masked": True,
        "limitations": ["典型值来自接入阶段持久化样本，不代表全量分布。"],
    }


def _canonicalize(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _canonicalize(item) for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))}
    if isinstance(value, (list, tuple, set)):
        normalized = [_canonicalize(item) for item in value]
        return sorted(normalized, key=lambda item: json.dumps(item, ensure_ascii=False, sort_keys=True, default=str))
    return value


def build_evidence_fingerprint(evidence: dict[str, Any]) -> str:
    payload = json.dumps(_canonicalize(evidence), ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def build_field_evidence_fingerprint(
    evidence: dict[str, Any],
    sample_summary: dict[str, Any],
) -> str:
    """Fingerprint field facts without retaining unrestricted sample values."""

    bounded_evidence = dict(evidence or {})
    field = dict(bounded_evidence.get("field") or {})
    field.pop("sample_values", None)
    bounded_evidence["field"] = field
    bounded_evidence["sample_summary"] = sample_summary or {}
    return build_evidence_fingerprint(bounded_evidence)


def _same_text(first: Any, second: Any) -> bool:
    return str(first or "").strip().casefold() == str(second or "").strip().casefold()


def _dict_mentions_field(
    value: Any,
    *,
    datasource_id: int,
    table_name: str,
    field_name: str,
) -> bool:
    if isinstance(value, list):
        return any(
            _dict_mentions_field(
                item,
                datasource_id=datasource_id,
                table_name=table_name,
                field_name=field_name,
            )
            for item in value
        )
    if not isinstance(value, dict):
        return False
    field = next(
        (value.get(key) for key in ("fieldName", "field_name", "columnName", "column_name", "field", "name") if value.get(key)),
        None,
    )
    table = next(
        (value.get(key) for key in ("tableName", "table_name", "sourceTable", "source_table", "table") if value.get(key)),
        None,
    )
    datasource = next(
        (value.get(key) for key in ("datasourceId", "datasource_id", "dataSourceId", "data_source_id") if value.get(key) is not None),
        None,
    )
    field_matches = field is not None and _same_text(field, field_name)
    table_matches = table is None or _same_text(table, table_name)
    datasource_matches = datasource is None or str(datasource) == str(datasource_id)
    if field_matches and table_matches and datasource_matches:
        return True
    return any(
        _dict_mentions_field(
            item,
            datasource_id=datasource_id,
            table_name=table_name,
            field_name=field_name,
        )
        for item in value.values()
        if isinstance(item, (dict, list))
    )


def _issue_table_name(issue: dict[str, Any]) -> str:
    return str(
        issue.get("table_name")
        or issue.get("tableName")
        or issue.get("table")
        or issue.get("source_table")
        or ""
    ).strip()


def _issue_field_name(issue: dict[str, Any]) -> str:
    return str(
        issue.get("field_name")
        or issue.get("fieldName")
        or issue.get("column_name")
        or issue.get("columnName")
        or issue.get("column")
        or issue.get("field")
        or ""
    ).strip()


def _field_quality_issues(report: QualityReport | None, *, table_name: str, field_name: str) -> list[dict[str, Any]]:
    if report is None:
        return []
    candidates: list[Any] = list(report.issues or [])
    report_data = report.report_data if isinstance(report.report_data, dict) else {}
    for key in ("issues", "quality_issues", "field_issues"):
        values = report_data.get(key)
        if isinstance(values, list):
            candidates.extend(values)
    result: list[dict[str, Any]] = []
    for candidate in candidates:
        if not isinstance(candidate, dict):
            continue
        if not _same_text(_issue_table_name(candidate), table_name) or not _same_text(_issue_field_name(candidate), field_name):
            continue
        result.append(
            {
                "description": str(candidate.get("description") or candidate.get("issue") or candidate.get("issue_type") or "质量问题").strip(),
                "severity": str(candidate.get("severity") or "").strip(),
                "dimension": str(candidate.get("dimension") or "").strip(),
                "scan_scope": str(candidate.get("scan_scope") or candidate.get("scope") or "unknown").strip(),
                "sample_size": candidate.get("sample_size") or candidate.get("sample_count"),
                "affected_count": candidate.get("affected_count"),
                "affected_percentage": candidate.get("affected_percentage"),
                "recommendation": str(candidate.get("recommendation") or "").strip(),
            }
        )
    return result


def _column_from_schema(table_schema: TableSchema, field_name: str) -> dict[str, Any] | None:
    for column in table_schema.columns or []:
        if isinstance(column, dict) and _same_text(column.get("name") or column.get("field_name"), field_name):
            return dict(column)
    return None


def _row_field_value(row_data: Any, field_name: str) -> Any:
    if not isinstance(row_data, dict):
        return None
    if field_name in row_data:
        return row_data[field_name]
    normalized_name = str(field_name).casefold()
    for key, value in row_data.items():
        if str(key).casefold() == normalized_name:
            return value
    return None


async def _persisted_row_field_samples(
    db: AsyncSession,
    *,
    datasource_id: int,
    table_name: str,
    field_name: str,
    max_rows: int = 20,
    strategy: str = "first_n",
) -> tuple[list[Any], int]:
    """从持久化数据行读取字段样本；strategy 支持 first_n / longest_first。

    first_n 按 row_index 取前 max_rows 行；longest_first 先读取更多行再按值
    长度降序取前 max_rows，用于初始样本全是短值、但字段疑似长文本时换策略
    重抽样，避免漏掉长自由文本样本。
    """
    normalized_strategy = str(strategy or "first_n").strip().lower()
    fetch_rows = (
        max_rows
        if normalized_strategy == "first_n"
        else max(100, int(max_rows) * 5)
    )
    rows = list(
        (
            await db.execute(
                select(DatasourceRow.row_data)
                .where(
                    DatasourceRow.datasource_id == int(datasource_id),
                    func.lower(DatasourceRow.table_name) == str(table_name).lower(),
                )
                .order_by(DatasourceRow.row_index.asc(), DatasourceRow.id.asc())
                .limit(fetch_rows)
            )
        ).scalars().all()
    )
    values: list[Any] = []
    seen: set[str] = set()
    for row_data in rows:
        value = _row_field_value(row_data, field_name)
        if value is None or (isinstance(value, str) and not value.strip()):
            continue
        identity = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
        if identity in seen:
            continue
        seen.add(identity)
        values.append(value.strip() if isinstance(value, str) else value)
    if normalized_strategy == "longest_first":
        values.sort(
            key=lambda item: len(item) if isinstance(item, str) else 0,
            reverse=True,
        )
        values = values[: max(1, int(max_rows))]
    return values, len(rows)


async def collect_field_evidence(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_id: int,
    schema_name: str | None,
    table_name: str,
    field_name: str,
) -> dict[str, Any]:
    """Collect project-scoped evidence without reading full source data."""

    schema_predicate = TableSchema.schema_name.is_(None) if not str(schema_name or "").strip() else TableSchema.schema_name == str(schema_name).strip()
    row = (
        await db.execute(
            select(DataSource, TableSchema)
            .join(TableSchema, TableSchema.data_source_id == DataSource.id)
            .where(
                DataSource.id == int(datasource_id),
                DataSource.project_id == int(project_id),
                TableSchema.table_name == str(table_name),
                schema_predicate,
            )
        )
    ).first()
    if row is None:
        raise LookupError("未找到当前项目中的数据源字段")
    datasource, table_schema = row
    column = _column_from_schema(table_schema, field_name)
    if column is None:
        raise LookupError("未找到当前表中的字段")
    persisted_samples = column.get("sample_values") or column.get("samples") or []
    sample_source = "column_metadata"
    sampled_row_count = len(persisted_samples) if isinstance(persisted_samples, list) else int(bool(persisted_samples))
    if not persisted_samples:
        persisted_samples, sampled_row_count = await _persisted_row_field_samples(
            db,
            datasource_id=int(datasource_id),
            table_name=table_name,
            field_name=field_name,
        )
        if sampled_row_count:
            sample_source = "datasource_rows"
    else:
        # F：初始样本全是短值时，换 longest_first 策略重抽样补充长文本样本，
        # 避免 AI 语义阶段只看到短前缀、漏判长自由文本。
        has_long_sample = any(
            isinstance(value, str) and len(value) > 255
            for value in (persisted_samples if isinstance(persisted_samples, list) else [])
        )
        if not has_long_sample:
            longest_samples, _ = await _persisted_row_field_samples(
                db,
                datasource_id=int(datasource_id),
                table_name=table_name,
                field_name=field_name,
                max_rows=5,
                strategy="longest_first",
            )
            if longest_samples:
                existing = list(persisted_samples) if isinstance(persisted_samples, list) else []
                for value in longest_samples:
                    if value not in existing:
                        existing.append(value)
                persisted_samples = existing
                sample_source = "datasource_rows"

    mapping_rows = (
        await db.execute(
            select(OntologyFieldMapping, OntologyEntity, OntologyAttribute)
            .outerjoin(OntologyEntity, OntologyEntity.id == OntologyFieldMapping.entity_id)
            .outerjoin(OntologyAttribute, OntologyAttribute.id == OntologyFieldMapping.attribute_id)
            .where(
                OntologyFieldMapping.project_id == int(project_id),
                or_(
                    and_(
                        OntologyFieldMapping.datasource_id == int(datasource_id),
                        func.lower(OntologyFieldMapping.table_name) == str(table_name).lower(),
                    ),
                    func.lower(OntologyFieldMapping.mapping_type).in_(sorted(_MERGE_TYPES)),
                ),
            )
            .order_by(OntologyFieldMapping.id.asc())
        )
    ).all()
    mappings: list[dict[str, Any]] = []
    ontology_ids: set[int] = set()
    for mapping, entity, attribute in mapping_rows:
        if not _mapping_mentions_source(
            mapping,
            datasource_id=int(datasource_id),
            table_name=table_name,
            field_name=field_name,
        ):
            continue
        if mapping.ontology_id:
            ontology_ids.add(int(mapping.ontology_id))
        target_parts = [
            str(getattr(entity, "name_zh", "") or getattr(entity, "name_en", "") or "").strip(),
            str(getattr(attribute, "name_zh", "") or getattr(attribute, "name_en", "") or "").strip(),
        ]
        mappings.append(
            {
                "id": mapping.id,
                "ontology_id": mapping.ontology_id,
                "entity_id": mapping.entity_id,
                "attribute_id": mapping.attribute_id,
                "target_path": ".".join(part for part in target_parts if part),
                "mapping_type": mapping.mapping_type,
                "confidence": mapping.confidence,
                "evidence_refs": mapping.evidence_refs or [],
                "status": mapping.status,
                "raw_payload": mapping.raw_payload or {},
                "updated_at": mapping.updated_at.isoformat() if mapping.updated_at else None,
            }
        )

    version_stmt = (
        select(OntologyMappingRuleVersion)
        .where(OntologyMappingRuleVersion.project_id == int(project_id))
        .order_by(
            OntologyMappingRuleVersion.mapping_definition_id.asc(),
            OntologyMappingRuleVersion.version_no.desc(),
            OntologyMappingRuleVersion.id.desc(),
        )
    )
    if ontology_ids:
        version_stmt = version_stmt.where(OntologyMappingRuleVersion.ontology_id.in_(sorted(ontology_ids)))
    versions = list((await db.execute(version_stmt)).scalars().all())
    latest_versions: dict[str, OntologyMappingRuleVersion] = {}
    for version in versions:
        latest_versions.setdefault(version.mapping_definition_id, version)
    version_ids = [version.id for version in latest_versions.values()]
    nodes_by_version: dict[int, list[OntologyMappingRuleNode]] = {version_id: [] for version_id in version_ids}
    if version_ids:
        nodes = list(
            (
                await db.execute(
                    select(OntologyMappingRuleNode)
                    .where(OntologyMappingRuleNode.rule_version_id.in_(version_ids))
                    .order_by(OntologyMappingRuleNode.rule_version_id.asc(), OntologyMappingRuleNode.order_index.asc(), OntologyMappingRuleNode.id.asc())
                )
            ).scalars().all()
        )
        for node in nodes:
            nodes_by_version.setdefault(node.rule_version_id, []).append(node)
    rules: list[dict[str, Any]] = []
    for version in latest_versions.values():
        rule_nodes = nodes_by_version.get(version.id, [])
        related = any(
            _dict_mentions_field(
                node.source_ref or {},
                datasource_id=int(datasource_id),
                table_name=table_name,
                field_name=field_name,
            )
            for node in rule_nodes
        ) or _dict_mentions_field(
            version.ir_snapshot or {},
            datasource_id=int(datasource_id),
            table_name=table_name,
            field_name=field_name,
        )
        if not related:
            continue
        rules.append(
            {
                "id": version.id,
                "mapping_definition_id": version.mapping_definition_id,
                "version_no": version.version_no,
                "status": version.status,
                "summary": version.summary or "",
                "mapping_type": version.mapping_type,
                "validation_summary": version.validation_summary or {},
                "updated_at": version.updated_at.isoformat() if version.updated_at else None,
                "related": True,
                "nodes": [
                    {
                        "node_key": node.node_key,
                        "node_type": node.node_type,
                        "node_subtype": node.node_subtype,
                        "title": node.title,
                        "description": node.description,
                        "source_ref": node.source_ref or {},
                        "target_ref": node.target_ref or {},
                        "params": node.params or {},
                        "enabled": node.enabled,
                    }
                    for node in rule_nodes
                ],
            }
        )

    quality_report = (
        await db.execute(
            select(QualityReport)
            .where(
                QualityReport.project_id == int(project_id),
                or_(QualityReport.datasource_id == int(datasource_id), QualityReport.datasource_id.is_(None)),
            )
            .order_by(QualityReport.completed_at.desc().nullslast(), QualityReport.created_at.desc(), QualityReport.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    configured_models = list(
        (
            await db.execute(
                select(LLMConfig)
                .where(LLMConfig.scene.in_(["lightweight", "default"]), LLMConfig.is_active.is_(True))
                .order_by(LLMConfig.priority.asc(), LLMConfig.id.asc())
            )
        ).scalars().all()
    )
    model_config = next((item for item in configured_models if item.scene == "lightweight"), None)
    model_config = model_config or next((item for item in configured_models if item.scene == "default"), None)
    latest_ontology = (
        await db.execute(
            select(OntologyModel)
            .where(OntologyModel.project_id == int(project_id))
            .order_by(OntologyModel.updated_at.desc(), OntologyModel.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    display_name = str(column.get("display_name") or column.get("comment") or column.get("label") or field_name).strip()
    return {
        "locator": {
            "project_id": int(project_id),
            "datasource_id": int(datasource_id),
            "schema_name": table_schema.schema_name,
            "table_name": table_schema.table_name,
            "field_name": str(column.get("name") or field_name),
        },
        "field": {
            "table_schema_id": table_schema.id,
            "datasource_name": datasource.name,
            "table_comment": table_schema.table_comment,
            "name": str(column.get("name") or field_name),
            "display_name": display_name,
            "comment": str(column.get("comment") or "").strip(),
            "data_type": str(column.get("type") or column.get("data_type") or "").strip(),
            "nullable": column.get("nullable"),
            "null_rate": column.get("null_rate"),
            "unique_rate": column.get("unique_rate"),
            "enum_summary": column.get("enum_summary") or column.get("enum_values"),
            "sample_values": persisted_samples,
            "sample_source": sample_source,
            "sampled_row_count": sampled_row_count,
            "row_count": table_schema.row_count,
            "schema_updated_at": table_schema.updated_at.isoformat() if table_schema.updated_at else None,
        },
        "mappings": mappings,
        "rules": rules,
        "quality_issues": _field_quality_issues(quality_report, table_name=table_name, field_name=field_name),
        "quality_report": {
            "id": quality_report.id if quality_report else None,
            "completed_at": quality_report.completed_at.isoformat() if quality_report and quality_report.completed_at else None,
        },
        "ontology": {
            "id": latest_ontology.id if latest_ontology else None,
            "version": latest_ontology.version if latest_ontology else None,
            "updated_at": latest_ontology.updated_at.isoformat() if latest_ontology and latest_ontology.updated_at else None,
        },
        "model_config": {
            "id": model_config.id if model_config else None,
            "scene": model_config.scene if model_config else None,
            "model_name": model_config.model_name if model_config else None,
            "updated_at": model_config.updated_at.isoformat() if model_config and model_config.updated_at else None,
            "reasoning_effort": (model_config.config or {}).get("reasoning_effort") if model_config and isinstance(model_config.config, dict) else None,
        },
    }


_ALLOWED_RECOMMENDATIONS = {
    "keep_direct",
    "transform",
    "split",
    "merge",
    "discard",
    "llm_structuring",
    "needs_review",
}


def _clean_text(value: Any, limit: int) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()[:limit]


def _clean_text_list(value: Any, *, limit: int = 5, item_limit: int = 300) -> list[str]:
    if not isinstance(value, list):
        return []
    result: list[str] = []
    for item in value:
        text = _clean_text(item, item_limit)
        if text and text not in result:
            result.append(text)
        if len(result) >= limit:
            break
    return result


def _normalize_output_field(value: Any) -> dict[str, str] | None:
    if not isinstance(value, dict):
        return None
    raw_name = str(value.get("name") or "").strip()
    name = re.sub(r"[^A-Za-z0-9_]", "_", raw_name).strip("_").lower()
    name = re.sub(r"_+", "_", name)[:80]
    display_name = _clean_text(value.get("display_name"), 100)
    description = _clean_text(value.get("description"), 300)
    if not name or not display_name or not description:
        return None
    return {
        "name": name,
        "display_name": display_name,
        "data_type": _clean_text(value.get("data_type") or "string", 40) or "string",
        "description": description,
    }


def normalize_field_modeling_advice(
    payload: dict[str, Any] | None,
    *,
    current_treatment: dict[str, Any],
) -> dict[str, Any]:
    source = dict(payload or {})
    recommendation = _normalized_token(source.get("recommendation"))
    if recommendation not in _ALLOWED_RECOMMENDATIONS:
        recommendation = "needs_review"
    structuring = source.get("llm_structuring") if isinstance(source.get("llm_structuring"), dict) else {}
    output_fields = []
    for item in structuring.get("output_fields") or []:
        normalized = _normalize_output_field(item)
        if normalized and normalized["name"] not in {field["name"] for field in output_fields}:
            output_fields.append(normalized)
        if len(output_fields) >= 8:
            break
    recommended = bool(structuring.get("recommended")) or recommendation == "llm_structuring"
    return {
        "recommendation": recommendation,
        "summary": _clean_text(source.get("summary"), 500) or "当前依据不足，建议人工确认字段处理方式。",
        "reasons": _clean_text_list(source.get("reasons"), limit=6),
        "llm_structuring": {
            "recommended": recommended,
            "preserve_source": bool(structuring.get("preserve_source", True)),
            "output_fields": output_fields,
        },
        "risks": _clean_text_list(source.get("risks"), limit=5),
        "next_action": _clean_text(source.get("next_action"), 500) or "进入规则画布确认处理方式并运行样例试跑。",
        "evidence_limitations": _clean_text_list(source.get("evidence_limitations"), limit=5),
    }


def _json_object_from_text(text: Any) -> dict[str, Any]:
    raw = str(text or "").strip()
    raw = re.sub(r"^```(?:json)?\s*", "", raw, flags=re.I)
    raw = re.sub(r"\s*```$", "", raw)
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", raw, flags=re.S)
        value = json.loads(match.group(0)) if match else {}
    return value if isinstance(value, dict) else {}


def _prompt_text() -> str:
    return str(load_builtin_prompt("field_modeling_advice.generate_advice")["system_prompt"])


def _model_metadata(raw: Any) -> dict[str, Any]:
    result: dict[str, Any] = {}
    audit = getattr(raw, "model_audit", None)
    if isinstance(audit, dict):
        result.update(audit)
    for source, target in (("model", "model"), ("model_name", "model"), ("provider", "provider"), ("config_id", "config_id")):
        value = getattr(raw, source, None)
        if value is not None and target not in result:
            result[target] = value
    return result


def _advice_record_payload(record: FieldModelingAdvice, *, cache_hit: bool) -> dict[str, Any]:
    return {
        "id": record.id,
        "project_id": record.project_id,
        "datasource_id": record.datasource_id,
        "schema_name": record.schema_name,
        "table_name": record.table_name,
        "field_name": record.field_name,
        "status": record.status,
        "current_treatment": record.current_treatment or {},
        "sample_summary": record.sample_summary or {},
        "advice": record.advice or {},
        "evidence_summary": record.evidence_summary or {},
        "model_metadata": record.model_metadata or {},
        "error_message": record.error_message,
        "evidence_fingerprint": record.evidence_fingerprint,
        "generated_at": record.generated_at.isoformat() if record.generated_at else None,
        "cache_hit": cache_hit,
    }


class FieldAdviceGraphState(TypedDict, total=False):
    # db（AsyncSession）不可序列化，不能放进 LangGraph state（checkpoint 会用
    # msgpack 序列化 state，AsyncSession 会报「not msgpack serializable」）；
    # 改为经 RunnableConfig.configurable.db 传给节点。
    locator: dict[str, Any]
    evidence: dict[str, Any]
    current_treatment: dict[str, Any]
    sample_summary: dict[str, Any]
    evidence_fingerprint: str
    generation_token: str
    record_id: int
    llm_payload: dict[str, Any]
    model_metadata: dict[str, Any]
    result: dict[str, Any]


def _db_from_config(config: RunnableConfig) -> AsyncSession:
    db = (config or {}).get("configurable", {}).get("db")
    if db is None:
        raise RuntimeError("FieldModelingAdvice 子图缺少 db 会话")
    return db


async def _node_collect_field_evidence(
    state: FieldAdviceGraphState,
    config: RunnableConfig,
) -> dict[str, Any]:
    if state.get("evidence"):
        return {}
    db = _db_from_config(config)
    return {"evidence": await collect_field_evidence(db, **state["locator"])}


async def _node_derive_deterministic_treatment(state: FieldAdviceGraphState) -> dict[str, Any]:
    evidence = state.get("evidence") or {}
    field = evidence.get("field") if isinstance(evidence.get("field"), dict) else {}
    treatment = derive_current_treatment(evidence.get("mappings") or [], evidence.get("rules") or [])
    sample_summary = build_sample_summary(
        field,
        {"row_count": field.get("row_count")},
        relax_for_long_text=True,
    )
    return {
        "current_treatment": treatment,
        "sample_summary": sample_summary,
        "evidence_fingerprint": build_field_evidence_fingerprint(evidence, sample_summary),
    }


async def _node_generate_with_lightweight_ai(
    state: FieldAdviceGraphState,
    config: RunnableConfig,
) -> dict[str, Any]:
    evidence = dict(state.get("evidence") or {})
    field = evidence.get("field") if isinstance(evidence.get("field"), dict) else {}
    safe_evidence = {
        "locator": evidence.get("locator"),
        "field": {key: value for key, value in field.items() if key != "sample_values"},
        "current_treatment": state.get("current_treatment") or {},
        "sample_summary": state.get("sample_summary") or {},
        "mappings": evidence.get("mappings") or [],
        "rules": evidence.get("rules") or [],
        "quality_issues": evidence.get("quality_issues") or [],
    }
    db = _db_from_config(config)
    response = await ModelGateway(db).invoke_text(
        system_prompt=_prompt_text(),
        user_prompt=json.dumps(safe_evidence, ensure_ascii=False, default=str),
        model_scene="lightweight",
        max_tokens=1200,
        temperature=0.1,
        metadata={
            "task": "field_modeling_advice",
            "graph": "FieldModelingAdviceSubgraph",
            "project_id": state["locator"]["project_id"],
            "datasource_id": state["locator"]["datasource_id"],
            "table_name": state["locator"]["table_name"],
            "field_name": state["locator"]["field_name"],
            "evidence_fingerprint": state.get("evidence_fingerprint"),
        },
        response_format={"type": "json_object"},
    )
    return {
        "llm_payload": _json_object_from_text(response.content),
        "model_metadata": _model_metadata(getattr(response, "raw", None)),
    }


async def _auto_correct_column_type_to_text(
    db: AsyncSession,
    *,
    locator: dict[str, Any],
) -> dict[str, Any] | None:
    """B5：AI 建议文本结构化时，尽力把文件源列类型修正为 text。

    只对文件型数据源生效；列已是 text、找不到表/列或值域校验不通过时跳过，
    不抛出异常（不阻断字段建模建议持久化）。修正成功后经
    update_file_table_column_type 的级联同步本体属性与字段映射。
    """
    from services.field_type_contract import canonical_governance_type
    from services.file_table_curation import (
        find_file_table_schema,
        load_curatable_datasource,
        update_file_table_column_type,
    )

    try:
        datasource_id = int(locator.get("datasource_id") or 0)
        table_name = str(locator.get("table_name") or "").strip()
        field_name = str(locator.get("field_name") or "").strip()
        project_id = int(locator.get("project_id") or 0)
        if not (project_id and datasource_id and table_name and field_name):
            return None
        datasource = await load_curatable_datasource(
            db,
            project_id=project_id,
            datasource_id=datasource_id,
            allowed_types={"excel", "csv", "json", "parquet", "tsv", "sql", "staging"},
        )
        schema = await find_file_table_schema(
            db, datasource=datasource, table_name=table_name
        )
        if schema is None:
            return None
        columns = [
            dict(column)
            for column in (schema.columns or [])
            if isinstance(column, dict)
        ]
        column = next(
            (
                item
                for item in columns
                if str(item.get("name") or item.get("field_name") or "")
                .strip()
                .casefold()
                == field_name.casefold()
            ),
            None,
        )
        if column is None:
            return None
        current_type = str(column.get("type") or column.get("data_type") or "").strip()
        if canonical_governance_type(current_type) == "text":
            return None
        result = await update_file_table_column_type(
            db,
            datasource=datasource,
            schema=schema,
            column_name=field_name,
            family="text",
            reason="字段建模建议识别为文本结构化（llm_structuring），自动修正为 text",
            evidence=["字段建模建议 recommendation=llm_structuring"],
        )
        return {
            "corrected_from": current_type,
            "corrected_to": str(result.get("data_type") or ""),
            "cascade": result.get("cascade") or {},
        }
    except Exception as exc:  # pragma: no cover - 尽力而为，失败不阻断建议
        logger.warning(
            "[FieldModelingAdvice] auto type correction skipped for %s.%s: %s",
            locator.get("table_name"),
            locator.get("field_name"),
            exc,
        )
        return None


async def _node_validate_and_persist(
    state: FieldAdviceGraphState,
    config: RunnableConfig,
) -> dict[str, Any]:
    db = _db_from_config(config)
    record = await db.get(FieldModelingAdvice, int(state["record_id"]))
    if record is None or record.generation_token != state.get("generation_token"):
        return {"result": {"status": "stale", "cache_hit": False}}
    advice = normalize_field_modeling_advice(
        state.get("llm_payload") or {},
        current_treatment=state.get("current_treatment") or {},
    )
    evidence = state.get("evidence") or {}
    # B5：AI 建议文本结构化时，尽力把列类型自动修正为 text（值域校验不过或
    # 已是 text 时跳过，不阻断建议持久化）。
    type_correction = None
    if (
        str(advice.get("recommendation") or "") == "llm_structuring"
        and bool((advice.get("llm_structuring") or {}).get("recommended"))
    ):
        type_correction = await _auto_correct_column_type_to_text(
            db,
            locator=evidence.get("locator") or {},
        )
    record.status = "ready"
    record.current_treatment = state.get("current_treatment") or {}
    record.sample_summary = state.get("sample_summary") or {}
    record.advice = advice
    evidence_summary = {
        "mapping_count": len(evidence.get("mappings") or []),
        "rule_count": len(evidence.get("rules") or []),
        "quality_issue_count": len(evidence.get("quality_issues") or []),
        "sample_scope": (state.get("sample_summary") or {}).get("scope") or {},
    }
    if type_correction:
        evidence_summary["type_correction"] = type_correction
    record.evidence_summary = evidence_summary
    record.model_metadata = {
        **(evidence.get("model_config") or {}),
        **(state.get("model_metadata") or {}),
    }
    record.evidence_fingerprint = state.get("evidence_fingerprint") or ""
    record.generated_at = utc_now()
    record.lease_expires_at = None
    record.error_message = None
    await db.commit()
    await db.refresh(record)
    return {"result": _advice_record_payload(record, cache_hit=False)}


def build_field_modeling_advice_subgraph():
    graph = StateGraph(FieldAdviceGraphState)
    graph.add_node("collect_field_evidence", _node_collect_field_evidence)
    graph.add_node("derive_deterministic_treatment", _node_derive_deterministic_treatment)
    graph.add_node("generate_with_lightweight_ai", _node_generate_with_lightweight_ai)
    graph.add_node("validate_and_persist", _node_validate_and_persist)
    graph.add_edge(START, "collect_field_evidence")
    graph.add_edge("collect_field_evidence", "derive_deterministic_treatment")
    graph.add_edge("derive_deterministic_treatment", "generate_with_lightweight_ai")
    graph.add_edge("generate_with_lightweight_ai", "validate_and_persist")
    graph.add_edge("validate_and_persist", END)
    return graph.compile()


async def _find_advice_record(db: AsyncSession, locator: dict[str, Any]) -> FieldModelingAdvice | None:
    return (
        await db.execute(
            select(FieldModelingAdvice).where(
                FieldModelingAdvice.project_id == locator["project_id"],
                FieldModelingAdvice.datasource_id == locator["datasource_id"],
                FieldModelingAdvice.schema_name_key == str(locator.get("schema_name") or ""),
                FieldModelingAdvice.table_name == locator["table_name"],
                FieldModelingAdvice.field_name == locator["field_name"],
            )
        )
    ).scalar_one_or_none()


async def get_field_modeling_advice(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_id: int,
    schema_name: str | None,
    table_name: str,
    field_name: str,
) -> dict[str, Any] | None:
    locator = {
        "project_id": int(project_id),
        "datasource_id": int(datasource_id),
        "schema_name": str(schema_name).strip() if schema_name else None,
        "table_name": str(table_name).strip(),
        "field_name": str(field_name).strip(),
    }
    record = await _find_advice_record(db, locator)
    return _advice_record_payload(record, cache_hit=True) if record else None


async def prepare_field_modeling_advice_generation(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_id: int,
    schema_name: str | None,
    table_name: str,
    field_name: str,
    force: bool = False,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    locator = {
        "project_id": int(project_id),
        "datasource_id": int(datasource_id),
        "schema_name": str(schema_name).strip() if schema_name else None,
        "table_name": str(table_name).strip(),
        "field_name": str(field_name).strip(),
    }
    evidence = await collect_field_evidence(db, **locator)
    treatment = derive_current_treatment(evidence.get("mappings") or [], evidence.get("rules") or [])
    field = evidence.get("field") if isinstance(evidence.get("field"), dict) else {}
    sample_summary = build_sample_summary(
        field,
        {"row_count": field.get("row_count")},
        relax_for_long_text=True,
    )
    fingerprint = build_field_evidence_fingerprint(evidence, sample_summary)
    record = await _find_advice_record(db, locator)
    now = utc_now()
    if record and not force and record.status == "ready" and record.evidence_fingerprint == fingerprint:
        return _advice_record_payload(record, cache_hit=True), None
    if (
        record
        and not force
        and record.status == "generating"
        and record.evidence_fingerprint == fingerprint
        and record.lease_expires_at
        and record.lease_expires_at > now
    ):
        return _advice_record_payload(record, cache_hit=True), None

    generation_token = uuid4().hex
    if record is None:
        record = FieldModelingAdvice(
            project_id=locator["project_id"],
            datasource_id=locator["datasource_id"],
            table_schema_id=int(field["table_schema_id"]),
            ontology_id=(evidence.get("ontology") or {}).get("id"),
            schema_name=locator.get("schema_name"),
            schema_name_key=str(locator.get("schema_name") or ""),
            table_name=locator["table_name"],
            field_name=locator["field_name"],
        )
        db.add(record)
    record.status = "generating"
    record.current_treatment = treatment
    record.sample_summary = sample_summary
    record.evidence_fingerprint = fingerprint
    record.generation_token = generation_token
    record.lease_expires_at = now + timedelta(minutes=3)
    record.error_message = None
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        existing = await _find_advice_record(db, locator)
        if existing is not None:
            return _advice_record_payload(existing, cache_hit=True), None
        raise
    await db.refresh(record)

    if not (evidence.get("model_config") or {}).get("id"):
        record.status = "unavailable"
        record.lease_expires_at = None
        record.error_message = "系统尚未配置可用的通用大模型，暂时无法生成字段处理建议。"
        await db.commit()
        await db.refresh(record)
        return _advice_record_payload(record, cache_hit=False), None
    job = {
        "locator": locator,
        "evidence": evidence,
        "current_treatment": treatment,
        "sample_summary": sample_summary,
        "evidence_fingerprint": fingerprint,
        "generation_token": generation_token,
        "record_id": record.id,
    }
    return _advice_record_payload(record, cache_hit=False), job


async def _execute_field_modeling_advice_generation(
    db: AsyncSession,
    job: dict[str, Any],
) -> dict[str, Any]:
    locator = job["locator"]
    record_id = int(job["record_id"])
    generation_token = str(job["generation_token"])
    try:
        result = await build_field_modeling_advice_subgraph().ainvoke(
            {
                "locator": locator,
                "evidence": job.get("evidence") or {},
                "current_treatment": job.get("current_treatment") or {},
                "sample_summary": job.get("sample_summary") or {},
                "evidence_fingerprint": job.get("evidence_fingerprint") or "",
                "generation_token": generation_token,
                "record_id": record_id,
            },
            config={"configurable": {"db": db}},
        )
        if result.get("result"):
            return result["result"]
        record = await db.get(FieldModelingAdvice, record_id)
        return _advice_record_payload(record, cache_hit=False) if record else {"status": "stale", "cache_hit": False}
    except Exception as exc:
        logger.warning(
            "[FieldModelingAdvice] generation failed for %s.%s: %s",
            locator.get("table_name"),
            locator.get("field_name"),
            exc,
        )
        await db.rollback()
        failed = await db.get(FieldModelingAdvice, record_id)
        if failed and failed.generation_token == generation_token:
            failed.status = "failed"
            failed.lease_expires_at = None
            failed.error_message = "字段建议生成失败，请稍后重新分析。"
            await db.commit()
            await db.refresh(failed)
            return _advice_record_payload(failed, cache_hit=False)
        raise


async def run_field_modeling_advice_generation(job: dict[str, Any]) -> None:
    """Run a prepared job after the request has returned."""

    async with AsyncSessionLocal() as db:
        await _execute_field_modeling_advice_generation(db, job)


async def get_or_generate_field_modeling_advice(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_id: int,
    schema_name: str | None,
    table_name: str,
    field_name: str,
    force: bool = False,
) -> dict[str, Any]:
    """Synchronous service entry kept for internal callers and focused tests."""

    prepared, job = await prepare_field_modeling_advice_generation(
        db,
        project_id=project_id,
        datasource_id=datasource_id,
        schema_name=schema_name,
        table_name=table_name,
        field_name=field_name,
        force=force,
    )
    if job is None:
        return prepared
    return await _execute_field_modeling_advice_generation(db, job)


async def schedule_field_modeling_advice_for_unmapped_attributes(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int,
) -> int:
    """B3：本体建模提交后，对 unmapped 属性自动触发字段建模建议。

    收集当前本体中 mapping_status 为 unmapped 且未禁用的属性，按
    source_field_refs 定位文件源字段，异步调度字段建模建议（不等待结果，
    失败不阻断建模提交）。返回成功调度的字段数。
    """
    attr_rows = (
        await db.execute(
            select(OntologyAttribute)
            .join(OntologyEntity, OntologyEntity.id == OntologyAttribute.entity_id)
            .where(
                OntologyEntity.project_id == int(project_id),
                OntologyEntity.ontology_id == int(ontology_id),
                func.lower(
                    func.coalesce(OntologyAttribute.mapping_status, "unmapped")
                )
                == "unmapped",
                OntologyAttribute.enabled.is_(True),
            )
            .order_by(OntologyAttribute.id.asc())
        )
    ).scalars().all()

    scheduled = 0
    for attr in attr_rows:
        refs = attr.source_field_refs
        if not isinstance(refs, dict):
            continue
        fields = refs.get("fields")
        if not isinstance(fields, list):
            continue
        for field in fields:
            if not isinstance(field, dict):
                continue
            datasource_id = int(field.get("datasource_id") or 0)
            table_name = str(field.get("table_name") or "").strip()
            field_name = str(field.get("field_name") or "").strip()
            if not (datasource_id and table_name and field_name):
                continue
            try:
                _prepared, job = await prepare_field_modeling_advice_generation(
                    db,
                    project_id=int(project_id),
                    datasource_id=datasource_id,
                    schema_name=None,
                    table_name=table_name,
                    field_name=field_name,
                )
            except Exception as exc:  # pragma: no cover - 单字段失败不阻断
                logger.warning(
                    "[FieldModelingAdvice] schedule skip for %s.%s: %s",
                    table_name,
                    field_name,
                    exc,
                )
                continue
            if job is None:
                continue
            asyncio.create_task(run_field_modeling_advice_generation(job))
            scheduled += 1
    return scheduled


LONG_TEXT_OVER_255_RATIO_THRESHOLD = 0.8

# 来源 DDL/结构识别声明为长文本的物理类型：与 `services/modeling_prescan._is_long_text`
# 同一口径（预扫能识别出 A_LONG_TEXT_COLUMN 的列，这里也必须给出文本结构化候选）。
# 典型漏掉场景（2026-10-19 真机）：中文自由文本平均只有几十~两百字，`over_255_ratio`
# 接近 0，但列本身是 MySQL `text` / Excel 推断 text —— 只按 255 字符阈值会完全没有线索。
DECLARED_LONG_TEXT_TYPES = frozenset({"text", "longtext", "mediumtext", "tinytext", "clob", "ntext"})
DECLARED_LONG_TEXT_MAX_LENGTH = 2000
# 候选里内联的样本片段长度：只要让模型看出「这是自由文本、长这样」，不复制全文
# （长文本列的原始取值可达数千字符，直接内联会让读结构结果膨胀数倍）。
LONG_TEXT_CANDIDATE_SAMPLE_CHARS = 160


def long_text_candidates_from_schema_rows(
    schema_rows: Iterable[Any],
    *,
    max_candidates: int = 20,
    max_sample_chars: int = LONG_TEXT_CANDIDATE_SAMPLE_CHARS,
) -> list[dict[str, Any]]:
    """已加载的 TableSchema 行 → 长文本结构化候选（纯函数，不查库）。

    读表结构路径已经把整张表的列（含 `type_evidence` 值域画像）读进内存，这里直接复用，
    避免为了「哪些列是长文本」再回表查询——读结构是模型热路径，不能加 N+1 查询。
    只返回确定性依据成立的列（recommended_type=text 且 90% 以上取值超 255 字符）。

    样本值必须截断：长文本列的原始样本本身就有上千字符，直接内联会让读结构结果
    膨胀数倍（实测单表 +3.6KB），而模型只需要看到「这是自由文本、长这样」。
    """
    candidates: list[dict[str, Any]] = []
    for row in schema_rows or []:
        if len(candidates) >= max_candidates:
            break
        datasource_id = getattr(row, "data_source_id", None)
        for ref in long_text_field_refs_from_schema(row):
            item = dict(ref)
            if datasource_id is not None:
                item["datasource_id"] = int(datasource_id)
            item["sample_values"] = [
                str(value)[:max_sample_chars]
                for value in list(item.get("sample_values") or [])[:2]
                if str(value or "").strip()
            ]
            candidates.append(item)
            if len(candidates) >= max_candidates:
                break
    return candidates


def long_text_field_refs_from_schema(table_schema: TableSchema) -> list[dict[str, Any]]:
    """从持久化 Schema 识别「长自由文本」源字段（用于文本结构化候选）。

    判定依赖双重依据（全量值域 + Agent 语义）里的确定性事实：
    recommended_type=text 且 over_255_ratio 达到阈值（绝大多数值都超 255 字符，
    即长自由文本）。这只是「结构化候选」提示，不是结构化决策——最终 use/defer/reject
    仍由 Agent 基于样本、业务问题和同步目标判断，符合 SKILL 的 LLM 结构化门禁。
    """
    def _declared_base_type(column: dict[str, Any]) -> str:
        raw = str(column.get("type") or column.get("data_type") or "").strip().lower()
        return raw.split("(", 1)[0].strip()

    def _declared_is_long_text(column: dict[str, Any]) -> bool:
        if _declared_base_type(column) in DECLARED_LONG_TEXT_TYPES:
            return True
        try:
            return int(column.get("max_length") or 0) >= DECLARED_LONG_TEXT_MAX_LENGTH
        except (TypeError, ValueError):
            return False

    def _profile_sample_values(column: dict[str, Any]) -> list[Any]:
        profile = column.get("value_profile")
        if not isinstance(profile, Mapping):
            return []
        values: list[Any] = []
        rows = profile.get("top_values")
        for row in rows if isinstance(rows, list) else []:
            value = row.get("value") if isinstance(row, Mapping) else row
            if value is not None and str(value).strip():
                values.append(value)
        enum = profile.get("enum")
        if isinstance(enum, Mapping):
            for value in enum.get("values") or []:
                if value is not None and str(value).strip():
                    values.append(value)
        return values

    refs: list[dict[str, Any]] = []
    for column in table_schema.columns or []:
        if not isinstance(column, dict):
            continue
        evidence = column.get("type_evidence")
        evidence = evidence if isinstance(evidence, dict) else {}
        try:
            over_255_ratio = float(evidence.get("over_255_ratio") or 0)
        except (TypeError, ValueError):
            over_255_ratio = 0.0
        evidence_is_text = (
            str(evidence.get("recommended_type") or "").strip().lower() == "text"
        )
        evidence_long = (
            evidence_is_text and over_255_ratio >= LONG_TEXT_OVER_255_RATIO_THRESHOLD
        )
        # 声明类型是长文本，但值域 255 字符占比低（中文自由文本常态）：
        # 仍然给「文本结构化候选」线索，与预扫 A_LONG_TEXT_COLUMN 同口径。
        declared_long = _declared_is_long_text(column)
        if not (evidence_long or declared_long):
            continue
        field_name = str(
            column.get("name")
            or column.get("field_name")
            or column.get("column_name")
            or ""
        ).strip()
        if not field_name:
            continue
        samples = list(evidence.get("sample_values") or [])
        if not samples:
            samples = _profile_sample_values(column)
        refs.append(
            {
                "table_schema_id": table_schema.id,
                "table_name": str(table_schema.table_name or "").strip(),
                "field_name": field_name,
                "declared_type": str(column.get("type") or column.get("data_type") or "").strip(),
                "basis": (
                    "declared_long_text_type"
                    if declared_long and not evidence_long
                    else "value_domain_over_255"
                ),
                "over_255_ratio": over_255_ratio,
                "avg_length": evidence.get("avg_length"),
                "sample_values": samples,
            }
        )
    return refs


async def schedule_field_modeling_advice_for_long_text_fields(
    *,
    project_id: int,
    datasource_id: int,
) -> int:
    """对「长自由文本」源字段调度字段建模建议（异步、尽力而为）。

    与 ``schedule_field_modeling_advice_for_unmapped_attributes`` 互补：后者只覆盖
    本体 unmapped 属性，而「对话原文」这类已 direct 映射到原文属性的长文本源字段
    在这里按源字段维度被识别，从而生成 llm_structuring 推荐信号。

    使用独立会话（``AsyncSessionLocal``）：本函数是 fire-and-forget 后台任务，
    不能复用调用方（工具）的会话——工具返回后该会话可能已关闭/处于 prepared 状态，
    复用会抛 ``InvalidRequestError: session is in 'prepared' state``。
    """
    async with AsyncSessionLocal() as db:
        return await _schedule_long_text_advice_with_session(
            db,
            project_id=int(project_id),
            datasource_id=int(datasource_id),
        )


async def _schedule_long_text_advice_with_session(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_id: int,
) -> int:
    schemas = (
        (
            await db.execute(
                select(TableSchema).where(
                    TableSchema.data_source_id == int(datasource_id),
                )
            )
        )
        .scalars()
        .all()
    )
    scheduled = 0
    for schema in schemas:
        for ref in long_text_field_refs_from_schema(schema):
            table_name = ref["table_name"]
            field_name = ref["field_name"]
            if not (table_name and field_name):
                continue
            try:
                _prepared, job = await prepare_field_modeling_advice_generation(
                    db,
                    project_id=int(project_id),
                    datasource_id=int(datasource_id),
                    schema_name=str(schema.schema_name).strip() if schema.schema_name else None,
                    table_name=table_name,
                    field_name=field_name,
                )
            except Exception as exc:  # pragma: no cover - 单字段失败不阻断
                logger.warning(
                    "[FieldModelingAdvice] long-text schedule skip for %s.%s: %s",
                    table_name,
                    field_name,
                    exc,
                )
                continue
            if job is None:
                continue
            asyncio.create_task(run_field_modeling_advice_generation(job))
            scheduled += 1
    return scheduled


async def list_field_advice_for_datasource(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_id: int,
) -> dict[tuple[str, str], dict[str, Any]]:
    """读取某数据源全部 ready 字段建模建议，按 (table_name, field_name) 索引。"""
    records = (
        (
            await db.execute(
                select(FieldModelingAdvice).where(
                    FieldModelingAdvice.project_id == int(project_id),
                    FieldModelingAdvice.datasource_id == int(datasource_id),
                    FieldModelingAdvice.status == "ready",
                )
            )
        )
        .scalars()
        .all()
    )
    result: dict[tuple[str, str], dict[str, Any]] = {}
    for record in records:
        advice = dict(record.advice or {}) if isinstance(record.advice, dict) else {}
        result[
            (str(record.table_name or "").strip().lower(), str(record.field_name or "").strip().lower())
        ] = {
            "recommendation": advice.get("recommendation"),
            "llm_structuring": advice.get("llm_structuring"),
        }
    return result
