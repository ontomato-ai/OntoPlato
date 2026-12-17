"""Validate Agent-selected Excel semantic evidence and apply it atomically."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import re
from typing import Any, Iterable
import unicodedata

from openpyxl.utils.cell import get_column_letter, range_boundaries


class ExcelSemanticEvidenceError(ValueError):
    """A structured, user-correctable evidence binding failure."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _text(value: Any) -> str:
    if value is None:
        return ""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", str(value))).strip()


def _canonical_ref(raw_ref: Any) -> dict[str, str]:
    if not isinstance(raw_ref, dict):
        raise ExcelSemanticEvidenceError(
            "invalid_semantic_evidence_ref", "evidence_refs 中的每一项必须是对象"
        )
    sheet_name = _text(raw_ref.get("sheet_name"))
    cell = _text(raw_ref.get("cell"))
    cell_range = _text(raw_ref.get("range"))
    if not sheet_name or bool(cell) == bool(cell_range):
        raise ExcelSemanticEvidenceError(
            "invalid_semantic_evidence_ref",
            "语义依据必须提供 sheet_name，并且 cell/range 必须且只能提供一个",
        )
    try:
        min_col, min_row, max_col, max_row = range_boundaries(cell or cell_range)
    except ValueError as exc:
        raise ExcelSemanticEvidenceError(
            "invalid_semantic_evidence_ref", f"无效的 Excel 单元格或区域：{cell or cell_range}"
        ) from exc
    if min_col < 1 or min_row < 1 or max_col < min_col or max_row < min_row:
        raise ExcelSemanticEvidenceError(
            "invalid_semantic_evidence_ref", f"无效的 Excel 单元格或区域：{cell or cell_range}"
        )
    return {"sheet_name": sheet_name, "cell" if cell else "range": cell or cell_range}


class _WorkbookReader:
    def __init__(self, file_path: str):
        self.file_path = file_path
        self.workbook = None
        self.frames: dict[str, Any] | None = None

    def __enter__(self) -> "_WorkbookReader":
        if Path(self.file_path).suffix.casefold() == ".xls":
            try:
                import pandas as pd
            except Exception as exc:  # pragma: no cover - runtime dependency
                raise ExcelSemanticEvidenceError(
                    "invalid_semantic_evidence_ref", "缺少 pandas/xlrd，无法读取 Excel 依据"
                ) from exc
            self.frames = pd.read_excel(self.file_path, sheet_name=None, header=None)
        else:
            try:
                from services.connectors.smart_excel import load_streaming_xlsx_workbook

                self.workbook = load_streaming_xlsx_workbook(self.file_path, data_only=True)
            except Exception as exc:
                raise ExcelSemanticEvidenceError(
                    "invalid_semantic_evidence_ref", f"无法读取 Excel 依据文件：{exc}"
                ) from exc
        return self

    def __exit__(self, *_args: Any) -> None:
        if self.workbook is not None:
            self.workbook.close()

    def grid(self, raw_ref: Any) -> tuple[dict[str, str], list[list[str]]]:
        ref = _canonical_ref(raw_ref)
        coordinate = ref.get("cell") or ref["range"]
        min_col, min_row, max_col, max_row = range_boundaries(coordinate)
        sheet_name = ref["sheet_name"]
        rows: list[list[Any]] = []
        if self.frames is not None:
            frame = self.frames.get(sheet_name)
            if frame is None or max_row > len(frame.index) or max_col > len(frame.columns):
                raise ExcelSemanticEvidenceError(
                    "invalid_semantic_evidence_ref",
                    f"语义依据位置不存在或越界：{sheet_name}!{coordinate}",
                )
            for row in range(min_row - 1, max_row):
                values: list[Any] = []
                for column in range(min_col - 1, max_col):
                    value = frame.iat[row, column]
                    try:
                        import pandas as pd

                        if pd.isna(value):
                            value = None
                    except (TypeError, ValueError):
                        pass
                    values.append(value)
                rows.append(values)
        else:
            if self.workbook is None or sheet_name not in self.workbook.sheetnames:
                raise ExcelSemanticEvidenceError(
                    "invalid_semantic_evidence_ref", f"语义依据 Sheet 不存在：{sheet_name}"
                )
            worksheet = self.workbook[sheet_name]
            if max_row > int(worksheet.max_row or 0) or max_col > int(worksheet.max_column or 0):
                raise ExcelSemanticEvidenceError(
                    "invalid_semantic_evidence_ref",
                    f"语义依据位置不存在或越界：{sheet_name}!{coordinate}",
                )
            for row in worksheet.iter_rows(
                min_row=min_row,
                max_row=max_row,
                min_col=min_col,
                max_col=max_col,
                values_only=True,
            ):
                rows.append(list(row))
        return ref, [[_text(value) for value in row] for row in rows]

    def values(self, raw_ref: Any) -> tuple[dict[str, str], list[str]]:
        ref, rows = self.grid(raw_ref)
        normalized = [value for row in rows for value in row if value]
        if not normalized:
            coordinate = ref.get("cell") or ref["range"]
            raise ExcelSemanticEvidenceError(
                "invalid_semantic_evidence_ref",
                f"语义依据位置为空：{ref['sheet_name']}!{coordinate}",
            )
        return ref, normalized


