"""Batch semantic analysis for source identities and relationships.

The model decides business meaning.  This module only validates the model
contract and keeps the input bounded; value uniqueness, referential coverage,
and relationship cardinality remain deterministic evidence checks elsewhere.
"""

from __future__ import annotations

import json
import hashlib
import re
import time
from collections.abc import Mapping
from typing import Any


class SourceRelationshipSemanticsContractError(ValueError):
    """Raised when the lightweight model violates the governed contract."""


_SENSITIVE_FIELD_RE = re.compile(
    r"(?:name|姓名|手机|mobile|phone|tel|email|mail|邮箱|address|地址|身份证|id_card|token|secret|password|密码|remark|备注|description|描述)",
    re.IGNORECASE,
)
_MAX_MODEL_TABLES = 80
_MAX_MODEL_COLUMNS_PER_TABLE = 160
_MAX_MODEL_INPUT_CHARS = 160_000


def _as_object(value: Any, *, label: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise SourceRelationshipSemanticsContractError(f"{label} 必须是 JSON 对象")
    return dict(value)


def _as_text(value: Any, *, label: str, required: bool = True) -> str:
    text = str(value or "").strip()
    if required and not text:
        raise SourceRelationshipSemanticsContractError(f"{label} 不能为空")
    return text


def _reject_extra_keys(value: Mapping[str, Any], allowed: set[str], *, label: str) -> None:
    extra = sorted(str(key) for key in value if str(key) not in allowed)
    if extra:
        raise SourceRelationshipSemanticsContractError(
            f"{label} 包含未声明字段：{', '.join(extra)}"
        )


def _parse_response(content: Any) -> dict[str, Any]:
    raw = str(content or "").strip()
    candidates = [raw]
    if "```" in raw:
        for block in raw.split("```")[1::2]:
            cleaned = block.strip()
            if cleaned.lower().startswith("json"):
                cleaned = cleaned[4:].lstrip()
            if cleaned:
                candidates.append(cleaned)
    try:
        for candidate in candidates:
            try:
                parsed = json.loads(candidate)
                return _as_object(parsed, label="模型输出")
            except (TypeError, ValueError, json.JSONDecodeError):
                # Some compatible providers wrap an otherwise valid JSON
                # object in a short explanation. Decode the first complete
                # JSON value without altering its semantic payload.
                start = candidate.find("{")
                if start < 0:
                    continue
                try:
                    parsed, _ = json.JSONDecoder().raw_decode(candidate[start:])
                except (TypeError, ValueError, json.JSONDecodeError):
                    continue
                return _as_object(parsed, label="模型输出")
    except SourceRelationshipSemanticsContractError:
        raise
    raise SourceRelationshipSemanticsContractError(
        "轻量模型未返回合法 JSON 对象"
    )


def _field_catalog(source_bundle: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    catalog: dict[str, dict[str, Any]] = {}
    for table in source_bundle.get("tables") or []:
        if not isinstance(table, Mapping):
            raise SourceRelationshipSemanticsContractError("tables 必须只包含 JSON 对象")
        table_scope = _as_text(table.get("decision_scope"), label="table.decision_scope")
        for column in table.get("columns") or []:
            if not isinstance(column, Mapping):
                raise SourceRelationshipSemanticsContractError(
                    "table.columns 必须只包含 JSON 对象"
                )
            field_name = _as_text(column.get("name"), label="column.name")
            field_id = f"{table_scope}:{field_name}"
            if field_id in catalog:
                raise SourceRelationshipSemanticsContractError(
                    f"输入字段标识重复：{field_id}"
                )
            catalog[field_id] = {
                "field_id": field_id,
                "datasource_id": table.get("datasource_id"),
                "table_name": table.get("table_name"),
                "field_name": field_name,
            }
    return catalog


def _normalize_endpoint(value: Any, *, label: str, catalog: Mapping[str, Any]) -> dict[str, Any]:
    endpoint = _as_object(value, label=label)
    datasource_id = endpoint.get("datasource_id")
    table_name = _as_text(endpoint.get("table_name"), label=f"{label}.table_name")
    field_name = _as_text(endpoint.get("field_name"), label=f"{label}.field_name")
    field_id = f"ds:{datasource_id}:{table_name}:{field_name}"
    matches = [
        item
        for item in catalog.values()
        if str(item.get("datasource_id")) == str(datasource_id)
        and str(item.get("table_name")) == table_name
        and str(item.get("field_name")) == field_name
    ]
    if len(matches) != 1:
        raise SourceRelationshipSemanticsContractError(
            f"{label} 未引用输入中的唯一字段：{field_id}"
        )
    return {
        "datasource_id": matches[0].get("datasource_id"),
        "table_name": table_name,
        "field_name": field_name,
    }


def _validate_output(
    output: Mapping[str, Any],
    *,
    source_bundle: Mapping[str, Any],
) -> dict[str, Any]:
    catalog = _field_catalog(source_bundle)
    validation_rejections: list[dict[str, Any]] = []

    def reject(kind: str, index: int, exc: Exception) -> None:
        validation_rejections.append({
            "kind": kind,
            "index": index,
            "reason": str(exc),
        })

    identities: list[dict[str, Any]] = []
    identity_fields: set[tuple[str, str, str]] = set()
    for index, raw in enumerate(output.get("identities") or []):
        try:
            identity = _as_object(raw, label=f"identities[{index}]")
            _reject_extra_keys(
                identity,
                {"datasource_id", "table_name", "field_name", "business_object", "reason"},
                label=f"identities[{index}]",
            )
            field = _normalize_endpoint(
                identity,
                label=f"identities[{index}]",
                catalog=catalog,
            )
            field_key = (
                str(field.get("datasource_id")),
                str(field.get("table_name")),
                str(field.get("field_name")),
            )
            if field_key in identity_fields:
                raise SourceRelationshipSemanticsContractError(
                    "identities 中同一字段重复"
                )
            identities.append({
                "field": field,
                "business_object": _as_text(
                    identity.get("business_object"),
                    label=f"identities[{index}].business_object",
                ),
                "reason": _as_text(
                    identity.get("reason"),
                    label=f"identities[{index}].reason",
                    required=False,
                ),
            })
            identity_fields.add(field_key)
        except SourceRelationshipSemanticsContractError as exc:
            reject("identity", index, exc)

    relationships: list[dict[str, Any]] = []
    relationship_keys: set[tuple[str, str, str, str, str, str]] = set()
    for index, raw in enumerate(output.get("relationships") or []):
        try:
            relationship = _as_object(raw, label=f"relationships[{index}]")
            _reject_extra_keys(
                relationship,
                {"source", "target", "reason"},
                label=f"relationships[{index}]",
            )
            source = _normalize_endpoint(
                relationship.get("source"),
                label=f"relationships[{index}].source",
                catalog=catalog,
            )
            target = _normalize_endpoint(
                relationship.get("target"),
                label=f"relationships[{index}].target",
                catalog=catalog,
            )
            relationship_key = (
                str(source.get("datasource_id")),
                str(source.get("table_name")),
                str(source.get("field_name")),
                str(target.get("datasource_id")),
                str(target.get("table_name")),
                str(target.get("field_name")),
            )
            if relationship_key in relationship_keys:
                raise SourceRelationshipSemanticsContractError(
                    "relationships 中同一对端点重复"
                )
            relationships.append({
                "source": source,
                "target": target,
                "reason": _as_text(
                    relationship.get("reason"),
                    label=f"relationships[{index}].reason",
                ),
            })
            relationship_keys.add(relationship_key)
        except SourceRelationshipSemanticsContractError as exc:
            reject("relationship", index, exc)

    unresolved: list[dict[str, Any]] = []
    for index, raw in enumerate(output.get("unresolved") or []):
        try:
            item = _as_object(raw, label=f"unresolved[{index}]")
            _reject_extra_keys(
                item,
                {"source", "target", "reason"},
                label=f"unresolved[{index}]",
            )
            unresolved.append({
                "source": _normalize_endpoint(
                    item.get("source"),
                    label=f"unresolved[{index}].source",
                    catalog=catalog,
                ),
                "target": _normalize_endpoint(
                    item.get("target"),
                    label=f"unresolved[{index}].target",
                    catalog=catalog,
                ),
                "reason": _as_text(item.get("reason"), label=f"unresolved[{index}].reason"),
            })
        except SourceRelationshipSemanticsContractError as exc:
            reject("unresolved", index, exc)

    raw_item_count = sum(
        len(output.get(key) or [])
        for key in ("identities", "relationships", "unresolved")
    )
    accepted_item_count = len(identities) + len(relationships) + len(unresolved)
    if raw_item_count and not accepted_item_count:
        reasons = "; ".join(item["reason"] for item in validation_rejections[:3])
        raise SourceRelationshipSemanticsContractError(
            f"轻量模型返回的候选均未通过来源字段校验：{reasons}"
        )

    return {
        "identities": identities,
        "relationships": relationships,
        "unresolved": unresolved,
        "validation_rejections": validation_rejections,
        "validation_summary": {
            "submitted": raw_item_count,
            "accepted": accepted_item_count,
            "rejected": len(validation_rejections),
        },
    }


def _compact_scalar(value: Any, *, max_chars: int = 80) -> Any:
    """Keep a real sample value without letting wide rows dominate the prompt."""

    if value is None or isinstance(value, (bool, int, float)):
        return value
    text = str(value)
    return text if len(text) <= max_chars else f"{text[: max_chars - 1]}…"


def _safe_sample_value(field_name: str, value: Any) -> Any:
    """Keep shape evidence while avoiding common personal/secret values."""

    if not _SENSITIVE_FIELD_RE.search(str(field_name or "")):
        return _compact_scalar(value)
    text = str(value or "")
    return {
        "masked": True,
        "length": len(text),
        "digest": hashlib.sha256(text.encode("utf-8")).hexdigest()[:12],
    }


def _compact_source_bundle(
    source_bundle: Mapping[str, Any],
    *,
    max_tables: int = _MAX_MODEL_TABLES,
    max_cols_per_table: int = _MAX_MODEL_COLUMNS_PER_TABLE,
    desc_chars: int = 160,
    keep_samples: bool = True,
) -> dict[str, Any]:
    """Build the model view without dropping schema fields or guessing candidates.

    支持按字符预算降级：调用方用更小的 max_tables / max_cols_per_table /
    desc_chars / keep_samples 逐级压缩，直到 JSON 序列化结果落入预算。
    """

    compact_tables: list[dict[str, Any]] = []
    raw_tables = [
        item for item in source_bundle.get("tables") or [] if isinstance(item, Mapping)
    ]
    total_column_count = 0
    included_column_count = 0
    truncated_column_count = 0
    for raw_table in raw_tables[:max_tables]:
        table = _as_object(raw_table, label="tables[]")
        all_columns = [
            item for item in table.get("columns") or [] if isinstance(item, Mapping)
        ]
        raw_columns = all_columns[:max_cols_per_table]
        total_column_count += len(all_columns)
        included_column_count += len(raw_columns)
        truncated_column_count += max(0, len(all_columns) - len(raw_columns))
        sample_rows = [
            item for item in table.get("sample_rows") or [] if isinstance(item, Mapping)
        ]
        sample_values: dict[str, list[Any]] = {}
        if keep_samples:
            for column in raw_columns:
                name = str(column.get("name") or column.get("column_name") or "").strip()
                if not name:
                    continue
                values: list[Any] = []
                for row in sample_rows:
                    value = row.get(name)
                    if value in (None, ""):
                        continue
                    compact = _safe_sample_value(name, value)
                    if compact not in values:
                        values.append(compact)
                    if len(values) >= 2:
                        break
                if values:
                    sample_values[name] = values
        compact_columns = [
            {
                "name": str(column.get("name") or column.get("column_name") or "").strip(),
                "display_name": str(column.get("display_name") or "")[:80],
                "semantic_description": str(column.get("semantic_description") or "")[:desc_chars],
                "type": column.get("type"),
                "nullable": column.get("nullable"),
                "primary_key": bool(
                    column.get("primary_key") or column.get("is_primary_key")
                ),
                # 确定性身份信号（由 adapter 回灌）：字段角色 + 全量唯一率。
                # 唯一率≥0.95 才可能是主键、0.01~0.95 是外键/码值、<0.01 是属性；
                # 模型不能只凭「编码/ID」后缀或「唯一」字样猜身份。
                "field_role": str(column.get("field_role") or "").strip(),
                "is_identifier": bool(column.get("is_identifier")),
                "is_foreign_key": bool(column.get("is_foreign_key")),
                "unique_rate": column.get("unique_rate"),
                "distinct_count": column.get("distinct_count"),
                "non_null_count": column.get("non_null_count"),
            }
            for column in raw_columns
        ]
        compact_tables.append({
            "decision_scope": table.get("decision_scope"),
            "datasource_id": table.get("datasource_id"),
            "datasource_name": table.get("datasource_name"),
            "datasource_type": table.get("datasource_type"),
            "table_name": table.get("table_name"),
            "table_comment": str(table.get("table_comment") or "")[:160],
            "row_count": table.get("row_count"),
            "declared_foreign_keys": list(table.get("declared_foreign_keys") or []),
            "columns": compact_columns,
            "sample_values": sample_values,
            "sample_row_count": len(sample_rows),
        })
    declared_scope = source_bundle.get("model_input_scope")
    declared_scope = dict(declared_scope) if isinstance(declared_scope, Mapping) else {}
    return {
        "sources": [dict(item) for item in source_bundle.get("sources") or []],
        "tables": compact_tables[:max_tables],
        "model_input_scope": {
            **declared_scope,
            "input_table_count": len(raw_tables),
            "included_table_count": len(compact_tables),
            "truncated_table_count": max(0, len(raw_tables) - len(compact_tables)),
            "input_column_count": total_column_count,
            "included_column_count": included_column_count,
            "truncated_column_count": truncated_column_count,
            "sample_value_policy": "common_sensitive_fields_masked" if keep_samples else "samples_dropped",
        },
    }


async def infer_source_relationships_batch(
    *,
    gateway: Any,
    system_prompt: str,
    source_bundle: Mapping[str, Any],
    metadata: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Ask the lightweight model for one bounded, cross-source semantic pass."""

    prompt = str(system_prompt or "").strip()
    if not prompt:
        raise SourceRelationshipSemanticsContractError("缺少受治理的关系语义分析 Prompt")
    bundle = _as_object(source_bundle, label="source_bundle")
    if not (bundle.get("tables") or []):
        raise SourceRelationshipSemanticsContractError(
            "当前数据源尚无已识别表结构，请先完成结构识别再分析关系"
        )
    if not _field_catalog(bundle):
        raise SourceRelationshipSemanticsContractError(
            "当前数据源表结构中没有可分析字段"
        )
    compact_bundle = _compact_source_bundle(bundle)
    user_prompt = json.dumps(compact_bundle, ensure_ascii=False, default=str)
    # 字符预算降级：项目跨数据源表很多时，单次压缩可能仍超预算。逐级减少
    # 每表列数、说明长度、样本与表数，直到落入预算，而不是直接失败。
    if len(user_prompt) > _MAX_MODEL_INPUT_CHARS:
        for max_tables, max_cols, desc_chars, keep_samples in (
            (_MAX_MODEL_TABLES, 80, 120, True),
            (_MAX_MODEL_TABLES, 40, 80, True),
            (60, 20, 60, False),
            (40, 10, 40, False),
            (20, 5, 30, False),
        ):
            compact_bundle = _compact_source_bundle(
                bundle,
                max_tables=max_tables,
                max_cols_per_table=max_cols,
                desc_chars=desc_chars,
                keep_samples=keep_samples,
            )
            user_prompt = json.dumps(compact_bundle, ensure_ascii=False, default=str)
            if len(user_prompt) <= _MAX_MODEL_INPUT_CHARS:
                break
        else:
            raise SourceRelationshipSemanticsContractError(
                f"关系语义分析输入超过 {_MAX_MODEL_INPUT_CHARS} 字符预算，已跳过本轮 AI 候选调查"
            )
    started_at = time.perf_counter()
    response = await gateway.invoke_text(
        system_prompt=prompt,
        user_prompt=json.dumps(
            compact_bundle, ensure_ascii=False, default=str
        ),
        model_scene="default",
        max_tokens=16384,
        temperature=0.1,
        metadata={**dict(metadata or {}), "task": "source_relationship_semantics"},
        response_format={"type": "json_object"},
    )
    output = _parse_response(getattr(response, "content", response))
    validated = _validate_output(output, source_bundle=compact_bundle)
    raw_response = getattr(response, "raw", None)
    response_metadata = getattr(response, "response_metadata", None)
    if not isinstance(response_metadata, Mapping):
        response_metadata = getattr(raw_response, "response_metadata", None)
    response_metadata = (
        dict(response_metadata) if isinstance(response_metadata, Mapping) else {}
    )
    latency_ms = getattr(raw_response, "latency_ms", None)
    if latency_ms is None:
        latency_ms = (time.perf_counter() - started_at) * 1000
    validated["model_meta"] = {
        "scene": "lightweight",
        "provider": (
            str(getattr(raw_response, "provider", "") or "").strip()
            or str(response_metadata.get("model_provider") or "").strip()
            or None
        ),
        "model": (
            str(getattr(raw_response, "model", "") or "").strip()
            or str(response_metadata.get("model_name") or "").strip()
            or None
        ),
        "latency_ms": round(float(latency_ms), 1),
        "observability": "model_gateway_metadata",
    }
    validated["model_input_scope"] = dict(compact_bundle["model_input_scope"])
    return validated
