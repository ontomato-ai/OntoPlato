"""Governed lightweight-model enrichment for persisted field descriptions."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Mapping
from typing import Any

from services.ai_runtime.model_request_events import classify_model_request_error
from services.schema_field_semantics import is_platform_synthetic_field
from services.text_integrity import text_integrity_issues


logger = logging.getLogger(__name__)


DEFAULT_FIELD_DESCRIPTION_BATCH_SIZE = 32
MAX_FIELD_DESCRIPTION_BATCH_SIZE = 100
DEFAULT_FIELD_DESCRIPTION_CONCURRENCY = 1
MAX_FIELD_DESCRIPTION_CONCURRENCY = 3
MAX_FIELD_DESCRIPTION_RETRIES = 1
_FIELDS_JSON_TEMPLATE = re.compile(r"\{\{\s*fields_json\s*\}\}")


class FieldSemanticEnrichmentContractError(ValueError):
    """Raised when the lightweight model returns an incomplete field batch."""


def _normalized_type_semantics(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, Mapping):
        return None
    family = str(value.get("family") or "").strip()
    reason = str(value.get("reason") or "").strip()
    evidence = [
        str(item).strip()
        for item in list(value.get("evidence") or [])[:5]
        if str(item).strip()
    ]
    if not family or not reason or not evidence:
        return None
    return {
        "family": family,
        "reason": reason,
        "evidence": evidence,
    }


# 受控语义族取值（与 field_type_contract.normalize_agent_type_semantics 同口径）。
_SEMANTIC_FAMILY_ALIASES = {
    "identifier": "identifier",
    "id": "identifier",
    "code": "identifier",
    "numeric": "numeric",
    "number": "numeric",
    "measure": "numeric",
    "date": "date",
    "timestamp": "timestamp",
    "datetime": "timestamp",
    "boolean": "boolean",
    "bool": "boolean",
    "text": "text",
    "string": "text",
}
_SEMANTIC_FAMILY_VALUES = {"identifier", "numeric", "date", "timestamp", "boolean", "text"}


def _normalized_optional_semantic_family(value: Any) -> str:
    """归一化 AI 描述增强阶段可选返回的语义族；非法取值返回空串（忽略）。"""
    family = str(value or "").strip().lower()
    family = _SEMANTIC_FAMILY_ALIASES.get(family, family)
    return family if family in _SEMANTIC_FAMILY_VALUES else ""


def field_type_semantic_context(column: Mapping[str, Any]) -> dict[str, Any] | None:
    """Return compact, already-governed type semantics for description enrichment."""

    semantics = _normalized_type_semantics(column.get("type_semantics"))
    if semantics is not None:
        return semantics
    type_evidence = column.get("type_evidence")
    if not isinstance(type_evidence, Mapping):
        return None
    return _normalized_type_semantics({
        "family": type_evidence.get("semantic_family"),
        "reason": type_evidence.get("semantic_reason"),
        "evidence": type_evidence.get("semantic_evidence"),
    })


def require_complete_schema_field_semantics(table_schemas: list[Any]) -> list[Any]:
    """Reject a governed schema unless every field has its required semantics."""

    missing: list[str] = []
    for table in table_schemas or []:
        table_name = str(
            _schema_attr(table, "table_ref", "")
            or _schema_attr(table, "table_name", "")
            or "unknown_table"
        ).strip()
        columns = list(_schema_attr(table, "columns", []) or [])
        if not columns:
            missing.append(f"{table_name}.*")
            continue
        for raw_column in columns:
            if not isinstance(raw_column, Mapping):
                missing.append(f"{table_name}.unknown_field")
                continue
            if is_platform_synthetic_field(raw_column):
                continue
            field_name = str(
                raw_column.get("name") or raw_column.get("column_name") or "unknown_field"
            ).strip()
            if not str(raw_column.get("display_name") or "").strip() or not str(
                raw_column.get("semantic_description") or ""
            ).strip():
                missing.append(f"{table_name}.{field_name}")
    if missing:
        raise FieldSemanticEnrichmentContractError(
            "字段展示名和业务说明不完整，拒绝写入治理 Schema："
            + ", ".join(missing[:20])
        )
    return table_schemas


def _json_object(value: Any) -> dict[str, Any]:
    text = str(value or "").strip()
    candidates = [text]
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        candidates.append(text[start : end + 1])
    for candidate in candidates:
        try:
            payload = json.loads(candidate)
        except (TypeError, ValueError, json.JSONDecodeError):
            continue
        if isinstance(payload, dict):
            return payload
    raise FieldSemanticEnrichmentContractError("轻量模型未返回合法 JSON 对象")


def _normalized_fields(fields: list[Any]) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, raw in enumerate(fields or []):
        if not isinstance(raw, Mapping):
            raise FieldSemanticEnrichmentContractError(f"fields[{index}] 必须是对象")
        field_id = str(raw.get("field_id") or "").strip()
        table_name = str(raw.get("table_name") or "").strip()
        field_name = str(raw.get("field_name") or "").strip()
        if not field_id or not table_name or not field_name:
            raise FieldSemanticEnrichmentContractError(
                f"fields[{index}] 缺少 field_id、table_name 或 field_name"
            )
        if field_id in seen:
            raise FieldSemanticEnrichmentContractError(f"field_id 重复：{field_id}")
        seen.add(field_id)
        samples = [
            value
            for value in list(raw.get("sample_values") or [])[:3]
            if value is not None and str(value).strip()
        ]
        item = {
            "field_id": field_id,
            "table_name": table_name,
            "table_label": str(raw.get("table_label") or table_name).strip(),
            "field_name": field_name,
            "source_label": str(raw.get("source_label") or field_name).strip(),
            "observed_type": str(raw.get("observed_type") or "").strip(),
            "sample_values": samples,
            "existing_description": str(raw.get("existing_description") or "").strip(),
        }
        authoritative_display_name = str(
            raw.get("authoritative_display_name") or ""
        ).strip()
        authoritative_description = str(
            raw.get("authoritative_description") or ""
        ).strip()
        authoritative_source_digest = str(
            raw.get("authoritative_source_digest") or ""
        ).strip()
        if authoritative_display_name:
            item["authoritative_display_name"] = authoritative_display_name
        if authoritative_description:
            item["authoritative_description"] = authoritative_description
        if authoritative_source_digest:
            item["authoritative_source_digest"] = authoritative_source_digest
        type_semantics = _normalized_type_semantics(raw.get("type_semantics"))
        if type_semantics is not None:
            item["type_semantics"] = type_semantics
        normalized.append(item)
    return normalized


def _validate_response(
    payload: Mapping[str, Any],
    *,
    expected: list[dict[str, Any]],
) -> list[dict[str, str]]:
    raw_fields = payload.get("fields")
    if not isinstance(raw_fields, list):
        raise FieldSemanticEnrichmentContractError("模型返回缺少 fields 数组")
    expected_ids = [item["field_id"] for item in expected]
    expected_set = set(expected_ids)
    expected_by_id = {item["field_id"]: item for item in expected}
    by_id: dict[str, dict[str, str]] = {}
    unknown: set[str] = set()
    duplicate: set[str] = set()
    for index, raw in enumerate(raw_fields):
        if not isinstance(raw, Mapping):
            raise FieldSemanticEnrichmentContractError(
                f"fields[{index}] 必须是 JSON 对象"
            )
        field_id = str(raw.get("field_id") or "").strip()
        if field_id not in expected_set:
            unknown.add(field_id or f"fields[{index}]")
            continue
        if field_id in by_id:
            duplicate.add(field_id)
            continue
        display_name = str(raw.get("display_name") or "").strip()
        description = str(raw.get("description") or "").strip()
        if not display_name or not description:
            raise FieldSemanticEnrichmentContractError(
                f"field_id={field_id} 缺少 display_name 或 description"
            )
        authoritative_display_name = str(
            expected_by_id[field_id].get("authoritative_display_name") or ""
        ).strip()
        semantic_family = _normalized_optional_semantic_family(
            raw.get("semantic_family")
        )
        entry = {
            "field_id": field_id,
            "display_name": (authoritative_display_name or display_name)[:200],
            "description": description[:1000],
        }
        if semantic_family:
            entry["semantic_family"] = semantic_family
        by_id[field_id] = entry
    if unknown:
        raise FieldSemanticEnrichmentContractError(
            "模型返回未知 field_id：" + ", ".join(sorted(unknown))
        )
    if duplicate:
        raise FieldSemanticEnrichmentContractError(
            "模型返回重复 field_id：" + ", ".join(sorted(duplicate))
        )
    missing = [field_id for field_id in expected_ids if field_id not in by_id]
    if missing:
        raise FieldSemanticEnrichmentContractError(
            "模型返回遗漏 field_id：" + ", ".join(missing)
        )
    return [by_id[field_id] for field_id in expected_ids]


async def enrich_field_descriptions(
    *,
    gateway: Any,
    fields: list[Any],
    system_prompt: str,
    user_prompt_template: str,
    batch_size: int = DEFAULT_FIELD_DESCRIPTION_BATCH_SIZE,
    concurrency: int = DEFAULT_FIELD_DESCRIPTION_CONCURRENCY,
    metadata: dict[str, Any] | None = None,
) -> list[dict[str, str]]:
    """Generate a complete field-description batch through ModelGateway."""

    if not str(system_prompt or "").strip():
        raise FieldSemanticEnrichmentContractError("缺少受治理的字段说明 Prompt")
    normalized_user_prompt_template = str(user_prompt_template or "").strip()
    if not normalized_user_prompt_template or not _FIELDS_JSON_TEMPLATE.search(
        normalized_user_prompt_template
    ):
        raise FieldSemanticEnrichmentContractError(
            "缺少包含 fields_json 的受治理用户消息模板"
        )
    if not 1 <= int(batch_size) <= MAX_FIELD_DESCRIPTION_BATCH_SIZE:
        raise FieldSemanticEnrichmentContractError(
            f"batch_size 必须在 1 到 {MAX_FIELD_DESCRIPTION_BATCH_SIZE} 之间"
        )
    if not 1 <= int(concurrency) <= MAX_FIELD_DESCRIPTION_CONCURRENCY:
        raise FieldSemanticEnrichmentContractError(
            f"concurrency 必须在 1 到 {MAX_FIELD_DESCRIPTION_CONCURRENCY} 之间"
        )
    normalized = _normalized_fields(list(fields or []))
    batches = [
        normalized[start : start + int(batch_size)]
        for start in range(0, len(normalized), int(batch_size))
    ]
    semaphore = asyncio.Semaphore(int(concurrency))

    def is_retryable_model_error(exc: Exception) -> bool:
        if isinstance(exc, FieldSemanticEnrichmentContractError):
            return False
        reason = classify_model_request_error(exc, stream_started=False)
        if reason.retryable:
            return True
        message = str(exc or "").lower()
        return any(
            marker in message
            for marker in (
                "all connection attempts failed",
                "connection refused",
                "connection reset",
                "server disconnected",
                "timed out",
                "timeout",
            )
        )

    async def enrich_batch(
        batch_index: int,
        batch: list[dict[str, Any]],
        *,
        recovery_depth: int = 0,
    ) -> list[dict[str, str]]:
        fields_json = json.dumps(
            batch,
            ensure_ascii=False,
            separators=(",", ":"),
            default=str,
        )
        for attempt in range(MAX_FIELD_DESCRIPTION_RETRIES + 1):
            try:
                async with semaphore:
                    response = await gateway.invoke_text(
                        system_prompt=str(system_prompt).strip(),
                        user_prompt=_FIELDS_JSON_TEMPLATE.sub(
                            lambda _: fields_json,
                            normalized_user_prompt_template,
                        ),
                        model_scene="default",
                        max_tokens=min(16000, max(1200, len(batch) * 80)),
                        temperature=0.0,
                        response_format={"type": "json_object"},
                        metadata={
                            "task": "field_semantic_description",
                            "field_count": len(batch),
                            **dict(metadata or {}),
                            "batch_index": batch_index,
                            "batch_count": len(batches),
                            "recovery_attempt": attempt,
                            "recovery_depth": recovery_depth,
                        },
                    )
                return _validate_response(
                    _json_object(getattr(response, "content", response)),
                    expected=batch,
                )
            except Exception as exc:
                if not is_retryable_model_error(exc):
                    raise
                if attempt < MAX_FIELD_DESCRIPTION_RETRIES:
                    logger.warning(
                        "字段语义增强批次暂时失败，将只重试当前批次 batch=%s size=%s attempt=%s error=%s",
                        batch_index,
                        len(batch),
                        attempt + 1,
                        str(exc)[:300],
                    )
                    continue
                if len(batch) <= 1:
                    raise
                midpoint = max(len(batch) // 2, 1)
                logger.warning(
                    "字段语义增强批次重试后仍失败，拆分当前批次 batch=%s size=%s split=%s/%s error=%s",
                    batch_index,
                    len(batch),
                    midpoint,
                    len(batch) - midpoint,
                    str(exc)[:300],
                )
                left = await enrich_batch(
                    batch_index,
                    batch[:midpoint],
                    recovery_depth=recovery_depth + 1,
                )
                right = await enrich_batch(
                    batch_index,
                    batch[midpoint:],
                    recovery_depth=recovery_depth + 1,
                )
                return [*left, *right]
        raise AssertionError("unreachable")

    batch_results = await asyncio.gather(
        *(
            enrich_batch(batch_index, batch)
            for batch_index, batch in enumerate(batches, start=1)
        )
    )
    return [item for batch in batch_results for item in batch]


def _field_identity(table_name: str, column: Mapping[str, Any]) -> str:
    source_ref = column.get("source_ref")
    source_ref = source_ref if isinstance(source_ref, Mapping) else {}
    return str(
        source_ref.get("physical_key")
        or f"{table_name}.{column.get('name') or column.get('column_name') or ''}"
    ).strip()


def _schema_attr(value: Any, key: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        return value.get(key, default)
    return getattr(value, key, default)


def _schema_field_identity(table: Any, column: Mapping[str, Any]) -> str:
    source_ref = column.get("source_ref")
    source_ref = source_ref if isinstance(source_ref, Mapping) else {}
    table_ref = str(
        _schema_attr(table, "table_ref", "")
        or _schema_attr(table, "table_name", "")
        or "unknown_table"
    ).strip()
    field_name = str(
        column.get("name") or column.get("column_name") or "unknown_column"
    ).strip()
    return str(source_ref.get("physical_key") or f"{table_ref}.{field_name}").strip()


def schema_field_description_inputs(table_schemas: list[Any]) -> list[dict[str, Any]]:
    """Build stable field-description inputs from connector schema metadata."""

    fields: list[dict[str, Any]] = []
    for table in table_schemas or []:
        table_name = str(_schema_attr(table, "table_name", "") or "").strip()
        table_ref = str(_schema_attr(table, "table_ref", "") or table_name).strip()
        table_label = str(
            _schema_attr(table, "comment", "")
            or _schema_attr(table, "table_comment", "")
            or table_ref
            or table_name
        ).strip()
        for raw_column in list(_schema_attr(table, "columns", []) or []):
            if not isinstance(raw_column, Mapping):
                raise FieldSemanticEnrichmentContractError("连接器字段必须是对象")
            column = dict(raw_column)
            evidence = column.get("type_evidence")
            evidence = evidence if isinstance(evidence, Mapping) else {}
            field_name = str(
                column.get("name") or column.get("column_name") or ""
            ).strip()
            if not table_name or not field_name:
                raise FieldSemanticEnrichmentContractError(
                    "连接器字段缺少 table_name 或字段技术名"
                )
            item = {
                "field_id": _schema_field_identity(table, column),
                "table_name": table_name,
                "table_label": table_label,
                "field_name": field_name,
                "source_label": str(
                    column.get("display_name")
                    or column.get("semantic_name")
                    or column.get("comment")
                    or field_name
                ).strip(),
                "observed_type": str(
                    evidence.get("recommended_type")
                    or column.get("type")
                    or column.get("data_type")
                    or ""
                ).strip(),
                "sample_values": list(
                    evidence.get("sample_values") or column.get("sample_values") or []
                )[:3],
                "existing_description": str(
                    column.get("semantic_description") or column.get("comment") or ""
                ).strip(),
            }
            type_semantics = field_type_semantic_context(column)
            if type_semantics is not None:
                item["type_semantics"] = type_semantics
            fields.append(item)
    return fields


def apply_schema_field_descriptions(
    table_schemas: list[Any],
    descriptions: list[Mapping[str, Any]],
) -> list[Any]:
    """Attach semantic overlays without replacing source-native comments."""

    by_id: dict[str, dict[str, str]] = {}
    for item in descriptions or []:
        if not isinstance(item, Mapping):
            raise FieldSemanticEnrichmentContractError("descriptions 必须是 JSON 对象")
        field_id = str(item.get("field_id") or "").strip()
        display_name = str(item.get("display_name") or "").strip()
        description = str(item.get("description") or "").strip()
        if not field_id or not display_name or not description:
            raise FieldSemanticEnrichmentContractError(
                "descriptions 缺少 field_id、display_name 或 description"
            )
        if field_id in by_id:
            raise FieldSemanticEnrichmentContractError(f"field_id 重复：{field_id}")
        by_id[field_id] = {
            "display_name": display_name,
            "description": description,
            "semantic_family": _normalized_optional_semantic_family(
                item.get("semantic_family")
            ),
        }

    expected_ids: list[str] = []
    updated_tables: list[Any] = []
    for table in table_schemas or []:
        columns: list[dict[str, Any]] = []
        for raw_column in list(_schema_attr(table, "columns", []) or []):
            if not isinstance(raw_column, Mapping):
                raise FieldSemanticEnrichmentContractError("连接器字段必须是对象")
            column = dict(raw_column)
            field_id = _schema_field_identity(table, column)
            expected_ids.append(field_id)
            item = by_id.get(field_id)
            if item is None:
                raise FieldSemanticEnrichmentContractError(
                    f"遗漏业务字段语义说明：{field_id}"
                )
            column["display_name"] = item["display_name"]
            column["semantic_name"] = item["display_name"]
            column["semantic_description"] = item["description"]
            if not str(column.get("comment") or "").strip():
                column["comment"] = item["description"]
            semantic_family = str(item.get("semantic_family") or "").strip()
            if semantic_family and not column.get("type_semantics"):
                column["type_semantics"] = {
                    "family": semantic_family,
                    "reason": "字段语义说明阶段依据字段名与真实样本识别",
                    "evidence": [
                        str(column.get("name") or column.get("column_name") or "").strip(),
                        str(column.get("display_name") or "").strip(),
                    ],
                }
                column["type_semantics_origin"] = "field_description_enrichment"
            columns.append(column)
        if isinstance(table, Mapping):
            updated = dict(table)
            updated["columns"] = columns
            updated_tables.append(updated)
        else:
            table.columns = columns
            updated_tables.append(table)

    unknown_ids = sorted(set(by_id) - set(expected_ids))
    if unknown_ids:
        raise FieldSemanticEnrichmentContractError(
            "模型返回不存在的业务字段：" + ", ".join(unknown_ids[:20])
        )
    return updated_tables


def apply_deterministic_field_semantics(
    table_schemas: list[Any],
) -> list[Any]:
    """Deterministically fill display_name / semantic_description from source comments.

    Relational connectors already return column comments (``COLUMN_COMMENT``)
    and field names.  When the user disables AI semantic enrichment, or the
    lightweight model is unreachable / returns invalid output (offline /
    intranet), this keeps structure recognition non-blocking by falling back to
    the database-native comments instead of failing the whole refresh.
    """
    updated_tables: list[Any] = []
    for table in table_schemas or []:
        columns: list[Any] = []
        encoding_warnings: dict[str, list[dict[str, Any]]] = {}
        for position, raw_column in enumerate(
            list(_schema_attr(table, "columns", []) or []),
            start=1,
        ):
            if not isinstance(raw_column, Mapping):
                columns.append(raw_column)
                continue
            column = dict(raw_column)
            field_name = str(
                column.get("name") or column.get("column_name") or ""
            ).strip()
            comment = str(
                column.get("comment") or column.get("semantic_description") or ""
            ).strip()
            # 2026-10-19 内网达梦：注释/字段名可能在驱动/源端已经变成 `�`。
            # 这类文本不能当业务语义继续喂给 AI（AI 会照抄或"修复"成另一个
            # 字符，随后被确定性门禁反复拒绝）。这里确定性地回退到技术名，
            # 并把编码问题如实记录到 semantic_metadata.encoding_warnings。
            name_issues = text_integrity_issues(field_name)
            comment_issues = text_integrity_issues(comment)
            safe_name = field_name if not name_issues else f"field_{position}"
            safe_comment = "" if comment_issues else comment
            display_name = safe_comment or safe_name
            column["display_name"] = display_name
            column["semantic_name"] = display_name
            column["semantic_description"] = safe_comment or safe_name
            column["comment"] = safe_comment or safe_name
            if name_issues or comment_issues:
                warnings: list[dict[str, Any]] = []
                if name_issues:
                    warnings.append({"property": "name", "issues": name_issues})
                if comment_issues:
                    warnings.append({"property": "comment", "issues": comment_issues})
                column["encoding_warnings"] = warnings
                encoding_warnings[field_name or f"field_{position}"] = warnings
            else:
                column.pop("encoding_warnings", None)
            columns.append(column)
        if isinstance(table, Mapping):
            updated = dict(table)
            updated["columns"] = columns
            metadata = dict(updated.get("semantic_metadata") or {})
        else:
            table.columns = columns
            metadata = dict(getattr(table, "semantic_metadata", None) or {})
        if encoding_warnings:
            metadata["encoding_warnings"] = encoding_warnings
            metadata["encoding_warning_count"] = len(encoding_warnings)
        else:
            metadata.pop("encoding_warnings", None)
            metadata.pop("encoding_warning_count", None)
        if isinstance(table, Mapping):
            updated["semantic_metadata"] = metadata
            updated_tables.append(updated)
        else:
            table.semantic_metadata = metadata
            updated_tables.append(table)
    return updated_tables


def apply_field_descriptions(
    layout_decisions: list[Any],
    descriptions: list[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Apply validated descriptions while preserving source and technical IDs."""

    by_id: dict[str, dict[str, Any]] = {}
    for index, item in enumerate(descriptions or []):
        if not isinstance(item, Mapping):
            raise FieldSemanticEnrichmentContractError(
                f"descriptions[{index}] 必须是 JSON 对象"
            )
        field_id = str(item.get("field_id") or "").strip()
        display_name = str(item.get("display_name") or "").strip()
        description = str(item.get("description") or "").strip()
        if not field_id or not display_name or not description:
            raise FieldSemanticEnrichmentContractError(
                f"descriptions[{index}] 缺少 field_id、display_name 或 description"
            )
        if field_id in by_id:
            raise FieldSemanticEnrichmentContractError(f"field_id 重复：{field_id}")
        semantic_family = _normalized_optional_semantic_family(
            item.get("semantic_family")
        )
        entry = {
            "field_id": field_id,
            "display_name": display_name,
            "description": description,
        }
        if semantic_family:
            entry["semantic_family"] = semantic_family
        by_id[field_id] = entry

    updated: list[dict[str, Any]] = []
    expected_ids: list[str] = []
    for raw_decision in layout_decisions or []:
        decision = dict(raw_decision or {})
        if decision.get("include_as_table") is False:
            updated.append(decision)
            continue
        table_name = str(decision.get("table_name") or "").strip()
        columns: list[dict[str, Any]] = []
        for raw_column in decision.get("columns") or []:
            column = dict(raw_column or {})
            current_source_label = str(
                column.get("display_name")
                or column.get("semantic_name")
                or (column.get("source_ref") or {}).get("original_name")
                or column.get("name")
                or ""
            ).strip()
            field_id = _field_identity(table_name, column)
            expected_ids.append(field_id)
            item = by_id.get(field_id)
            if item is None:
                raise FieldSemanticEnrichmentContractError(
                    f"遗漏业务字段语义说明：{field_id or f'{table_name}.unknown'}"
                )
            source_display_name = ""
            source_description = ""
            semantic_origin = str(column.get("semantic_origin") or "").strip()
            human_edit_properties = {
                str(value).strip()
                for value in list(column.get("human_edit_properties") or [])
                if str(value).strip()
            }
            if semantic_origin in {"source_material", "human_edit"}:
                source_properties = {
                    str(value).strip()
                    for value in list(column.get("semantic_source_properties") or [])
                    if str(value).strip()
                }
                if semantic_origin == "human_edit":
                    source_properties.update(human_edit_properties)
                if not source_properties:
                    if str(column.get("display_name") or column.get("semantic_name") or "").strip():
                        source_properties.add("display_name")
                    if str(column.get("semantic_description") or "").strip():
                        source_properties.add("semantic_description")
                if "display_name" in source_properties:
                    source_display_name = str(
                        column.get("display_name") or column.get("semantic_name") or ""
                    ).strip()
                if "semantic_description" in source_properties:
                    source_description = str(
                        column.get("semantic_description") or ""
                    ).strip()
            display_name = source_display_name or item["display_name"]
            description = source_description or item["description"]
            column["display_name"] = display_name
            column["semantic_name"] = display_name
            column["comment"] = description
            column["semantic_description"] = description
            # B1：AI 描述增强阶段识别出的语义族回填为 type_semantics，供后续
            # 类型推断（build_evidence）复用；不覆盖已存在的人工/依据修复语义。
            semantic_family = str(item.get("semantic_family") or "").strip()
            if semantic_family and not column.get("type_semantics"):
                column["type_semantics"] = {
                    "family": semantic_family,
                    "reason": "字段语义说明阶段依据字段名与真实样本识别",
                    "evidence": [
                        str(column.get("name") or column.get("column_name") or "").strip(),
                        str(column.get("display_name") or column.get("semantic_name") or "").strip(),
                    ],
                }
                column["type_semantics_origin"] = "field_description_enrichment"
            if source_display_name and not source_description:
                column["semantic_inference_basis"] = {
                    "supplemented_property": "semantic_description",
                    "source_label": source_display_name,
                    "field_name": str(column.get("name") or column.get("column_name") or "").strip(),
                }
            elif not str(column.get("semantic_origin") or "").strip():
                column["semantic_origin"] = "ai_inferred"
                column["semantic_inference_basis"] = {
                    "source_label": current_source_label,
                    "field_name": str(column.get("name") or column.get("column_name") or "").strip(),
                    "observed_type": str(column.get("type") or column.get("data_type") or "").strip(),
                }
            columns.append(column)
        decision["columns"] = columns
        updated.append(decision)

    unknown_ids = sorted(set(by_id) - set(expected_ids))
    if unknown_ids:
        raise FieldSemanticEnrichmentContractError(
            "模型返回不存在的业务字段：" + ", ".join(unknown_ids[:20])
        )
    return updated