@dataclass
class _Operation:
    target: dict[str, Any]
    target_id: str
    property_name: str
    value: str
    evidence_refs: list[dict[str, str]]


def _semantic_properties(binding: dict[str, Any]) -> Iterable[tuple[str, dict[str, Any]]]:
    for property_name in ("display_name", "semantic_description"):
        value = binding.get(property_name)
        if value is not None:
            if not isinstance(value, dict):
                raise ExcelSemanticEvidenceError(
                    "invalid_semantic_evidence_ref", f"{property_name} 依据必须是对象"
                )
            yield property_name, value


def _validate_claim(reader: _WorkbookReader, raw_claim: dict[str, Any]) -> tuple[str, list[dict[str, str]]]:
    value = _text(raw_claim.get("value"))
    refs = raw_claim.get("evidence_refs")
    if not value or not isinstance(refs, list) or not refs:
        raise ExcelSemanticEvidenceError(
            "invalid_semantic_evidence_ref", "语义依据必须提供非空 value 和 evidence_refs"
        )
    canonical_refs: list[dict[str, str]] = []
    source_values: list[str] = []
    for raw_ref in refs:
        ref, values = reader.values(raw_ref)
        canonical_refs.append(ref)
        source_values.extend(values)
    if value not in source_values and value != " ".join(source_values):
        locations = ", ".join(
            f"{item['sheet_name']}!{item.get('cell') or item.get('range')}"
            for item in canonical_refs
        )
        raise ExcelSemanticEvidenceError(
            "invalid_semantic_evidence_ref",
            f"声明的语义值与原文件依据不一致：{value}（{locations}）",
        )
    return value, canonical_refs


def _append_operation(
    operations: dict[tuple[str, str, str], _Operation],
    *,
    kind: str,
    target: dict[str, Any],
    target_id: str,
    property_name: str,
    value: str,
    evidence_refs: list[dict[str, str]],
) -> None:
    key = (kind, target_id.casefold(), property_name)
    existing = operations.get(key)
    if existing is not None and existing.value != value:
        raise ExcelSemanticEvidenceError(
            "semantic_evidence_conflict",
            f"同一语义目标存在冲突来源：{target_id}.{property_name}",
        )
    if existing is None:
        operations[key] = _Operation(
            target, target_id, property_name, value, evidence_refs
        )
        return
    for ref in evidence_refs:
        if ref not in existing.evidence_refs:
            existing.evidence_refs.append(ref)


