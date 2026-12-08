"""手动建模画布的 AI 建议（受控专用生成任务，不走 Harness）。

输入事实源固定、输出契约固定、无需多轮对话与工具编排 → 按 `AGENTS.md` 的
「受控专用生成任务」形态实现：`prompt_assets/manual-modeling-canvas/analyze_schema.md`
（唯一提示词事实源）+ `ModelGateway`（统一模型调用）+ 结构化输出校验。

职责边界：
- 建议**只是标记**（建议拆分的表、建议合并的表组、建议忽略的表/字段、建议的对象候选），
  画布用它上色/打徽章/做快捷选择；写不写、怎么写仍由用户拖拽裁决；
- 模型只能引用输入里真实存在的表与字段——`normalize_canvas_advice` 会逐条回验，
  编造的引用一律丢弃并计数（`dropped_references`），不静默进 UI；
- 结果按证据指纹缓存（Redis，TTL 24h）：同一份 Schema 重复打开画布不再重复烧模型。
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Mapping, Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.log_config import get_logger
from services.ai_runtime.observability.usage import extract_model_usage
from services.ai_runtime.prompt_assets import load_builtin_prompt
from services.model_gateway import ModelGateway
from services.synthetic_row_identity import is_synthetic_source_field

logger = get_logger(__name__)

ENGINE_KEY = "manual_canvas_advice/v1"
PROMPT_KEY = "manual_modeling_canvas.analyze_schema"
CACHE_TTL_SECONDS = 24 * 3600
MAX_TABLES = 60
MAX_FIELDS_PER_TABLE = 40
MAX_ROWS_SAMPLE_KEYS = 0  # 画布建议只看结构，不看样本（样本在字段级建议里已经有专门链路）
# 单次生成的输出上限。**这个数字是硬约束**：建议要逐表给结论，表一多就会把 JSON 写不完。
MAX_OUTPUT_TOKENS = 8_000

_CODE_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


class AdviceOutputError(RuntimeError):
    """建议生成结果不可用（截断 / 不是合法 JSON）：带上用量细节，供调用方翻成人话。"""

    def __init__(self, message: str, *, detail: Mapping[str, Any] | None = None) -> None:
        super().__init__(message)
        self.detail: dict[str, Any] = dict(detail or {})


def _text(value: Any) -> str:
    return str(value or "").strip()


def _as_mapping(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    return list(value) if isinstance(value, (list, tuple)) else [value]


def _json_object(content: Any) -> dict[str, Any]:
    text = _CODE_FENCE.sub("", str(content or "").strip()).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end >= start:
        text = text[start : end + 1]
    payload = json.loads(text)
    if not isinstance(payload, dict):
        raise ValueError("画布建议模型没有返回 JSON 对象")
    return payload


def _default_prompt_loader() -> str:
    return str(load_builtin_prompt(PROMPT_KEY)["system_prompt"])


def describe_advice_failure(detail: Mapping[str, Any] | None) -> tuple[str, str]:
    """**纯函数**：把生成失败的用量细节翻成"下一步该做什么"（可测，不经模型）。

    为什么必须分开：**截断**与**模型乱写 JSON** 是两种完全不同的处置——前者缩小范围/分批，
    后者重试一次就可能好。原实现把两种情况都报成 `json` 库的原文
    （`Expecting ',' delimiter: line 434 column 6`），用户看到只能猜。
    """
    info = dict(detail or {})
    output_tokens = int(info.get("output_tokens") or 0)
    max_tokens = int(info.get("max_tokens") or 0)
    # `finish_reason=length` 是权威信号；有些 provider 不给，就用"输出打满上限"兜底判断
    truncated = str(info.get("finish_reason") or "") == "length" or (
        max_tokens > 0 and output_tokens >= max_tokens * 0.98
    )
    table_count = int(info.get("table_count") or 0)
    if truncated:
        scope = f"本次证据 {table_count} 张表"
        if table_count >= MAX_TABLES:
            scope += f"（证据已按 {MAX_TABLES} 张上限截断）"
        return "advice_output_truncated", (
            f"AI 建议输出被截断（输出 {output_tokens or '?'} / 上限 {max_tokens or '?'} token，{scope}）："
            "建议按数据源分批生成，或先缩小范围；扫描判据清单不受影响"
        )
    return "advice_output_invalid", (
        f"AI 建议输出不是合法 JSON（{_text(info.get('parse_error')) or '原因未知'}）："
        "可以重试一次，或缩小范围；扫描判据清单不受影响"
    )


# ── 证据收集 ────────────────────────────────────────────────────────────────
def _column_evidence(column: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "name": _text(column.get("name") or column.get("field_name") or column.get("column_name")),
        "comment": _text(column.get("comment") or column.get("semantic_description") or column.get("display_name")),
        "type": _text(column.get("type") or column.get("data_type")),
        "primary_key": bool(column.get("primary_key") or column.get("is_primary_key")),
        "nullable": bool(column.get("nullable", True)),
    }


async def collect_canvas_evidence(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_ids: Sequence[int] | None = None,
    max_tables: int = MAX_TABLES,
    max_fields_per_table: int = MAX_FIELDS_PER_TABLE,
) -> dict[str, Any]:
    """收集画布建议的证据（结构为主，不读数据行）。"""
    from app.models import DataSource, OntologyEntity, OntologyModel, TableSchema

    wanted = {int(item) for item in (datasource_ids or []) if int(item or 0) > 0}
    rows = (
        await db.execute(
            select(TableSchema, DataSource)
            .join(DataSource, DataSource.id == TableSchema.data_source_id)
            .where(DataSource.project_id == int(project_id))
            .order_by(DataSource.id.asc(), TableSchema.table_name.asc())
        )
    ).all()

    datasources: dict[int, dict[str, Any]] = {}
    tables: list[dict[str, Any]] = []
    relations: list[dict[str, Any]] = []
    truncated_table_count = 0
    for schema, datasource in rows:
        datasource_id = int(datasource.id)
        if wanted and datasource_id not in wanted:
            continue
        datasources.setdefault(datasource_id, {
            "datasource_id": datasource_id,
            "name": _text(datasource.name),
            "type": _text(datasource.type),
        })
        if len(tables) >= max_tables:
            truncated_table_count += 1
            continue
        table_name = _text(schema.table_name)
        columns = [
            column for column in (schema.columns or [])
            if isinstance(column, Mapping) and not is_synthetic_source_field(column)
        ]
        field_evidence = [_column_evidence(column) for column in columns[:max_fields_per_table]]
        field_evidence = [item for item in field_evidence if item["name"]]
        tables.append({
            "datasource_id": datasource_id,
            "table_name": table_name,
            "table_ref": _text(schema.table_ref),
            "table_comment": _text(schema.table_comment),
            "field_count": len(columns),
            "truncated_field_count": max(0, len(columns) - len(field_evidence)),
            "columns": field_evidence,
        })
        for foreign_key in schema.foreign_keys or []:
            if not isinstance(foreign_key, Mapping):
                continue
            relations.append({
                "datasource_id": datasource_id,
                "source_table": table_name,
                "source_field": _text(foreign_key.get("column") or foreign_key.get("name")),
                "target_table": _text(foreign_key.get("referenced_table") or foreign_key.get("table")),
                "target_field": _text(foreign_key.get("referenced_column") or foreign_key.get("referenced_field")),
                "declared": True,
            })

    # 本体现状：已有对象（含来源表）与已有业务域——不让模型建议重建已经建好的东西
    existing_objects: list[dict[str, Any]] = []
    existing_domains: list[str] = []
    model_id = (
        await db.execute(
            select(OntologyModel.id)
            .where(OntologyModel.project_id == int(project_id))
            .order_by(OntologyModel.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if model_id is not None:
        entities = (
            await db.execute(
                select(OntologyEntity).where(
                    OntologyEntity.project_id == int(project_id),
                    OntologyEntity.ontology_id == int(model_id),
                )
            )
        ).scalars().all()
        for entity in entities:
            source_tables = sorted({
                _text(ref.get("table_name") or ref.get("table"))
                for ref in (entity.source_refs if isinstance(entity.source_refs, list) else [])
                if isinstance(ref, Mapping) and _text(ref.get("table_name") or ref.get("table"))
            })
            existing_objects.append({
                "class_name": _text(entity.entity_key),
                "name_zh": _text(entity.name_zh),
                "source_tables": source_tables,
            })
        from app.models import OntologyDomain

        domains = (
            await db.execute(
                select(OntologyDomain).where(
                    OntologyDomain.project_id == int(project_id),
                    OntologyDomain.ontology_id == int(model_id),
                )
            )
        ).scalars().all()
        existing_domains = sorted({_text(item.domain_key or item.name_zh) for item in domains if _text(item.domain_key or item.name_zh)})

    return {
        "project_id": int(project_id),
        "ontology_id": int(model_id or 0),
        "datasources": list(datasources.values()),
        "tables": tables,
        "relations": relations,
        "existing_objects": existing_objects,
        "existing_domains": existing_domains,
        "truncated_table_count": truncated_table_count,
    }


def build_evidence_fingerprint(evidence: Mapping[str, Any]) -> str:
    """证据指纹：同一份结构重复打开画布要命中同一份建议。"""
    canonical = json.dumps(evidence, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


# ── 输出归一化（逐条回验引用）───────────────────────────────────────────────
def normalize_canvas_advice(
    generated: Mapping[str, Any],
    *,
    evidence: Mapping[str, Any],
) -> dict[str, Any]:
    """把模型输出收敛成画布可渲染的建议；编造的引用一律丢弃并计数。"""
    datasource_id_by_table: dict[str, set[int]] = {}
    fields_by_table: dict[tuple[int, str], set[str]] = {}
    for table in evidence.get("tables") or []:
        if not isinstance(table, Mapping):
            continue
        table_name = _text(table.get("table_name"))
        try:
            datasource_id = int(table.get("datasource_id") or 0)
        except (TypeError, ValueError):
            datasource_id = 0
        if not table_name:
            continue
        datasource_id_by_table.setdefault(table_name, set()).add(datasource_id)
        fields_by_table[(datasource_id, table_name)] = {
            _text(column.get("name"))
            for column in (table.get("columns") or [])
            if isinstance(column, Mapping) and _text(column.get("name"))
        }

    dropped: list[dict[str, str]] = []

    def resolve_table(raw: Mapping[str, Any]) -> tuple[int, str] | None:
        table_name = _text(raw.get("table_name") or raw.get("table"))
        if not table_name:
            return None
        try:
            datasource_id = int(raw.get("datasource_id") or 0)
        except (TypeError, ValueError):
            datasource_id = 0
        candidates = datasource_id_by_table.get(table_name)
        if not candidates:
            dropped.append({"kind": "table", "name": table_name, "reason": "证据里没有这张表"})
            return None
        if datasource_id and datasource_id in candidates:
            return datasource_id, table_name
        return sorted(candidates)[0], table_name

    def resolve_field(raw: Mapping[str, Any], table_key: tuple[int, str]) -> str | None:
        field_name = _text(raw.get("field_name") or raw.get("field") or raw.get("column_name"))
        if not field_name:
            return None
        if field_name not in fields_by_table.get(table_key, set()):
            dropped.append({
                "kind": "field",
                "name": f"{table_key[1]}.{field_name}",
                "reason": "证据里没有这个字段",
            })
            return None
        return field_name

    objects: list[dict[str, Any]] = []
    object_keys: set[str] = set()
    field_rulings: dict[tuple[int, str, str], dict[str, Any]] = {}
    for index, raw in enumerate(_as_list(generated.get("objects"))):
        if not isinstance(raw, Mapping):
            continue
        key = _text(raw.get("key")) or f"candidate_{index + 1}"
        tables: list[dict[str, Any]] = []
        fields: list[dict[str, Any]] = []
        for item in _as_list(raw.get("tables")):
            if not isinstance(item, Mapping):
                continue
            table_key = resolve_table(item)
            if table_key is None:
                continue
            tables.append({"datasource_id": table_key[0], "table_name": table_key[1]})
        for item in _as_list(raw.get("fields")):
            if not isinstance(item, Mapping):
                continue
            table_key = resolve_table(item)
            if table_key is None:
                continue
            field_name = resolve_field(item, table_key)
            if not field_name:
                continue
            role = _text(item.get("role")) or "attribute"
            fields.append({
                "datasource_id": table_key[0],
                "table_name": table_key[1],
                "field_name": field_name,
                "role": role,
            })
            field_rulings[(table_key[0], table_key[1], field_name)] = {
                "object_key": key,
                "role": role,
                "reason": _text(item.get("reason")),
            }
        if not tables and not fields:
            continue
        object_keys.add(key)
        objects.append({
            "key": key,
            "name_en": _text(raw.get("name_en")),
            "name_zh": _text(raw.get("name_zh")),
            "domain": _text(raw.get("domain")),
            "tables": tables,
            "fields": fields,
            "confidence": _confidence(raw.get("confidence")),
            "reasons": [_text(item) for item in _as_list(raw.get("reasons")) if _text(item)][:5],
        })

    splits: list[dict[str, Any]] = []
    for raw in _as_list(generated.get("splits")):
        if not isinstance(raw, Mapping):
            continue
        table_key = resolve_table(raw)
        if table_key is None:
            continue
        refs = [_text(item) for item in _as_list(raw.get("objects")) if _text(item)]
        known_refs = [ref for ref in refs if ref in object_keys]
        for ref in refs:
            if ref not in object_keys:
                dropped.append({"kind": "object_ref", "name": ref, "reason": "拆分引用了不存在的对象候选"})
        splits.append({
            "datasource_id": table_key[0],
            "table_name": table_key[1],
            "objects": known_refs,
            "reason": _text(raw.get("reason")),
            "confidence": _confidence(raw.get("confidence")),
        })

    merges: list[dict[str, Any]] = []
    for raw in _as_list(generated.get("merges")):
        if not isinstance(raw, Mapping):
            continue
        try:
            datasource_id = int(raw.get("datasource_id") or 0)
        except (TypeError, ValueError):
            datasource_id = 0
        tables = []
        for item in _as_list(raw.get("tables")):
            table_key = resolve_table({"table_name": item, "datasource_id": datasource_id})
            if table_key is not None:
                tables.append({"datasource_id": table_key[0], "table_name": table_key[1]})
        if len(tables) < 2:
            continue
        merges.append({
            "tables": tables,
            "object_key": _text(raw.get("object_key")),
            "reason": _text(raw.get("reason")),
            "confidence": _confidence(raw.get("confidence")),
        })

    ignored_tables: list[dict[str, Any]] = []
    ignored_fields: list[dict[str, Any]] = []
    for raw in _as_list(generated.get("ignores")):
        if not isinstance(raw, Mapping):
            continue
        table_key = resolve_table(raw)
        if table_key is None:
            continue
        kind = _text(raw.get("kind")) or ("field" if _text(raw.get("field_name")) else "table")
        if kind == "field":
            field_name = resolve_field(raw, table_key)
            if not field_name:
                continue
            ignored_fields.append({
                "datasource_id": table_key[0],
                "table_name": table_key[1],
                "field_name": field_name,
                "reason": _text(raw.get("reason")),
            })
            field_rulings.setdefault((table_key[0], table_key[1], field_name), {
                "object_key": "",
                "role": "ignored",
                "reason": _text(raw.get("reason")),
            })
        else:
            ignored_tables.append({
                "datasource_id": table_key[0],
                "table_name": table_key[1],
                "reason": _text(raw.get("reason")),
            })

    # 文本结构化派生：字段 → 可拆出的派生属性（平台契约是 generation_spec.strategy="derived"）。
    # 只保留来源字段真实存在的建议；编造的字段照旧计入 dropped。
    # 另外按文档口径封顶：低置信度丢弃、每张表最多 3 个字段、每个字段最多 4 条——
    # 模型很爱给几十上百条（实测一次 171 个字段），不封顶画布会被 ƒ 角标糊满。
    DERIVATION_MIN_CONFIDENCE = 0.4
    DERIVATION_FIELDS_PER_TABLE = 3
    DERIVATION_ATTRS_PER_FIELD = 4
    derivation_rows: list[dict[str, Any]] = []
    for raw in _as_list(generated.get("derivations")):
        if not isinstance(raw, Mapping):
            continue
        table_key = resolve_table(raw)
        if table_key is None:
            continue
        field_name = resolve_field(raw, table_key)
        if not field_name:
            continue
        attributes: list[dict[str, Any]] = []
        for item in _as_list(raw.get("attributes")):
            if not isinstance(item, Mapping):
                continue
            name_zh = _text(item.get("name_zh") or item.get("name"))
            if not name_zh:
                continue
            confidence = _confidence(item.get("confidence"))
            if confidence < DERIVATION_MIN_CONFIDENCE:
                continue
            attributes.append({
                "name_zh": name_zh,
                "name_en": _text(item.get("name_en")),
                "rule": _text(item.get("rule") or item.get("how")),
                "expression": _text(item.get("expression")),
                "reason": _text(item.get("reason")),
                "confidence": confidence,
            })
        if not attributes:
            continue
        attributes.sort(key=lambda item: item["confidence"], reverse=True)
        derivation_rows.append({
            "datasource_id": table_key[0],
            "table_name": table_key[1],
            "field_name": field_name,
            "reason": _text(raw.get("reason")),
            "confidence": _confidence(raw.get("confidence")),
            "attributes": attributes[:DERIVATION_ATTRS_PER_FIELD],
        })

    derivations: list[dict[str, Any]] = []
    per_table_count: dict[tuple[int, str], int] = {}
    derivation_rows.sort(key=lambda item: item["confidence"], reverse=True)
    for row in derivation_rows:
        key = (int(row["datasource_id"]), str(row["table_name"]))
        if per_table_count.get(key, 0) >= DERIVATION_FIELDS_PER_TABLE:
            continue
        per_table_count[key] = per_table_count.get(key, 0) + 1
        derivations.append(row)

    summary = {
        "table_count": len(evidence.get("tables") or []),
        "datasource_count": len(evidence.get("datasources") or []),
        "object_candidate_count": len(objects),
        "split_count": len(splits),
        "merge_count": len(merges),
        "ignored_table_count": len(ignored_tables),
        "ignored_field_count": len(ignored_fields),
        "derivation_field_count": len(derivations),
        "derivation_attribute_count": sum(len(item["attributes"]) for item in derivations),
        "dropped_reference_count": len(dropped),
    }
    return {
        "objects": objects,
        "splits": splits,
        "merges": merges,
        "ignored_tables": ignored_tables,
        "ignored_fields": ignored_fields,
        "derivations": derivations,
        "field_rulings": [
            {"datasource_id": key[0], "table_name": key[1], "field_name": key[2], **value}
            for key, value in field_rulings.items()
        ],
        "notes": [_text(item) for item in _as_list(generated.get("notes")) if _text(item)][:10],
        "dropped_references": dropped[:50],
        "summary": summary,
    }


# ── 分批生成与合并 ──────────────────────────────────────────────────────────
# 为什么必须分批（2026-10-01 真机实测）：建议是**逐表（还逐字段）**给结论的，输出 token 与表数近似线性。
# 项目 290（100 张表，证据按 MAX_TABLES 截到 60）单次调用稳定 `finish_reason=length`、output 8000/8000；
# 按 15 张/批仍然会有一半的批被截断（实测 4 批挂 2 批），所以取 8——宁可多花几次调用，
# 也不要"表越多越拿不到建议"。仍然可能有个别批截断，**部分失败必须对调用方可见**
# （`summary.failed_chunk_count`），不能把"只拿到一半"伪装成"模型没给建议"。
ADVICE_TABLES_PER_CALL = 8


def split_evidence_for_advice(
    evidence: Mapping[str, Any], *, tables_per_call: int = ADVICE_TABLES_PER_CALL
) -> list[dict[str, Any]]:
    """**纯函数**：把证据按表分批（每批 `tables_per_call` 张）。

    只切 `tables`：`relations`/`existing_objects`/`datasources` 每批都给，
    这样跨批的外键关系仍能被看见（合并建议时不至于丢掉"这两张表有关系"）。
    表数不超过一批时原样返回**一份**（小项目保持单次调用的老行为）。
    """
    source = dict(evidence or {})
    tables = [item for item in _as_list(source.get("tables")) if isinstance(item, Mapping)]
    size = max(1, int(tables_per_call or ADVICE_TABLES_PER_CALL))
    if len(tables) <= size:
        return [source]
    return [
        {**source, "tables": tables[start : start + size]}
        for start in range(0, len(tables), size)
    ]


def merge_canvas_advice(payloads: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """**纯函数**：把多批建议合并成一份（按键去重，计数不重复累加）。

    去重键：对象候选按 `key`；拆分/合并按（数据源, 表）；忽略表按（数据源, 表）；
    忽略字段与派生字段按（数据源, 表, 字段）；字段裁决同理。
    合并后的 `objects[].tables` 也去重——同一张表被两批都提到时不该出现两次。
    """
    merged: dict[str, Any] = {
        "objects": [],
        "splits": [],
        "merges": [],
        "ignored_tables": [],
        "ignored_fields": [],
        "derivations": [],
        "field_rulings": [],
        "notes": [],
        "dropped_references": [],
    }
    object_index: dict[str, dict[str, Any]] = {}
    seen: dict[str, set] = {key: set() for key in (
        "splits", "merges", "ignored_tables", "ignored_fields", "derivations", "field_rulings",
    )}

    def table_key(item: Mapping[str, Any]) -> tuple[int, str]:
        try:
            datasource_id = int(item.get("datasource_id") or 0)
        except (TypeError, ValueError):
            datasource_id = 0
        return datasource_id, _text(item.get("table_name"))

    for payload in payloads or []:
        if not isinstance(payload, Mapping):
            continue
        for raw in _as_list(payload.get("objects")):
            if not isinstance(raw, Mapping):
                continue
            key = _text(raw.get("key")) or f"candidate_{len(object_index) + 1}"
            if key not in object_index:
                entry = dict(raw)
                entry["key"] = key
                entry["tables"] = []
                entry["fields"] = []
                object_index[key] = entry
                merged["objects"].append(entry)
            entry = object_index[key]
            for item in _as_list(raw.get("tables")):
                if isinstance(item, Mapping) and table_key(item) not in {table_key(row) for row in entry["tables"]}:
                    entry["tables"].append(dict(item))
            for item in _as_list(raw.get("fields")):
                if not isinstance(item, Mapping):
                    continue
                fingerprint = (*table_key(item), _text(item.get("field_name")))
                if fingerprint not in seen["field_rulings"]:
                    seen["field_rulings"].add(fingerprint)
                    entry["fields"].append(dict(item))
                    merged["field_rulings"].append({**dict(item), "object_key": key})
            if not _text(entry.get("name_zh")):
                entry["name_zh"] = _text(raw.get("name_zh"))
            if not entry.get("reasons"):
                entry["reasons"] = list(_as_list(raw.get("reasons")))
        for field in ("splits", "merges"):
            for raw in _as_list(payload.get(field)):
                if not isinstance(raw, Mapping):
                    continue
                fingerprint = table_key(raw)
                if fingerprint in seen[field]:
                    continue
                seen[field].add(fingerprint)
                merged[field].append(dict(raw))
        for field in ("ignored_tables",):
            for raw in _as_list(payload.get(field)):
                if not isinstance(raw, Mapping):
                    continue
                fingerprint = table_key(raw)
                if fingerprint in seen[field]:
                    continue
                seen[field].add(fingerprint)
                merged[field].append(dict(raw))
        for field in ("ignored_fields", "derivations"):
            for raw in _as_list(payload.get(field)):
                if not isinstance(raw, Mapping):
                    continue
                fingerprint = (*table_key(raw), _text(raw.get("field_name")))
                if fingerprint in seen[field]:
                    continue
                seen[field].add(fingerprint)
                merged[field].append(dict(raw))
        for raw in _as_list(payload.get("field_rulings")):
            if not isinstance(raw, Mapping):
                continue
            fingerprint = (*table_key(raw), _text(raw.get("field_name")))
            if fingerprint in seen["field_rulings"]:
                continue
            seen["field_rulings"].add(fingerprint)
            merged["field_rulings"].append(dict(raw))
        for raw in _as_list(payload.get("notes")):
            text = _text(raw)
            if text and text not in merged["notes"]:
                merged["notes"].append(text)
        for raw in _as_list(payload.get("dropped_references")):
            if isinstance(raw, Mapping):
                merged["dropped_references"].append(dict(raw))

    merged["notes"] = merged["notes"][:10]
    merged["dropped_references"] = merged["dropped_references"][:50]
    merged["summary"] = {
        "table_count": sum(int((payload or {}).get("summary", {}).get("table_count") or 0)
                           for payload in payloads or [] if isinstance(payload, Mapping)),
        "datasource_count": max([int((payload or {}).get("summary", {}).get("datasource_count") or 0)
                                 for payload in payloads or [] if isinstance(payload, Mapping)] or [0]),
        "object_candidate_count": len(merged["objects"]),
        "split_count": len(merged["splits"]),
        "merge_count": len(merged["merges"]),
        "ignored_table_count": len(merged["ignored_tables"]),
        "ignored_field_count": len(merged["ignored_fields"]),
        "derivation_field_count": len(merged["derivations"]),
        "derivation_attribute_count": sum(len(item.get("attributes") or []) for item in merged["derivations"]),
        "dropped_reference_count": len(merged["dropped_references"]),
        "chunk_count": len([payload for payload in payloads or [] if isinstance(payload, Mapping)]),
    }
    return merged


def _confidence(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return max(0.0, min(1.0, round(number, 3)))


# ── 生成与缓存 ──────────────────────────────────────────────────────────────
class ManualCanvasAdviceAgent:
    """无工具、无持久化权限的受控生成任务。"""

    def __init__(
        self,
        *,
        gateway: ModelGateway,
        prompt_loader: Callable[[], str] | None = None,
    ) -> None:
        self.gateway = gateway
        self.prompt_loader = prompt_loader or _default_prompt_loader

    async def generate(self, evidence: Mapping[str, Any]) -> dict[str, Any]:
        response = await self.gateway.invoke_text(
            system_prompt=self.prompt_loader(),
            user_prompt=json.dumps(dict(evidence), ensure_ascii=False, sort_keys=True, default=str),
            model_scene="default",
            max_tokens=MAX_OUTPUT_TOKENS,
            temperature=0.1,
            response_format={"type": "json_object"},
            metadata={
                "task": "manual_canvas_advice",
                "agent_role": "manual_modeling_canvas",
                "project_id": evidence.get("project_id"),
                "ontology_id": evidence.get("ontology_id"),
                "table_count": len(evidence.get("tables") or []),
            },
        )
        raw = getattr(response, "raw", None)
        try:
            generated = _json_object(response.content)
        except (json.JSONDecodeError, ValueError) as error:
            # 解析失败必须带上"为什么"：`_json_object` 会截到最后一个 `}`，
            # 被截断的响应因此报成 `Expecting ',' delimiter`，光看这行字判不出是截断还是乱写。
            try:
                usage = extract_model_usage(raw)
            except Exception:  # noqa: BLE001 - 用量拿不到不影响报错本身
                usage = None
            raise AdviceOutputError(
                "建议输出不可用",
                detail={
                    "parse_error": _text(error) or error.__class__.__name__,
                    "finish_reason": str(getattr(usage, "finish_reason", "") or ""),
                    "output_tokens": int(getattr(usage, "output_tokens", 0) or 0),
                    "max_tokens": MAX_OUTPUT_TOKENS,
                    "table_count": len(evidence.get("tables") or []),
                    "content_length": len(str(response.content or "")),
                },
            ) from error
        normalized = normalize_canvas_advice(generated, evidence=evidence)
        normalized["model"] = {
            "provider": _text(getattr(raw, "provider", "")),
            "model": _text(getattr(raw, "model", "")),
            "requested_scene": "default",
            "resolved_scene": _text(getattr(raw, "resolved_scene", "default")) or "default",
        }
        return normalized


async def _redis_client():
    try:
        import redis.asyncio as redis
    except Exception:  # noqa: BLE001 - 没装 redis 客户端时退化为不缓存
        return None
    try:
        return redis.from_url(settings.REDIS_URL, decode_responses=True)
    except Exception as error:  # noqa: BLE001
        logger.warning("画布建议缓存不可用: %s", error)
        return None


def _cache_key(*, project_id: int, fingerprint: str) -> str:
    return f"datagov:manual-canvas-advice:{int(project_id)}:{fingerprint}"


async def _read_cache(*, project_id: int, fingerprint: str) -> dict[str, Any] | None:
    client = await _redis_client()
    if client is None:
        return None
    try:
        raw = await client.get(_cache_key(project_id=project_id, fingerprint=fingerprint))
        if not raw:
            return None
        payload = json.loads(raw)
        return payload if isinstance(payload, dict) else None
    except Exception as error:  # noqa: BLE001
        logger.warning("读取画布建议缓存失败: %s", error)
        return None
    finally:
        try:
            await client.aclose()
        except Exception:  # noqa: BLE001
            pass


async def _write_cache(*, project_id: int, fingerprint: str, payload: Mapping[str, Any]) -> None:
    client = await _redis_client()
    if client is None:
        return
    try:
        await client.set(
            _cache_key(project_id=project_id, fingerprint=fingerprint),
            json.dumps(dict(payload), ensure_ascii=False, default=str),
            ex=CACHE_TTL_SECONDS,
        )
    except Exception as error:  # noqa: BLE001
        logger.warning("写入画布建议缓存失败: %s", error)
    finally:
        try:
            await client.aclose()
        except Exception:  # noqa: BLE001
            pass


async def advise_manual_canvas(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_ids: Sequence[int] | None = None,
    force: bool = False,
    allow_generate: bool = True,
    gateway: ModelGateway | None = None,
    prompt_loader: Callable[[], str] | None = None,
) -> dict[str, Any]:
    """取画布建议：命中指纹缓存直接返回；`allow_generate=False` 时只读缓存不烧模型。"""
    evidence = await collect_canvas_evidence(
        db, project_id=int(project_id), datasource_ids=datasource_ids
    )
    if not evidence["tables"]:
        return {"success": False, "error": "当前项目没有可分析的表结构，请先执行「识别结构」"}
    fingerprint = build_evidence_fingerprint(evidence)
    if not force:
        cached = await _read_cache(project_id=int(project_id), fingerprint=fingerprint)
        if cached:
            return {**cached, "cached": True, "fingerprint": fingerprint}
    if not allow_generate:
        return {
            "success": True,
            "engine": ENGINE_KEY,
            "cached": False,
            "fingerprint": fingerprint,
            "advice": None,
            "evidence_summary": {
                "datasource_count": len(evidence["datasources"]),
                "table_count": len(evidence["tables"]),
                "relation_count": len(evidence["relations"]),
                "existing_object_count": len(evidence["existing_objects"]),
                "truncated_table_count": evidence.get("truncated_table_count", 0),
            },
        }
    agent = ManualCanvasAdviceAgent(
        gateway=gateway or ModelGateway(db), prompt_loader=prompt_loader
    )
    # 分批生成（表一多单次输出必然写不完，实测 60 张表稳定撞 8000 token 上限）：
    # 每批独立归一化（引用按本批证据校验），再合并成一份；**部分失败也要如实带出来**。
    chunks = split_evidence_for_advice(evidence)
    results: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    for index, chunk in enumerate(chunks):
        try:
            results.append(await agent.generate(chunk))
        except AdviceOutputError as error:
            # 输出不可用（截断 / 乱写 JSON）：把"下一步做什么"直接给出来，别把 json 库的原文丢给用户
            code, message = describe_advice_failure(error.detail)
            logger.warning("画布建议输出不可用(%s) 第 %s/%s 批: %s", code, index + 1, len(chunks), error.detail)
            failures.append({"chunk": index + 1, "error_code": code, "error": message})
        except Exception as error:  # noqa: BLE001 - 生成失败要把原因交给用户，不静默降级
            logger.warning("画布建议生成失败 第 %s/%s 批: %s", index + 1, len(chunks), error)
            failures.append({
                "chunk": index + 1,
                "error_code": "advice_generation_failed",
                "error": _text(error) or error.__class__.__name__,
            })
    if not results:
        first = failures[0]
        return {
            "success": False,
            "engine": ENGINE_KEY,
            "fingerprint": fingerprint,
            "error": first["error"],
            "error_code": first["error_code"],
            "error_detail": {"chunk_count": len(chunks), "failures": failures},
        }
    advice = merge_canvas_advice(results)
    advice["summary"]["failed_chunk_count"] = len(failures)
    if failures:
        advice["summary"]["failed_chunks"] = failures
    payload = {
        "success": True,
        "engine": ENGINE_KEY,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "evidence_summary": {
            "datasource_count": len(evidence["datasources"]),
            "table_count": len(evidence["tables"]),
            "relation_count": len(evidence["relations"]),
            "existing_object_count": len(evidence["existing_objects"]),
            "truncated_table_count": evidence.get("truncated_table_count", 0),
        },
        **advice,
    }
    await _write_cache(project_id=int(project_id), fingerprint=fingerprint, payload=payload)
    return {**payload, "cached": False, "fingerprint": fingerprint}


__all__ = [
    "ADVICE_TABLES_PER_CALL",
    "ENGINE_KEY",
    "AdviceOutputError",
    "ManualCanvasAdviceAgent",
    "advise_manual_canvas",
    "build_evidence_fingerprint",
    "collect_canvas_evidence",
    "describe_advice_failure",
    "merge_canvas_advice",
    "normalize_canvas_advice",
    "split_evidence_for_advice",
]
