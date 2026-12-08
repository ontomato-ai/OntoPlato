"""Deterministic extraction and persistence for Excel structure materials.

Structure materials are data dictionaries, table catalogs, relationship notes,
and business-question sheets. They are evidence for business Excel sources,
not business tables themselves.
"""

from __future__ import annotations

from copy import deepcopy
from functools import lru_cache
from hashlib import sha256
import os
import re
from pathlib import Path
from typing import Any
import unicodedata

from services.connectors.smart_excel import load_streaming_xlsx_workbook


STRUCTURE_MATERIAL_SOURCE_KIND = "structure_material"
_AUXILIARY_ROLES = {
    "table_catalog",
    "field_dictionary",
    "relationship_evidence",
    "question_evidence",
}
_TYPE_TOKENS = {
    "string", "str", "text", "varchar", "char", "nvarchar", "nchar",
    "integer", "int", "bigint", "smallint", "tinyint", "long",
    "float", "double", "decimal", "numeric", "number", "real",
    "boolean", "bool", "date", "datetime", "timestamp", "time",
    "json", "object", "array", "uuid", "binary", "blob",
}


def _text(value: Any) -> str:
    if value is None:
        return ""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", str(value))).strip()


def _key(value: Any) -> str:
    value = _text(value).casefold()
    return re.sub(r"[\s_\-./\\:：,，;；|()（）\[\]{}]+", "", value)


def _technical(value: Any) -> bool:
    value = _text(value)
    return bool(value) and bool(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_$.-]*", value))


def _column_letter(index: int) -> str:
    result = ""
    while index > 0:
        index, remainder = divmod(index - 1, 26)
        result = chr(65 + remainder) + result
    return result or "A"


def _header_aliases() -> dict[str, set[str]]:
    return {
        "table": {
            "表名", "表英文名", "表技术名", "对象英文名", "对象名",
            "贴源表英文名称", "贴源表英文名", "来源表英文名称", "来源表英文名",
            "来源表技术名称", "来源表技术名", "源表英文名称", "源表英文名",
            "tablename", "table_name", "table", "source_table", "from_table",
        },
        "table_display": {
            "中文名", "表中文名", "表名称", "表语义名", "对象中文名",
            "贴源表中文名称", "贴源表中文名", "来源表中文名称", "来源表中文名",
            "源表中文名称", "源表中文名",
            "displayname", "display_name", "table_display_name", "source_label",
        },
        "table_comment": {
            "表备注", "表说明", "表注释", "对象注释", "表定义", "table_comment",
            "table_description", "description",
        },
        "field": {
            "字段", "字段名", "字段英文名", "列名", "列英文名", "属性英文名",
            "字段英文名称", "数据项英文名称", "数据项英文名", "列英文名称",
            "field", "field_name", "column", "column_name", "col_name", "source_column",
        },
        "field_display": {
            "字段中文名", "字段名称", "字段语义名", "列中文名", "属性中文名",
            "字段中文名称", "数据项中文名称", "数据项中文名", "列中文名称",
            "field_display_name", "display_name", "semantic_name", "source_label",
        },
        "type": {
            "字段类型", "数据类型", "字段数据类型", "类型", "data_type", "field_type",
            "数据长度", "字段长度", "column_type", "datatype", "type",
        },
        "description": {
            "字段说明", "字段释义", "字段定义", "字段注释", "业务含义", "备注", "注释",
            "comment", "description", "semantic_description", "meaning",
        },
        "question": {"问题", "业务问题", "问题范式", "典型问题", "query", "question"},
        "question_description": {"问题描述", "问题说明", "描述"},
        "ordinal": {"序号", "编号", "顺序号", "序列号"},
        "primary_key": {"是否主键", "是是主键", "主键标识", "主键"},
        "nullable": {"是否为空", "是是为空", "允许为空", "可为空"},
        "required": {"是否非空", "不可为空", "非空标识"},
        "unique": {"是否唯一", "唯一标识", "唯一性"},
        "field_relationship": {
            "字段关联关系", "字段关系", "数据关系", "关联关系", "字段引用关系",
        },
        "source": {"原表", "原表名", "source_table", "from_table"},
        "target": {"目标表", "目标表名", "target_table", "to_table"},
    }


def _header_map(row: list[Any]) -> dict[str, int]:
    """把一行单元格映射成 {别名类型: 列下标}。

    **性能（2026-11-02 实测，100 Sheet × 80 列模板夹具）**：旧实现对每个单元格
    都重新计算全部 ~130 个别名的 `_key`（每个 alias 一次 `re.sub` + NFKC +
    casefold），`classify_excel_snapshots` 因此产生 **1.07 亿次 `_key` 调用 /
    2.15 亿次 `re.sub`**，单次分类 158s；而模板接入流水线里同一份工作簿会被分类
    4 次（parse_workbook / 格式校验 / 结构写入的布局计划 / 结构写入内部语义材料），
    合计约 665s——这是 844s 总耗时的主要构成。

    这里把「别名 → 归一化键」预计算成模块级缓存（别名表本身是纯常量），每个
    单元格只做 1 次 `_key`，再用字典命中代替 16×N 次别名重算。一个归一化别名
    可能同时命中多个 kind（如 `display_name` 同时属于 table_display / field_display），
    所以值保留 kind 元组，命中后逐个写入，语义与旧实现逐字等价。
    """
    alias_kinds = _header_alias_kind_map()
    result: dict[str, int] = {}
    for index, value in enumerate(row):
        normalized = _key(value)
        if not normalized:
            continue
        for kind in alias_kinds.get(normalized, ()):
            if kind not in result:
                result[kind] = index
    return result


