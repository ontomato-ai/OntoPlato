"""显式转换建议：把「加明确的类型/日期转换」从一句文案变成**可执行、可验证**的动作。

用户口径（2026-10-11）：类型冲突有两条出路 —— ① 按源字段类型修正属性类型（已实现，默认、可自愈）；
② 加显式转换（文件源物理存储是文本，写进时间/数值目标必须显式转换，见
`source_representation_requires_transform`）。本轮把 ② 补上：

- **确定性推断**：拿列的真实样本值，逐个候选格式试，选**覆盖全部非空样本**的那个
  （不做 LLM 猜测；推不出来就如实说"推不出"，列出各候选的失败样例）；
- **落盘走既有通道**：改的是映射定义的 `semantic_mapping`（`mapping_type=date_format` +
  `input_format`），经 `save_mapping_definitions` 的既有校验 + 自动编译规则链路写入；
- 结果带 `coverage`/`failures`/`samples`，用户与 AI 都能看到"这个转换凭什么成立"。
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Iterable, Mapping

from sqlalchemy import select

logger = logging.getLogger(__name__)

# 候选源日期格式（顺序=优先级；Excel 导出的中文/ISO 格式都在里面）
DATE_INPUT_FORMATS = (
    "%Y-%m-%d",
    "%Y/%m/%d",
    "%Y.%m.%d",
    "%Y%m%d",
    "%Y-%m-%d %H:%M:%S",
    "%Y/%m/%d %H:%M:%S",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y/%m/%d %H:%M",
    "%d/%m/%Y",
    "%m/%d/%Y",
)


def _text(value: Any) -> str:
    return str(value or "").strip()


def _parses_with_format(value: str, fmt: str) -> bool:
    try:
        datetime.strptime(value, fmt)
        return True
    except (TypeError, ValueError):
        return False


def _parses_as_number(value: str) -> bool:
    try:
        float(value.replace(",", ""))
        return True
    except (TypeError, ValueError):
        return False


def infer_explicit_transform(
    *,
    target_type: Any,
    samples: Iterable[Any],
    source_kind: str = "",
) -> dict[str, Any]:
    """按**样本全量覆盖**推断一个显式转换；推不出来就如实回报（不猜）。"""

    from services.source_type_adjudication import semantic_family

    family = semantic_family(target_type)
    values = [_text(item) for item in (samples or []) if item is not None and _text(item)]
    base = {
        "target_type": _text(target_type),
        "target_family": family,
        "source_kind": _text(source_kind),
        "sample_count": len(values),
        "samples": values[:8],
    }
    if not values:
        return {**base, "transform": None, "reason": "no_samples", "message": "该列没有可用样本，无法验证转换。"}

    if family in ("date", "timestamp"):
        candidates: list[dict[str, Any]] = []
        for fmt in DATE_INPUT_FORMATS:
            failures = [value for value in values if not _parses_with_format(value, fmt)]
            candidates.append({"input_format": fmt, "failure_count": len(failures), "failures": failures[:5]})
            if not failures:
                output_format = "%Y-%m-%d" if family == "date" else "%Y-%m-%d %H:%M:%S"
                return {
                    **base,
                    "transform": "date_format",
                    "input_format": fmt,
                    "output_format": output_format,
                    "coverage": 1.0,
                    "failures": [],
                    "candidates": candidates[:3],
                    "message": f"全部 {len(values)} 个样本都能按 {fmt} 解析，建议用 date_format。",
                }
        return {
            **base,
            "transform": None,
            "reason": "no_date_format_covers_all_samples",
            "coverage": 0.0,
            "failures": candidates[0]["failures"] if candidates else [],
            "candidates": candidates,
            "message": "没有任何候选日期格式能覆盖全部非空样本（存在脏值或混合格式），需要人工/AI 给清洗规则。",
        }

    if family == "numeric":
        failures = [value for value in values if not _parses_as_number(value)]
        if not failures:
            return {
                **base,
                "transform": "type_cast",
                "coverage": 1.0,
                "failures": [],
                "message": f"全部 {len(values)} 个样本都能解析为数值，建议用 type_cast。",
            }
        return {
            **base,
            "transform": None,
            "reason": "numeric_cast_failed_on_samples",
            "coverage": (len(values) - len(failures)) / len(values),
            "failures": failures[:5],
            "message": f"{len(failures)}/{len(values)} 个样本无法解析为数值（如 {'、'.join(failures[:3])}）。",
        }

    return {
        **base,
        "transform": None,
        "reason": f"unsupported_target_family:{family or 'unknown'}",
        "message": "该目标类型族没有可自动推断的显式转换，请走规则画布定义转换步骤。",
    }


async def _load_column_samples(
    db: Any,
    *,
    datasource_id: int,
    table_name: str,
    field_name: str,
    limit: int = 200,
) -> list[str]:
    """取该列的真实样本值（文件源行数据全量落库）。"""

    from sqlalchemy import cast
    from sqlalchemy.dialects.postgresql import JSONB

    from app.models import DatasourceRow

    value = cast(DatasourceRow.row_data, JSONB)[field_name].astext
    rows = (
        await db.execute(
            select(value)
            .where(
                DatasourceRow.datasource_id == int(datasource_id),
                DatasourceRow.table_name == table_name,
                DatasourceRow.row_state == "active",
                value.isnot(None),
            )
            .limit(max(1, min(int(limit or 200), 1000)))
        )
    ).all()
    return [_text(row[0]) for row in rows if _text(row[0])]


async def advise_transform_for_mapping(
    db: Any,
    *,
    project_id: int,
    mapping: Any,
) -> dict[str, Any]:
    """针对一条映射给出显式转换建议（读侧，不改任何数据）。"""

    from app.services.mapping_rule_canvas_service import mapping_rule_canvas_service

    sources = mapping_rule_canvas_service._mapping_source_fields(mapping) or []
    if len(sources) != 1:
        return {
            "mapping_definition_id": _text(getattr(mapping, "mapping_key", "")),
            "transform": None,
            "reason": "not_a_single_source_mapping",
            "message": "只有单来源映射才能自动给出显式转换建议；多来源请走规则画布。",
        }
    source = sources[0]
    datasource_id = int(source.get("datasource_id") or 0)
    table_name = _text(source.get("table_name"))
    field_name = _text(source.get("field_name"))
    raw_payload = getattr(mapping, "raw_payload", None)
    payload = raw_payload if isinstance(raw_payload, Mapping) else {}
    target = payload.get("target") if isinstance(payload.get("target"), Mapping) else {}
    target_type = _text(target.get("target_type_final") or target.get("target_type_draft"))
    samples = await _load_column_samples(
        db, datasource_id=datasource_id, table_name=table_name, field_name=field_name
    )
    advice = infer_explicit_transform(
        target_type=target_type, samples=samples, source_kind=_text(source.get("datasource_type"))
    )
    return {"mapping_definition_id": _text(getattr(mapping, "mapping_key", "")), **advice}


async def apply_transform_to_mapping(
    db: Any,
    *,
    project_id: int,
    ontology_id: int,
    mapping_key: str,
    updated_by: str = "system",
) -> dict[str, Any]:
    """把建议的显式转换**落盘**到映射定义（走既有 `save_mapping_definitions` 校验 + 自动编译）。"""

    from app.models import OntologyFieldMapping
    from services.ontology_repository import OntologyRepository
    from app.services.ontology_mapping_service import ontology_mapping_service

    mapping = (
        await db.execute(
            select(OntologyFieldMapping).where(
                OntologyFieldMapping.project_id == int(project_id),
                OntologyFieldMapping.mapping_key == mapping_key,
            )
        )
    ).scalars().first()
    if mapping is None:
        return {"status": "not_found", "mapping_definition_id": mapping_key}
    advice = await advise_transform_for_mapping(db, project_id=project_id, mapping=mapping)
    if not advice.get("transform"):
        return {"status": "no_transform", "advice": advice}
    listed = await OntologyRepository(db).list_field_mappings(
        project_id=int(project_id), ontology_id=int(ontology_id or 0)
    )
    definitions = [
        item
        for item in (listed.get("mapping_definitions") or [])
        if _text(item.get("id") or item.get("mapping_key")) == mapping_key
    ]
    if not definitions:
        return {"status": "definition_not_found", "advice": advice}
    definition = dict(definitions[0])
    semantic = dict(definition.get("semantic_mapping") or {})
    semantic["mapping_type"] = advice["transform"]
    if advice["transform"] == "date_format":
        semantic["input_format"] = advice.get("input_format")
        semantic["output_format"] = advice.get("output_format")
    semantic["is_manual"] = True
    semantic["reasoning_summary"] = (
        f"按样本全量验证的显式转换（{advice['transform']}"
        + (f"，输入格式 {advice.get('input_format')}" if advice.get("input_format") else "")
        + f"；覆盖 {advice.get('sample_count')} 个样本）"
    )
    definition["semantic_mapping"] = semantic
    from app.schemas.field_mapping import MappingDefinition

    try:
        saved = await ontology_mapping_service.save_mapping_definitions(
            db,
            int(project_id),
            [MappingDefinition(**definition)],
            updated_by=updated_by,
            ontology_id=int(ontology_id or 0),
        )
    except Exception as exc:  # noqa: BLE001 —— 校验不过就如实回报，让用户看到原因
        logger.warning("[TransformAdvice] 写入显式转换失败：%s", exc)
        return {"status": "rejected", "advice": advice, "error": str(exc)}
    return {
        "status": "applied",
        "mapping_definition_id": mapping_key,
        "transform": advice["transform"],
        "input_format": advice.get("input_format"),
        "advice": advice,
        "saved_count": len(saved),
    }