def _apply_aligned_semantic_region(
    reader: _WorkbookReader,
    decisions: list[dict[str, Any]],
    raw_plan: dict[str, Any],
    operations: dict[tuple[str, str, str], _Operation],
) -> None:
    if raw_plan.get("mapping") != "aligned_columns":
        raise ExcelSemanticEvidenceError(
            "invalid_semantic_evidence_ref",
            "当前仅支持 mapping=aligned_columns 的紧凑语义区域",
        )
    property_name = {
        "column_display_names": "display_name",
        "column_semantic_descriptions": "semantic_description",
    }.get(_text(raw_plan.get("kind")))
    if not property_name:
        raise ExcelSemanticEvidenceError(
            "invalid_semantic_evidence_ref",
            "aligned_columns 仅支持字段中文名或字段定义区域",
        )

    source_sheet = _text(raw_plan.get("sheet_name"))
    target_sheet = _text(raw_plan.get("target_sheet_name")) or source_sheet
    region = raw_plan.get("region")
    if not isinstance(region, dict) or not _text(region.get("range")):
        raise ExcelSemanticEvidenceError(
            "invalid_semantic_evidence_ref", "语义区域必须提供 region.range"
        )
    coordinate = _text(region.get("range"))
    min_col, min_row, max_col, max_row = range_boundaries(coordinate)
    if min_row != max_row:
        raise ExcelSemanticEvidenceError(
            "invalid_semantic_evidence_ref",
            "aligned_columns 语义区域必须是单行区域",
        )
    ref, rows = reader.grid({"sheet_name": source_sheet, "range": coordinate})
    values = rows[0] if rows else []

    matching_decisions = [
        decision
        for decision in decisions
        if isinstance(decision, dict)
        and decision.get("include_as_table") is not False
        and target_sheet.casefold()
        in {
            _text(decision.get(key)).casefold()
            for key in ("sheet_name", "table_ref", "table_name")
            if _text(decision.get(key))
        }
    ]
    if len(matching_decisions) != 1:
        raise ExcelSemanticEvidenceError(
            "invalid_semantic_evidence_target",
            f"aligned_columns 目标 Sheet 不存在或不唯一：{target_sheet}",
        )

    applied_count = 0
    for column in matching_decisions[0].get("columns") or []:
        if not isinstance(column, dict):
            continue
        source_ref = column.get("source_ref")
        source_ref = source_ref if isinstance(source_ref, dict) else {}
        try:
            column_index = int(source_ref.get("column_index"))
        except (TypeError, ValueError):
            continue
        if column_index < min_col or column_index > max_col:
            continue
        value = values[column_index - min_col] if column_index - min_col < len(values) else ""
        if not value:
            continue
        target_id = _text(source_ref.get("physical_key"))
        if not target_id:
            raise ExcelSemanticEvidenceError(
                "invalid_semantic_evidence_target",
                f"字段缺少 canonical physical_key：{column.get('name') or column_index}",
            )
        cell = f"{get_column_letter(column_index)}{min_row}"
        _append_operation(
            operations,
            kind="fields",
            target=column,
            target_id=target_id,
            property_name=property_name,
            value=value,
            evidence_refs=[{"sheet_name": ref["sheet_name"], "cell": cell}],
        )
        applied_count += 1
    if not applied_count:
        raise ExcelSemanticEvidenceError(
            "invalid_semantic_evidence_target",
            f"语义区域未匹配任何物理列：{source_sheet}!{coordinate}",
        )


def _unique_target(index: dict[str, list[dict[str, Any]]], keys: Iterable[str], label: str) -> dict[str, Any]:
    candidates: list[dict[str, Any]] = []
    seen: set[int] = set()
    for key in keys:
        for candidate in index.get(_text(key).casefold(), []):
            if id(candidate) not in seen:
                seen.add(id(candidate))
                candidates.append(candidate)
    if len(candidates) != 1:
        raise ExcelSemanticEvidenceError(
            "invalid_semantic_evidence_target",
            f"语义依据目标不存在或不唯一：{label}",
        )
    return candidates[0]


def _build_target_indexes(decisions: list[dict[str, Any]]) -> tuple[dict, dict, dict]:
    fields: dict[str, list[dict[str, Any]]] = {}
    tables: dict[str, list[dict[str, Any]]] = {}
    relationships: dict[str, list[dict[str, Any]]] = {}

    def add(index: dict, key: Any, target: dict[str, Any]) -> None:
        normalized = _text(key).casefold()
        if normalized:
            index.setdefault(normalized, []).append(target)

    for decision in decisions:
        if not isinstance(decision, dict) or decision.get("include_as_table") is False:
            continue
        for key in (decision.get("table_name"), decision.get("table_ref"), decision.get("sheet_name")):
            add(tables, key, decision)
        for column in decision.get("columns") or []:
            if not isinstance(column, dict):
                continue
            source_ref = column.get("source_ref")
            source_ref = source_ref if isinstance(source_ref, dict) else {}
            add(fields, source_ref.get("physical_key"), column)
        for relation in decision.get("foreign_keys") or []:
            if not isinstance(relation, dict):
                continue
            add(relationships, relation.get("relation_name"), relation)
            endpoint_key = "|".join(
                _text(relation.get(name))
                for name in ("source_table", "source_column", "target_table", "target_column")
            )
            add(relationships, endpoint_key, relation)
    return fields, tables, relationships