@lru_cache(maxsize=1)
def _header_alias_kind_map() -> dict[str, tuple[str, ...]]:
    """预归一化的「别名 → 命中 kind 元组」索引（只建一次，供 `_header_map` 反复查）。

    kind 顺序沿用 `_header_aliases()` 的插入顺序，保证与旧实现「按 kind 顺序首次
    命中」的结果一致。
    """
    alias_kinds: dict[str, list[str]] = {}
    for kind, values in _header_aliases().items():
        for alias in values:
            kinds = alias_kinds.setdefault(_key(alias), [])
            if kind not in kinds:
                kinds.append(kind)
    return {alias: tuple(kinds) for alias, kinds in alias_kinds.items()}


def _row_values_with_numbers(
    rows: list[list[Any]],
    start: int,
) -> list[tuple[int, list[Any]]]:
    return [
        (index + 1, row)
        for index, row in enumerate(rows[start:], start=start)
        if any(_text(value) for value in row)
    ]


def _looks_like_data_header_row(row: list[Any]) -> bool:
    """Recognize a likely physical header without relying on sheet names."""
    values = [_text(value) for value in row if _text(value)]
    if not values:
        return False
    if len(values) == 1:
        return _technical(values[0])
    # Data rows may contain values that happen to match an auxiliary alias,
    # while physical headers are normally a row of text labels rather than
    # mixed numeric/value payloads.
    string_values = [value for value in row if isinstance(value, str) and _text(value)]
    return len(string_values) >= max(2, (len(values) + 1) // 2)


def _looks_like_question_text(value: Any) -> bool:
    """Return whether a cell carries question prose rather than a code value."""
    text = _text(value)
    if not text or _technical(text) or _looks_like_type(text):
        return False
    if len(text) < 2:
        return False
    # Natural-language evidence normally contains whitespace, CJK characters,
    # or sentence punctuation. This deliberately avoids matching compact
    # enum/code payloads without special-casing any particular value.
    return bool(re.search(r"[\s\u4e00-\u9fff?!？！。；;，,.:：]", text))


def _looks_like_question_prompt(value: Any) -> bool:
    text = _text(value)
    if not _looks_like_question_text(text):
        return False
    return bool(
        re.search(
            r"[?？]|为什么|为何|怎么|如何|什么|哪些|哪种|是否|有无|能否|多少|几(?:个|条|次|类)",
            text,
        )
    )


def _first_data_header_index(rows: list[list[Any]]) -> int | None:
    for index, row in enumerate(rows[:80]):
        if _looks_like_data_header_row(row):
            return index
    return None


def _find_header(rows: list[list[Any]], role: str) -> tuple[int, dict[str, int]] | None:
    best: tuple[float, int, dict[str, int]] | None = None
    data_header_index = _first_data_header_index(rows) if role == "question_evidence" else None
    bounded_rows = rows[:80]
    candidates: list[tuple[int, int, dict[str, int]]] = []
    for end_index, row in enumerate(bounded_rows):
        row_mapping = _header_map(row)
        candidates.append((end_index, end_index, row_mapping))
        for window_size in (2, 3):
            start_index = end_index - window_size + 1
            # A stacked header must still end on a descriptive header row.
            # This prevents values such as an actual field label "主键" from
            # extending the candidate window into the first material row.
            if start_index < 0 or len(row_mapping) < 2:
                continue
            merged_mapping: dict[str, int] = {}
            width = max(len(item) for item in bounded_rows[start_index : end_index + 1])
            merged_row: list[str] = []
            for column_index in range(width):
                labels = [
                    _text(bounded_rows[row_index][column_index])
                    for row_index in range(start_index, end_index + 1)
                    if column_index < len(bounded_rows[row_index])
                    and _text(bounded_rows[row_index][column_index])
                ]
                merged_row.append("".join(dict.fromkeys(labels)))
            for row_index in range(start_index, end_index + 1):
                for kind, column_index in _header_map(bounded_rows[row_index]).items():
                    merged_mapping.setdefault(kind, column_index)
            for kind, column_index in _header_map(merged_row).items():
                merged_mapping.setdefault(kind, column_index)
            candidates.append((start_index, end_index, merged_mapping))

    for start_index, index, mapping in candidates:
        if role == "field_dictionary":
            supporting_roles = sum(
                int(kind in mapping)
                for kind in (
                    "table", "table_display", "field_display", "type", "description",
                    "primary_key", "nullable", "required", "unique", "field_relationship",
                )
            )
            score = supporting_roles * 2.0 + int("table" in mapping) * 2.0
            valid = "field" in mapping and supporting_roles >= 2
        elif role == "table_catalog":
            score = int("table" in mapping) * 3 + int("table_display" in mapping) * 3 + int("table_comment" in mapping)
            valid = "table" in mapping and "table_display" in mapping
        elif role == "relationship_evidence":
            score = int("source" in mapping) * 3 + int("target" in mapping) * 3 + int("field" in mapping)
            valid = "source" in mapping and "target" in mapping
        elif role == "question_evidence":
            question_index = mapping.get("question")
            generic_description = question_index is None
            if question_index is None:
                question_index = mapping.get("question_description")
            question_values = [
                row[question_index]
                for row in rows[index + 1 :]
                if question_index is not None and question_index < len(row)
            ]
            if generic_description:
                valid = (
                    question_index is not None
                    and "ordinal" in mapping
                    and sum(_looks_like_question_prompt(value) for value in question_values) >= 2
                    and len([value for value in bounded_rows[index] if _text(value)]) <= 4
                )
            else:
                valid = question_index is not None and any(
                    _looks_like_question_text(value) for value in question_values
                )
            score = 4.0 if valid and not generic_description else 3.0 if valid else 0.0
            if valid and question_index is not None:
                mapping = dict(mapping)
                mapping["question"] = question_index
            # An auxiliary-looking value in a later business-data row must
            # not be promoted to a question-material header. A real question
            # header at the physical header row remains eligible.
            if data_header_index is not None and start_index > data_header_index:
                valid = False
        else:
            continue
        if not valid:
            continue
        candidate = (score, index, mapping)
        if best is None or candidate[0] > best[0]:
            best = candidate
    if best is None:
        return None
    return best[1], best[2]


def _looks_like_type(value: Any) -> bool:
    """判断单元格是否像「字段类型」格（数据字典类表格的结构材料，**不是类型依据**）。

    这里只做前缀匹配，够用来找"类型行"；任何真正的类型归一化必须走
    ``services.field_type_contract.canonical_governance_type``（精确别名表），
    不要把本函数的匹配结果当字段类型使用。
    """
    token = _key(value)
    if not token:
        return False
    return token in _TYPE_TOKENS or bool(re.match(r"^(varchar|char|decimal|numeric|int|bigint|timestamp|date|float|double|bool|json|text)", token))


def _cell(row: list[Any], mapping: dict[str, int], kind: str) -> str:
    index = mapping.get(kind)
    return _text(row[index]) if index is not None and index < len(row) else ""


def _boolean_value(value: Any) -> bool | None:
    """数据字典里的「是/否」格（展现层解析，**不是类型依据**）。

    只认下面这份显式词表，认不出返回 ``None``（不猜）；这里的 必填/唯一/主键
    是数据字典的列语义标记，与 ``field_type_contract`` 的布尔文本契约无关。
    """
    token = _key(value)
    if token in {"是", "有", "true", "yes", "y", "1", "必填", "唯一", "主键"}:
        return True
    if token in {"否", "无", "false", "no", "n", "0", "非必填", "不唯一"}:
        return False
    return None


def _field_relationships(
    *,
    sheet_name: str,
    row_number: int,
    mapping: dict[str, int],
    source_table: str,
    source_field: str,
    raw_value: str,
) -> list[dict[str, Any]]:
    relationships: list[dict[str, Any]] = []
    for reference in re.split(r"[,，;；\n]+", raw_value):
        reference = _text(reference)
        if "." not in reference:
            continue
        target_table, target_column = reference.rsplit(".", 1)
        if not _technical(target_table) or not _technical(target_column):
            continue
        relationships.append({
            "source_table": source_table,
            "source_column": source_field,
            "target_table": target_table,
            "target_column": target_column,
            "evidence": _evidence(
                sheet_name,
                row_number,
                mapping,
                {"source": "table", "field": "field", "target": "field_relationship"},
            ),
        })
    return relationships


def _evidence(sheet_name: str, row_number: int, mapping: dict[str, int], names: dict[str, str]) -> dict[str, Any]:
    columns = {
        name: f"{_column_letter(mapping[kind] + 1)}{row_number}"
        for name, kind in names.items()
        if kind in mapping
    }
    return {"sheet_name": sheet_name, "row": row_number, "columns": columns}


def _parse_field_dictionary(sheet_name: str, rows: list[list[Any]]) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    found = _find_header(rows, "field_dictionary")
    if found is None:
        return [], None
    header_index, mapping = found
    parsed: list[dict[str, Any]] = []
    default_table = sheet_name if _technical(sheet_name) else ""
    for offset, row in _row_values_with_numbers(rows, header_index + 1):
        field_name = _cell(row, mapping, "field")
        table_name = _cell(row, mapping, "table") or default_table
        type_name = _cell(row, mapping, "type")
        description = _cell(row, mapping, "description")
        display_name = _cell(row, mapping, "field_display") or description
        table_display_name = _cell(row, mapping, "table_display")
        if not field_name or not _technical(field_name):
            continue
        if not table_name:
            continue
        claim = {
            "source_table_name": table_name,
            "source_field_name": field_name,
            "display_name": display_name,
            "data_type": type_name if _looks_like_type(type_name) else "",
            "semantic_description": description or display_name,
            "evidence": _evidence(
                sheet_name,
                offset,
                mapping,
                {"table": "table", "field": "field", "type": "type", "display_name": "field_display", "description": "description"},
            ),
        }
        if table_display_name:
            claim["source_table_display_name"] = table_display_name
        if type_name and not _looks_like_type(type_name):
            claim["data_length"] = type_name
        primary_key = _boolean_value(_cell(row, mapping, "primary_key"))
        if primary_key is not None:
            claim["primary_key"] = primary_key
        nullable = _boolean_value(_cell(row, mapping, "nullable"))
        if nullable is not None:
            claim["nullable"] = nullable
        required = _boolean_value(_cell(row, mapping, "required"))
        if required is not None:
            claim["nullable"] = not required
        unique = _boolean_value(_cell(row, mapping, "unique"))
        if unique is not None:
            claim["unique"] = unique
        relationship_text = _cell(row, mapping, "field_relationship")
        if relationship_text:
            claim["relationship_text"] = relationship_text
            claim["relationships"] = _field_relationships(
                sheet_name=sheet_name,
                row_number=offset,
                mapping=mapping,
                source_table=table_name,
                source_field=field_name,
                raw_value=relationship_text,
            )
        parsed.append(claim)
    if not parsed:
        return [], None
    return parsed, {"header_row": header_index + 1, "mapping": mapping}


def _parse_table_catalog(sheet_name: str, rows: list[list[Any]]) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    found = _find_header(rows, "table_catalog")
    if found is None:
        return [], None
    header_index, mapping = found
    parsed: list[dict[str, Any]] = []
    for offset, row in _row_values_with_numbers(rows, header_index + 1):
        table_name = _cell(row, mapping, "table")
        display_name = _cell(row, mapping, "table_display")
        comment = _cell(row, mapping, "table_comment")
        if not table_name or not _technical(table_name) or not display_name:
            continue
        parsed.append({
            "source_table_name": table_name,
            "display_name": display_name,
            "semantic_description": comment or display_name,
            "evidence": _evidence(
                sheet_name,
                offset,
                mapping,
                {"table": "table", "display_name": "table_display", "description": "table_comment"},
            ),
        })
    if not parsed:
        return [], None
    return parsed, {"header_row": header_index + 1, "mapping": mapping}


def _parse_relationships(sheet_name: str, rows: list[list[Any]]) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    found = _find_header(rows, "relationship_evidence")
    if found is None:
        return [], None
    header_index, mapping = found
    parsed: list[dict[str, Any]] = []
    for offset, row in _row_values_with_numbers(rows, header_index + 1):
        source = _cell(row, mapping, "source")
        target = _cell(row, mapping, "target")
        field = _cell(row, mapping, "field")
        if not source or not target:
            continue
        parsed.append({
            "source_table": source,
            "target_table": target,
            "source_column": field,
            "evidence": _evidence(sheet_name, offset, mapping, {"source": "source", "target": "target", "field": "field"}),
        })
    if not parsed:
        return [], None
    return parsed, {"header_row": header_index + 1, "mapping": mapping}


def _parse_questions(sheet_name: str, rows: list[list[Any]]) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    found = _find_header(rows, "question_evidence")
    if found is None:
        return [], None
    header_index, mapping = found
    parsed: list[dict[str, Any]] = []
    for offset, row in _row_values_with_numbers(rows, header_index + 1):
        question = _cell(row, mapping, "question")
        if _looks_like_question_text(question):
            parsed.append({
                "question": question,
                "evidence": _evidence(sheet_name, offset, mapping, {"question": "question"}),
            })
    if not parsed:
        return [], None
    return parsed, {"header_row": header_index + 1, "mapping": mapping}


def classify_excel_snapshots(snapshots: list[dict[str, Any]]) -> dict[str, Any]:
    """Classify workbook sheets and extract structured semantic claims."""
    material: dict[str, Any] = {
        "version": 1,
        "classification": "business",
        "sheets": [],
        "table_catalog": [],
        "field_dictionary": [],
        "relationships": [],
        "questions": [],
    }
    for snapshot in snapshots or []:
        sheet_name = _text(snapshot.get("sheet_name"))
        rows = [list(row or []) for row in (snapshot.get("preview_rows") or [])]
        if not sheet_name or not any(_text(value) for row in rows for value in row):
            continue
        field_rows, field_meta = _parse_field_dictionary(sheet_name, rows)
        catalog_rows, catalog_meta = _parse_table_catalog(sheet_name, rows)
        relationship_rows, relationship_meta = _parse_relationships(sheet_name, rows)
        question_rows, question_meta = _parse_questions(sheet_name, rows)
        if field_rows:
            role = "field_dictionary"
            claims = field_rows
            header_meta = field_meta
        elif catalog_rows:
            role = "table_catalog"
            claims = catalog_rows
            header_meta = catalog_meta
        elif relationship_rows:
            role = "relationship_evidence"
            claims = relationship_rows
            header_meta = relationship_meta
        elif question_rows:
            role = "question_evidence"
            claims = question_rows
            header_meta = question_meta
        else:
            role = "business_data"
            claims = []
            header_meta = None
        sheet_material = {
            "sheet_name": sheet_name,
            "role": role,
            "include_as_table": role not in _AUXILIARY_ROLES,
            "row_count": int(snapshot.get("row_count") or len(rows)),
            "header": header_meta,
        }
        # Keep hand-built classifier snapshots backward compatible while
        # exposing bounded-reader provenance for real workbook loads.
        if "sampled_row_count" in snapshot:
            sheet_material["sampled_row_count"] = int(
                snapshot.get("sampled_row_count") or len(rows)
            )
            sheet_material["declared_row_count"] = snapshot.get("declared_row_count")
            sheet_material["row_count_complete"] = bool(
                snapshot.get("row_count_complete", False)
            )
        material["sheets"].append(sheet_material)
        if field_rows:
            material["field_dictionary"].extend(field_rows)
            material["relationships"].extend(
                relationship
                for field in field_rows
                for relationship in field.get("relationships") or []
            )
            table_claims: dict[str, dict[str, Any]] = {}
            ambiguous_table_names: set[str] = set()
            for field in field_rows:
                table_name = _text(field.get("source_table_name"))
                display_name = _text(field.get("source_table_display_name"))
                if not table_name or not display_name:
                    continue
                existing = table_claims.get(_key(table_name))
                if existing and _key(existing.get("display_name")) != _key(display_name):
                    ambiguous_table_names.add(_key(table_name))
                    continue
                if existing is None:
                    table_claims[_key(table_name)] = {
                        "source_table_name": table_name,
                        "display_name": display_name,
                        "semantic_description": display_name,
                        "evidence": field.get("evidence"),
                    }
            material["table_catalog"].extend(
                claim
                for key, claim in table_claims.items()
                if key not in ambiguous_table_names
            )
        if catalog_rows:
            material["table_catalog"].extend(catalog_rows)
        if relationship_rows:
            material["relationships"].extend(relationship_rows)
        if question_rows:
            material["questions"].extend(question_rows)

    roles = [item["role"] for item in material["sheets"]]
    has_auxiliary = bool(material["table_catalog"] or material["field_dictionary"] or material["relationships"] or material["questions"])
    has_business = any(role == "business_data" for role in roles)
    if has_auxiliary and not has_business:
        material["classification"] = "semantic_only"
    elif has_auxiliary:
        material["classification"] = "mixed"
    return material


def _sha256_file(path: Path, *, chunk_size: int = 1024 * 1024) -> str:
    """Hash a source file without materializing the complete payload."""
    digest = sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def _semantic_sample_limit(max_rows: int | None) -> int:
    if max_rows is not None:
        return max(1, int(max_rows))
    try:
        from app.config import settings

        configured = getattr(settings, "EXCEL_SEMANTIC_SAMPLE_ROWS", 2000)
    except Exception:  # pragma: no cover - defensive import fallback
        configured = os.getenv("EXCEL_SEMANTIC_SAMPLE_ROWS", "2000")
    return max(1, int(configured))


def _large_file_threshold() -> int:
    try:
        from app.config import settings

        configured = getattr(settings, "EXCEL_LARGE_FILE_BYTES", 20 * 1024 * 1024)
    except Exception:  # pragma: no cover - defensive import fallback
        configured = os.getenv("EXCEL_LARGE_FILE_BYTES", str(20 * 1024 * 1024))
    try:
        return max(1, int(configured))
    except (TypeError, ValueError):
        return 20 * 1024 * 1024


def read_csv_snapshots(
    path: Path,
    sample_limit: int,
    *,
    sheet_name: str | None = None,
) -> list[dict[str, Any]]:
    """把 CSV/TSV 读成单 Sheet 快照（有界读取 + 编码/分隔符探测）。

    CSV/TSV 是单表文件，整文件视作一个 Sheet，sheet_name 默认取文件主干名，
    可传入业务名覆盖（存储盘上的文件名可能带 file_id 前缀，业务名更干净）；
    输出与 Excel 快照对齐 preview_rows/row_count 等字段，供分类与接入计划复用。
    """
    import csv as _csv

    encodings = ["utf-8-sig", "utf-8", "gb18030", "gbk"]
    encoding = "utf-8"
    with path.open("rb") as probe:
        head = probe.read(4096)
    for candidate in encodings:
        try:
            head.decode(candidate)
            encoding = candidate
            break
        except UnicodeDecodeError:
            continue
    head_text = head.decode(encoding, errors="replace")
    try:
        dialect = _csv.Sniffer().sniff(
            head_text[:2048], delimiters=[",", ";", "\t", "|"]
        )
    except _csv.Error:
        dialect = _csv.get_dialect("excel")

    rows: list[list[Any]] = []
    with path.open("r", encoding=encoding, errors="replace", newline="") as handle:
        reader = _csv.reader(handle, dialect=dialect)
        for index, row in enumerate(reader):
            if index >= sample_limit:
                break
            rows.append(list(row))
    return [{
        "sheet_name": (str(sheet_name).strip() if sheet_name else "") or path.stem,
        "row_count": len(rows),
        "sampled_row_count": len(rows),
        "declared_row_count": None,
        "row_count_complete": len(rows) < sample_limit,
        "preview_rows": rows,
    }]


def read_sql_snapshots(path: Path, sample_limit: int) -> list[dict[str, Any]]:
    """把 SQL dump 文件读成多表快照（每张表一个 Sheet，表名即 Sheet 名）。

    每张表的 ``preview_rows = [字段名] + 采样数据行``，与 Excel 多 Sheet 快照对齐；
    字段名行即表头，数据行紧随其后，供接入计划做表头检测与预览。
    """
    from services.connectors.sql_reader import parse_sql_file

    tables = parse_sql_file(str(path), sample_limit=sample_limit)
    snapshots: list[dict[str, Any]] = []
    for table in tables:
        col_names = [str(col.get("name") or "") for col in (table.get("columns") or [])]
        rows = [list(row or []) for row in (table.get("rows") or [])]
        preview_rows = [col_names] + rows
        total_rows = int(table.get("total_rows") or 0)
        snapshots.append({
            "sheet_name": str(table.get("name") or ""),
            "row_count": len(preview_rows),
            "sampled_row_count": len(preview_rows),
            "declared_row_count": total_rows + 1,  # 字段名行 + 全量数据行
            "row_count_complete": bool(table.get("row_count_complete", True)),
            "preview_rows": preview_rows,
        })
    return snapshots


def load_excel_semantic_material(
    file_path: str,
    *,
    max_rows: int | None = None,
    csv_sheet_name: str | None = None,
    on_sheet: Any = None,
) -> dict[str, Any]:
    """Load a bounded workbook snapshot and classify it.

    ``on_sheet(index, total, sheet_name)``：可选同步回调，逐 Sheet 汇报读取进度
    （模板接入用它把「解析到第 N/100 张表」写进 job 阶段进度；不传则行为不变）。
    """
    path = Path(file_path)
    sample_limit = _semantic_sample_limit(max_rows)
    digest = _sha256_file(path)
    snapshots: list[dict[str, Any]] = []

    def _report(index: int, total: int, sheet_name: Any = None) -> None:
        if on_sheet is None:
            return
        try:
            on_sheet(int(index), int(total), str(sheet_name or ""))
        except Exception:  # 进度回调失败不影响材料读取
            pass

    if path.suffix.casefold() == ".sql":
        snapshots = read_sql_snapshots(path, sample_limit)
        for index, snapshot in enumerate(snapshots, start=1):
            _report(index, len(snapshots), snapshot.get("sheet_name"))
    elif path.suffix.casefold() in {".csv", ".tsv"}:
        snapshots = read_csv_snapshots(path, sample_limit, sheet_name=csv_sheet_name)
        _report(len(snapshots), len(snapshots), (snapshots or [{}])[0].get("sheet_name"))
    elif path.suffix.casefold() == ".xls":
        try:
            import pandas as pd
        except Exception as exc:  # pragma: no cover - optional runtime path
            raise ValueError("缺少 pandas/xlrd，无法读取旧版 Excel 文件") from exc
        workbook = pd.ExcelFile(path)
        try:
            total = len(workbook.sheet_names)
            for index, sheet_name in enumerate(workbook.sheet_names, start=1):
                frame = pd.read_excel(path, sheet_name=sheet_name, header=None, nrows=sample_limit)
                rows = [
                    [None if pd.isna(value) else value for value in row]
                    for row in frame.values.tolist()
                ]
                snapshots.append({
                    "sheet_name": sheet_name,
                    "row_count": len(rows),
                    "sampled_row_count": len(rows),
                    "declared_row_count": None,
                    "row_count_complete": len(rows) < sample_limit,
                    "preview_rows": rows,
                })
                _report(index, total, sheet_name)
        finally:
            close = getattr(workbook, "close", None)
            if callable(close):
                close()
    else:
        workbook = load_streaming_xlsx_workbook(str(path), data_only=True)
        try:
            worksheets = list(workbook.worksheets)
            total = len(worksheets)
            for index, worksheet in enumerate(worksheets, start=1):
                rows = [
                    list(row)
                    for row in worksheet.iter_rows(
                        min_row=1,
                        max_row=sample_limit,
                        values_only=True,
                    )
                ]
                snapshots.append({
                    "sheet_name": worksheet.title,
                    "row_count": len(rows),
                    "sampled_row_count": len(rows),
                    "declared_row_count": None,
                    "row_count_complete": len(rows) < sample_limit,
                    "preview_rows": rows,
                })
                _report(index, total, worksheet.title)
        finally:
            workbook.close()
    material = classify_excel_snapshots(snapshots)
    material["workbook"] = {
        "file_name": path.name,
        "sha256": digest,
        "sheet_count": len(snapshots),
        "max_rows_per_sheet": sample_limit,
        "sampling_mode": "bounded_streaming",
        "large_file": path.stat().st_size >= _large_file_threshold(),
    }
    return material


def _decision_keys(decision: dict[str, Any]) -> set[str]:
    values = [
        decision.get("table_name"),
        decision.get("source_table_name"),
        decision.get("table_ref"),
        decision.get("sheet_name"),
        decision.get("display_name"),
    ]
    # 每个值只归一化一次：旧写法 `{_key(v) for v in values if _key(v)}` 会对每个值
    # 调两次 _key（一次判空一次取值）。模板接入 100 表夹具 + 398 条外键时这里被调用
    # 约 24 万次，是结构写入剩余耗时里 `apply_material_to_layout_decisions` 的主要成本。
    keys: set[str] = set()
    for value in values:
        key = _key(value)
        if key:
            keys.add(key)
    return keys


def _material_table_match(decision: dict[str, Any], rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    candidates: list[dict[str, Any]] = []
    keys = _decision_keys(decision)
    for row in rows:
        row_keys = {_key(row.get("source_table_name")), _key(row.get("display_name"))}
        if keys.intersection(value for value in row_keys if value):
            candidates.append(row)
    unique = {id(item): item for item in candidates}
    return next(iter(unique.values())) if len(unique) == 1 else None


def _claim_can_replace(current: Any, technical_name: str, *, property_name: str) -> bool:
    current_text = _text(current)
    if not current_text:
        return True
    if property_name == "display_name":
        return _key(current_text) == _key(technical_name)
    return _key(current_text) == _key(technical_name)


def _append_source_metadata(
    target: dict[str, Any],
    claim: dict[str, Any],
    properties: list[str],
    *,
    source_digest: str = "",
) -> None:
    target["semantic_origin"] = "source_material"
    existing_properties = [
        _text(item)
        for item in list(target.get("semantic_source_properties") or [])
        if _text(item)
    ]
    target["semantic_source_properties"] = list(dict.fromkeys([*existing_properties, *properties]))
    refs = list(target.get("semantic_evidence_refs") or [])
    evidence = claim.get("evidence")
    if isinstance(evidence, dict):
        sheet_name = _text(evidence.get("sheet_name"))
        for cell in dict(evidence.get("columns") or {}).values():
            ref = {"sheet_name": sheet_name, "cell": _text(cell)}
            if sheet_name and ref["cell"] and ref not in refs:
                refs.append(ref)
    target["semantic_evidence_refs"] = refs
    if source_digest:
        target["semantic_source_digest"] = source_digest


def _decision_column_matches(decision: dict[str, Any], value: Any) -> list[dict[str, Any]]:
    wanted = _key(value)
    if not wanted:
        return []
    matches: list[dict[str, Any]] = []
    for column in decision.get("columns") or []:
        if not isinstance(column, dict):
            continue
        source_ref = column.get("source_ref")
        source_ref = source_ref if isinstance(source_ref, dict) else {}
        if wanted in {
            _key(column.get("name")),
            _key(source_ref.get("original_name")),
        }:
            matches.append(column)
    return matches


def _unique_decision_for_material_table(
    decisions: list[dict[str, Any]],
    table_name: Any,
    *,
    keys_by_decision_id: dict[int, set[str]] | None = None,
) -> dict[str, Any] | None:
    """按「表名归一化键」唯一定位一张布局决策。

    ``keys_by_decision_id`` 用于外层循环里复用已算好的决策键：关系 Sheet 有 N 条外键时
    本函数会被调用 2N 次，每次遍历全部决策——不缓存就是 O(N×M×字段数) 的重复归一化
    （2026-11-02 实测：100 表夹具里这条链路产生约 240 万次 `_key`、单次
    `apply_material_to_layout_decisions` 占 12s/3 次调用）。传入缓存后语义不变，
    仅省掉重复计算。
    """
    wanted = _key(table_name)
    if not wanted:
        return None
    matches = [
        decision
        for decision in decisions
        if isinstance(decision, dict)
        and wanted in (
            keys_by_decision_id[id(decision)]
            if keys_by_decision_id is not None and id(decision) in keys_by_decision_id
            else _decision_keys(decision)
        )
    ]
    return matches[0] if len(matches) == 1 else None


def apply_material_to_layout_decisions(
    decisions: list[dict[str, Any]],
    material: dict[str, Any] | None,
    *,
    exclude_auxiliary_sheets: bool = True,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Apply unique material claims without mutating the caller's decisions."""
    material = material or {}
    updated = deepcopy(decisions or [])
    auxiliary_by_sheet = {
        _key(item.get("sheet_name")): item
        for item in material.get("sheets") or []
        if item.get("role") in _AUXILIARY_ROLES and _key(item.get("sheet_name"))
    }
    report = {
        "classification": material.get("classification") or "business",
        "excluded_sheet_count": 0,
        "matched_table_count": 0,
        "matched_field_count": 0,
        "matched_constraint_count": 0,
        "matched_relationship_count": 0,
        "unresolved_relationship_count": 0,
        "ambiguous_field_count": 0,
    }
    workbook_metadata = material.get("workbook")
    source_digest = _text(
        workbook_metadata.get("sha256")
        if isinstance(workbook_metadata, dict)
        else ""
    )
    # 字段字典倒排索引（(表键, 字段键) → claims）。旧实现对**每个列**都全量遍历
    # field_dictionary 且每行做两次 `_key`：带字段字典的 100 表/8000 字段工作簿是
    # 8000 列 × 8000 行 = 6400 万次比较 ×2 次正则归一化，结构写入会被这条链路拖住
    # 十几秒；这里一次建索引，列匹配退化成字典命中。
    field_claims_index: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in material.get("field_dictionary") or []:
        if not isinstance(row, dict):
            continue
        table_key = _key(row.get("source_table_name"))
        if not table_key:  # 与旧实现一致：表键为空的行永远不会命中 table_keys
            continue
        field_claims_index.setdefault(
            (table_key, _key(row.get("source_field_name"))), []
        ).append(row)
    for decision in updated:
        if not isinstance(decision, dict):
            continue
        sheet_key = _key(decision.get("sheet_name") or decision.get("table_ref"))
        auxiliary = auxiliary_by_sheet.get(sheet_key) if exclude_auxiliary_sheets else None
        if auxiliary:
            decision["include_as_table"] = False
            decision["sheet_role"] = auxiliary.get("role")
            decision["reason"] = "来源文件中的结构说明材料，不是业务明细数据"
            report["excluded_sheet_count"] += 1
            continue

        table_claim = _material_table_match(decision, list(material.get("table_catalog") or []))
        if table_claim:
            report["matched_table_count"] += 1
            technical_name = _text(decision.get("table_name"))
            display_name = _text(table_claim.get("display_name"))
            description = _text(table_claim.get("semantic_description"))
            if display_name and _claim_can_replace(decision.get("display_name"), technical_name, property_name="display_name"):
                decision["display_name"] = display_name
                decision["semantic_name"] = display_name
                _append_source_metadata(
                    decision,
                    table_claim,
                    ["display_name"],
                    source_digest=source_digest,
                )
            if description and _claim_can_replace(decision.get("semantic_description"), technical_name, property_name="semantic_description"):
                decision["semantic_description"] = description
                decision["comment"] = description
                _append_source_metadata(
                    decision,
                    table_claim,
                    ["semantic_description"],
                    source_digest=source_digest,
                )

        table_keys = _decision_keys(decision)
        for column in decision.get("columns") or []:
            if not isinstance(column, dict):
                continue
            source_ref = column.get("source_ref") if isinstance(column.get("source_ref"), dict) else {}
            field_name = _text(column.get("name") or source_ref.get("original_name"))
            field_key = _key(field_name)
            # 用倒排索引替代对 field_dictionary 的全量遍历（见上方索引构建处的说明）。
            candidates: list[dict[str, Any]] = []
            for table_key in table_keys:
                candidates.extend(field_claims_index.get((table_key, field_key), ()))
            if len(candidates) > 1:
                report["ambiguous_field_count"] += 1
                continue
            if not candidates:
                continue
            claim = candidates[0]
            display_name = _text(claim.get("display_name"))
            description = _text(claim.get("semantic_description"))
            if display_name and _claim_can_replace(column.get("display_name"), field_name, property_name="display_name"):
                column["display_name"] = display_name
                column["semantic_name"] = display_name
                column["comment"] = description or display_name
                _append_source_metadata(
                    column,
                    claim,
                    ["display_name"],
                    source_digest=source_digest,
                )
                report["matched_field_count"] += 1
            if description and _claim_can_replace(column.get("semantic_description"), field_name, property_name="semantic_description"):
                column["semantic_description"] = description
                column["comment"] = description
                _append_source_metadata(
                    column,
                    claim,
                    ["semantic_description"],
                    source_digest=source_digest,
                )
            constraints = [
                name
                for name in ("primary_key", "nullable", "unique")
                if name in claim and isinstance(claim.get(name), bool)
            ]
            if constraints:
                for name in constraints:
                    column[name] = claim[name]
                _append_source_metadata(
                    column,
                    claim,
                    constraints,
                    source_digest=source_digest,
                )
                report["matched_constraint_count"] += len(constraints)
            type_name = _text(claim.get("data_type"))
            if type_name and not _text(column.get("type_evidence", {}).get("recommended_type") if isinstance(column.get("type_evidence"), dict) else ""):
                if not _text(column.get("type")) or _key(column.get("type")) == "string":
                    column["type"] = type_name
                    column["data_type"] = type_name
                    _append_source_metadata(
                        column,
                        claim,
                        ["data_type"],
                        source_digest=source_digest,
                    )

    # 关系解析前一次性算好「决策键」缓存：上面的循环可能通过来源材料改写
    # display_name，而 `_decision_keys` 包含 display_name，所以必须在循环之后算，
    # 才能与旧实现「每条关系现算决策键」的时机一致（语义不变，只去重复计算）。
    relationship_decision_keys = {
        id(decision): _decision_keys(decision)
        for decision in updated
        if isinstance(decision, dict)
    }
    for relation in material.get("relationships") or []:
        if not isinstance(relation, dict):
            continue
        source_decision = _unique_decision_for_material_table(
            updated,
            relation.get("source_table"),
            keys_by_decision_id=relationship_decision_keys,
        )
        target_decision = _unique_decision_for_material_table(
            updated,
            relation.get("target_table"),
            keys_by_decision_id=relationship_decision_keys,
        )
        if source_decision is None or target_decision is None:
            report["unresolved_relationship_count"] += 1
            continue
        source_columns = _decision_column_matches(
            source_decision,
            relation.get("source_column"),
        )
        target_columns = _decision_column_matches(
            target_decision,
            relation.get("target_column"),
        )
        if len(source_columns) != 1 or len(target_columns) != 1:
            report["unresolved_relationship_count"] += 1
            continue
        foreign_key = {
            "column": _text(source_columns[0].get("name")),
            "referenced_table": _text(target_decision.get("table_name")),
            "referenced_column": _text(target_columns[0].get("name")),
            "semantic_origin": "source_material",
            "evidence": deepcopy(relation.get("evidence")),
        }
        existing = list(source_decision.get("foreign_keys") or [])
        duplicate = any(
            isinstance(item, dict)
            and _key(item.get("column")) == _key(foreign_key["column"])
            and _key(item.get("referenced_table")) == _key(foreign_key["referenced_table"])
            and _key(item.get("referenced_column")) == _key(foreign_key["referenced_column"])
            for item in existing
        )
        if not duplicate:
            existing.append(foreign_key)
            source_decision["foreign_keys"] = existing
        report["matched_relationship_count"] += 1
    return updated, report


async def persist_structure_material(
    db: Any,
    *,
    project_id: int,
    user_id: int | None,
    file_name: str,
    object_key: str,
    file_id: str | None,
    material: dict[str, Any],
    datasource_id: int | None = None,
) -> Any:
    """Upsert a structure material KnowledgeSource and annotate its File."""
    from sqlalchemy import select
    from app.models import File, Project
    from app.models.knowledge_v2 import KnowledgeSource

    # Serialize material upserts per project. This also covers the first insert,
    # where a row-level lock on KnowledgeSource cannot exist yet.
    await db.execute(
        select(Project.id)
        .where(Project.id == int(project_id))
        .with_for_update()
    )

    source = None
    if object_key:
        source = await db.scalar(
            select(KnowledgeSource)
            .where(
                KnowledgeSource.project_id == int(project_id),
                KnowledgeSource.source_kind == STRUCTURE_MATERIAL_SOURCE_KIND,
                KnowledgeSource.source_uri == str(object_key),
            )
            .order_by(KnowledgeSource.id.asc())
            .limit(1)
        )
    if source is None and file_id:
        result = await db.execute(
            select(KnowledgeSource)
            .where(
                KnowledgeSource.project_id == int(project_id),
                KnowledgeSource.source_kind == STRUCTURE_MATERIAL_SOURCE_KIND,
            )
            .order_by(KnowledgeSource.id.asc())
        )
        for candidate in result.scalars().all():
            if str((candidate.metadata_json or {}).get("file_id") or "") == str(file_id):
                source = candidate
                break

    metadata = {
        "file_id": file_id,
        "file_name": file_name,
        "object_key": object_key,
        "source": "excel_structure_material",
        "structure_material": material,
    }
    if source is None:
        source = KnowledgeSource(
            project_id=int(project_id),
            source_kind=STRUCTURE_MATERIAL_SOURCE_KIND,
            source_name=str(file_name or "Excel结构说明").strip()[:255],
            datasource_id=datasource_id,
            source_uri=str(object_key or "") or None,
            content=None,
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            metadata_json=metadata,
            created_by=int(user_id) if user_id is not None else None,
        )
        db.add(source)
    else:
        source.source_name = str(file_name or source.source_name or "Excel结构说明").strip()[:255]
        if datasource_id is not None:
            source.datasource_id = int(datasource_id)
        source.source_uri = str(object_key or source.source_uri or "") or None
        source.metadata_json = metadata
        if source.created_by is None and user_id is not None:
            source.created_by = int(user_id)
    await db.flush()
    if file_id:
        file_record = await db.scalar(
            select(File).where(
                File.project_id == int(project_id),
                File.file_id == str(file_id),
            ).limit(1)
        )
    elif object_key:
        file_record = await db.scalar(
            select(File).where(
                File.project_id == int(project_id),
                File.file_path == str(object_key),
            ).order_by(File.id.desc()).limit(1)
        )
        if file_record is not None:
            file_id = file_record.file_id
            metadata["file_id"] = file_id
            source.metadata_json = metadata
    else:
        file_record = None
    if file_record is not None:
        extra_data = dict(file_record.extra_data or {})
        extra_data.update({
            "structure_material": True,
            "structure_material_source_id": source.id,
            "structure_material_classification": material.get("classification"),
        })
        file_record.extra_data = extra_data
    await db.flush()
    return source