def _resolve_target(
    kind: str,
    raw_target: Any,
    fields: dict,
    tables: dict,
    relationships: dict,
) -> tuple[dict[str, Any], str]:
    if not isinstance(raw_target, dict):
        raise ExcelSemanticEvidenceError(
            "invalid_semantic_evidence_target", "语义依据 target 必须是对象"
        )
    if kind == "fields":
        physical_key = _text(raw_target.get("physical_key"))
        return _unique_target(fields, [physical_key], physical_key), physical_key
    if kind == "table":
        keys = [raw_target.get("table_name"), raw_target.get("table_ref"), raw_target.get("sheet_name")]
        label = next((_text(key) for key in keys if _text(key)), "")
        return _unique_target(tables, keys, label), label
    relation_name = _text(raw_target.get("relation_name"))
    if relation_name:
        return _unique_target(relationships, [relation_name], relation_name), relation_name
    endpoint_key = "|".join(
        _text(raw_target.get(name))
        for name in ("source_table", "source_column", "target_table", "target_column")
    )
    return _unique_target(relationships, [endpoint_key], endpoint_key), endpoint_key


def _stamp_provenance(target: dict[str, Any], properties: dict[str, dict[str, Any]]) -> None:
    refs: list[dict[str, str]] = []
    digest_payload: list[dict[str, Any]] = []
    for property_name in sorted(properties):
        item = properties[property_name]
        target[property_name] = item["value"]
        if property_name == "display_name":
            target["semantic_name"] = item["value"]
        elif "table_name" in target:
            target["table_comment"] = item["value"]
        else:
            target["comment"] = item["value"]
        for ref in item["evidence_refs"]:
            if ref not in refs:
                refs.append(ref)
        digest_payload.append({
            "property": property_name,
            "value": item["value"],
            "evidence_refs": item["evidence_refs"],
        })
    target["semantic_origin"] = "source_material"
    target["semantic_source_properties"] = sorted(properties)
    target["semantic_evidence_refs"] = refs
    target["semantic_source_digest"] = sha256(
        json.dumps(digest_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def apply_excel_semantic_evidence(
    file_path: str,
    layout_decisions: list[dict[str, Any]],
    semantic_evidence_plan: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Validate every binding against the workbook, then apply all updates."""

    updated = deepcopy(layout_decisions or [])
    fields, tables, relationships = _build_target_indexes(updated)
    operations: dict[tuple[str, str, str], _Operation] = {}
    with _WorkbookReader(file_path) as reader:
        for raw_plan in semantic_evidence_plan or []:
            if not isinstance(raw_plan, dict):
                raise ExcelSemanticEvidenceError(
                    "invalid_semantic_evidence_ref",
                    "semantic_evidence_plan 的每一项必须是对象",
                )
            _apply_aligned_semantic_region(reader, updated, raw_plan, operations)
        for decision in updated:
            bindings = decision.get("evidence_bindings") if isinstance(decision, dict) else None
            if bindings is None:
                continue
            if not isinstance(bindings, dict):
                raise ExcelSemanticEvidenceError(
                    "invalid_semantic_evidence_ref", "evidence_bindings 必须是对象"
                )
            for kind in ("fields", "table", "relationships"):
                raw_bindings = bindings.get(kind) or []
                if not isinstance(raw_bindings, list):
                    raise ExcelSemanticEvidenceError(
                        "invalid_semantic_evidence_ref", f"evidence_bindings.{kind} 必须是数组"
                    )
                for binding in raw_bindings:
                    if not isinstance(binding, dict):
                        raise ExcelSemanticEvidenceError(
                            "invalid_semantic_evidence_ref", f"evidence_bindings.{kind} 的条目必须是对象"
                        )
                    target, target_id = _resolve_target(
                        kind, binding.get("target"), fields, tables, relationships
                    )
                    properties = list(_semantic_properties(binding))
                    if not properties:
                        raise ExcelSemanticEvidenceError(
                            "invalid_semantic_evidence_ref", "语义依据至少提供 display_name 或 semantic_description"
                        )
                    for property_name, raw_claim in properties:
                        value, refs = _validate_claim(reader, raw_claim)
                        _append_operation(
                            operations,
                            kind=kind,
                            target=target,
                            target_id=target_id,
                            property_name=property_name,
                            value=value,
                            evidence_refs=refs,
                        )

    grouped: dict[int, tuple[dict[str, Any], dict[str, dict[str, Any]]]] = {}
    for operation in operations.values():
        _, properties = grouped.setdefault(id(operation.target), (operation.target, {}))
        properties[operation.property_name] = {
            "value": operation.value,
            "evidence_refs": operation.evidence_refs,
        }
    for target, properties in grouped.values():
        _stamp_provenance(target, properties)
    return updated
