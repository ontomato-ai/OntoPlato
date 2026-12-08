"""本体模型导出。

把结构化本体事实源序列化为可交换的 JSON 本体定义清单与 ZIP 导出包：

- ``json``：单文件本体定义清单，覆盖对象、属性、关系、动作、数据类型、
  中英文名/注释、数据源表/字段来源及映射关系，并内置字段说明（fieldGlossary）。
- ``zip`` ：上述清单 + 全量结构化快照 + README 使用说明。

该模块只做确定性序列化，不写入本体、不调用 LLM、不触发副作用。
"""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from typing import Any, Dict, List, Optional

# 导出契约版本
MANIFEST_CONTRACT_VERSION = "datagov-ontology-manifest/v1"

# 清单顶层说明（面向导出文件的使用者，不暴露内部实现细节）
_MANIFEST_DESCRIPTION = (
    "本体模型定义导出：包含业务域、对象类型、属性、关系、动作与函数，"
    "以及各对象/属性对应的数据源表、字段来源和字段级映射关系。"
)
_MANIFEST_USAGE = (
    "可用于本体模型迁移、数据治理文档化、跨系统集成、二次开发或审计留档。"
)

# JSON 字段说明：导出文件内置的中文字段注释，供使用者理解每个字段的含义。
_FIELD_GLOSSARY: Dict[str, str] = {
    "contract_version": "导出格式版本号",
    "description": "本导出文件的内容说明",
    "usage": "本导出文件的用途说明",
    "fieldGlossary": "本清单所有字段的含义说明（即本表）",
    "content_hash": "本体定义内容的哈希指纹，用于校验文件完整性",
    "ontology": "本体模型定义",
    "ontology.apiName": "本体命名空间（技术标识）",
    "ontology.displayName": "本体显示名",
    "ontology.version": "本体版本号",
    "ontology.status": "本体状态（draft=草稿 / published=已发布）",
    "ontology.domains[]": "业务域列表",
    "ontology.domains[].apiName": "业务域键",
    "ontology.domains[].displayName": "业务域中文名",
    "ontology.domains[].englishName": "业务域英文名",
    "ontology.domains[].description": "业务域说明",
    "ontology.objectTypes[]": "对象类型列表（本体对象）",
    "ontology.objectTypes[].apiName": "对象技术键",
    "ontology.objectTypes[].displayName": "对象中文名",
    "ontology.objectTypes[].englishName": "对象英文名",
    "ontology.objectTypes[].description": "对象注释",
    "ontology.objectTypes[].objectType": "对象类型（business_entity=业务实体、association_entity=有独立业务事实的关联实体、fact=事实、event=事件；技术桥表不是对象）",
    "ontology.objectTypes[].domain": "对象所属业务域键",
    "ontology.objectTypes[].backingTables": "支撑该对象的数据源表名列表",
    "ontology.objectTypes[].primaryKey": "对象主键字段列表",
    "ontology.objectTypes[].properties[]": "对象属性列表",
    "ontology.objectTypes[].properties[].apiName": "属性技术键",
    "ontology.objectTypes[].properties[].displayName": "属性中文名",
    "ontology.objectTypes[].properties[].englishName": "属性英文名",
    "ontology.objectTypes[].properties[].description": "属性注释",
    "ontology.objectTypes[].properties[].dataType": "属性数据类型（string/integer/decimal/boolean/date/datetime/...）",
    "ontology.objectTypes[].properties[].required": "是否必填",
    "ontology.objectTypes[].properties[].primaryKey": "是否为主键",
    "ontology.objectTypes[].properties[].backingColumn": "属性对应的数据源来源列",
    "ontology.objectTypes[].properties[].backingColumn.table": "属性来源表",
    "ontology.objectTypes[].properties[].backingColumn.column": "属性来源字段",
    "ontology.objectTypes[].properties[].sourceFieldRefs": "属性来源字段的原始溯源信息",
    "ontology.objectTypes[].properties[].constraintSpec": "属性约束规格",
    "ontology.linkTypes[]": "链接类型列表（对象之间的关系）",
    "ontology.linkTypes[].apiName": "关系技术键",
    "ontology.linkTypes[].displayName": "关系中文名（谓词）",
    "ontology.linkTypes[].englishName": "关系英文名",
    "ontology.linkTypes[].description": "关系注释",
    "ontology.linkTypes[].sourceObjectType": "关系源对象",
    "ontology.linkTypes[].targetObjectType": "关系目标对象",
    "ontology.linkTypes[].cardinality": "关系基数（如 1:1、1:N、N:M）",
    "ontology.linkTypes[].direction": "关系方向",
    "ontology.linkTypes[].relationshipDefinition": "独立于来源的业务关系定义",
    "ontology.linkTypes[].relationshipMapping": "独立的来源关联表执行绑定，不代表业务对象",
    "ontology.linkTypes[].sourceFieldRefs": "关系来源字段的原始溯源信息",
    "ontology.actionTypes[]": "动作类型列表（对象上可执行的操作）",
    "ontology.actionTypes[].apiName": "动作技术键",
    "ontology.actionTypes[].displayName": "动作中文名",
    "ontology.actionTypes[].englishName": "动作英文名",
    "ontology.actionTypes[].description": "动作说明",
    "ontology.actionTypes[].objectType": "动作所属对象",
    "ontology.functionTypes[]": "函数类型列表（对象上可调用的计算/查询）",
    "ontology.functionTypes[].apiName": "函数技术键",
    "ontology.functionTypes[].displayName": "函数中文名",
    "ontology.functionTypes[].englishName": "函数英文名",
    "ontology.functionTypes[].description": "函数说明",
    "ontology.functionTypes[].objectType": "函数所属对象",
    "mappings[]": "字段级映射：数据源表/字段 → 本体对象/属性",
    "mappings[].id": "映射唯一标识",
    "mappings[].source": "映射来源（数据源表/字段）",
    "mappings[].source.datasourceId": "来源数据源 ID",
    "mappings[].source.datasourceName": "来源数据源名称",
    "mappings[].source.datasourceType": "来源数据源类型",
    "mappings[].source.tableName": "来源表名",
    "mappings[].source.fieldName": "来源字段名",
    "mappings[].source.fieldType": "来源字段类型",
    "mappings[].source.fieldComment": "来源字段注释",
    "mappings[].target": "映射目标（本体对象/属性）",
    "mappings[].target.objectType": "目标对象",
    "mappings[].target.property": "目标属性",
    "mappings[].target.dataType": "目标数据类型",
    "mappings[].mappingType": "映射方式（direct=直接、type_cast=类型转换、date_format=日期格式化等）",
    "mappings[].confidence": "映射置信度（0~1）",
    "stats": "统计信息",
    "stats.domainCount": "业务域数量",
    "stats.objectTypeCount": "对象类型数量",
    "stats.propertyCount": "属性数量",
    "stats.linkTypeCount": "关系数量",
    "stats.actionTypeCount": "动作数量",
    "stats.functionTypeCount": "函数数量",
    "stats.mappingCount": "字段映射数量",
}


def _as_list(value: Any) -> List[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


def _as_dict(value: Any) -> Dict[str, Any]:
    if isinstance(value, dict):
        return value
    if hasattr(value, "model_dump"):
        return value.model_dump()
    if hasattr(value, "dict"):
        return value.dict()
    return {}


def _first_string(*values: Any) -> str:
    for value in values:
        if value is not None:
            text = str(value).strip()
            if text:
                return text
    return ""


def _classes(snapshot: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [item for item in _as_list(snapshot.get("classes")) if isinstance(item, dict)]


def _relationships(snapshot: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [item for item in _as_list(snapshot.get("relationships") or snapshot.get("relations")) if isinstance(item, dict)]


def _domains(snapshot: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [item for item in _as_list(snapshot.get("domains")) if isinstance(item, dict)]


def _capabilities(snapshot: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [item for item in _as_list(snapshot.get("actions") or snapshot.get("functions")) if isinstance(item, dict)]


def _mappings(mappings: Any) -> List[Dict[str, Any]]:
    return [_as_dict(item) for item in _as_list(mappings) if _as_dict(item)]


def _source_tables(cls: Dict[str, Any]) -> List[str]:
    tables: List[str] = []
    for item in _as_list(cls.get("source_tables") or cls.get("source_table")):
        name = _first_string(item.get("table_name") if isinstance(item, dict) else item, item)
        if name:
            tables.append(name)
    return list(dict.fromkeys(tables))


def _primary_key_fields(cls: Dict[str, Any]) -> List[str]:
    fields = cls.get("primary_key_fields")
    if isinstance(fields, list):
        return [str(item).strip() for item in fields if str(item or "").strip()]
    identity_rule = cls.get("identity_rule") if isinstance(cls.get("identity_rule"), dict) else {}
    raw = identity_rule.get("source_key_fields")
    return [str(item).strip() for item in _as_list(raw) if str(item or "").strip()]


def _property_payload(attr: Dict[str, Any]) -> Dict[str, Any]:
    payload: Dict[str, Any] = {
        "apiName": _first_string(attr.get("attr_key"), attr.get("name_en"), attr.get("name")),
        "displayName": _first_string(attr.get("name_zh"), attr.get("alias")),
        "englishName": _first_string(attr.get("name_en"), attr.get("name")),
        "description": _first_string(attr.get("description")),
        "dataType": _first_string(attr.get("data_type"), attr.get("type"), "string"),
        "required": bool(attr.get("required")),
        "primaryKey": bool(attr.get("is_primary_key")),
    }
    source_table = _first_string(attr.get("source_table"))
    source_field = _first_string(attr.get("source_field"))
    if source_table or source_field:
        payload["backingColumn"] = {
            "table": source_table,
            "column": source_field,
        }
    refs = attr.get("source_field_refs")
    if isinstance(refs, (dict, list)) and refs:
        payload["sourceFieldRefs"] = refs
    constraint_spec = attr.get("constraint_spec")
    if isinstance(constraint_spec, dict) and constraint_spec:
        payload["constraintSpec"] = constraint_spec
    # 2026-11-01：度量口径 / 派生定义 / 敏感标签 / 建议-认证。只在有值时输出，
    # 避免导出里出现大量空对象掩盖"未声明"这个事实。
    measure_contract = attr.get("measure_contract")
    if isinstance(measure_contract, dict) and measure_contract:
        payload["measureContract"] = measure_contract
    derivation = attr.get("derivation")
    if isinstance(derivation, dict) and derivation:
        payload["derivation"] = derivation
    sensitivity_label = _first_string(attr.get("sensitivity_label"))
    if sensitivity_label:
        payload["sensitivityLabel"] = sensitivity_label
    origin = _first_string(attr.get("origin"))
    if origin and origin != "unknown":
        payload["origin"] = origin
    review_status = _first_string(attr.get("review_status"))
    if review_status and review_status != "unreviewed":
        payload["reviewStatus"] = review_status
    return payload


def _object_type_payload(cls: Dict[str, Any], entity_types: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    api_name = _first_string(cls.get("entity_key"), cls.get("class_name"), cls.get("id"))
    payload: Dict[str, Any] = {
        "apiName": api_name,
        "displayName": _first_string(cls.get("name_zh"), cls.get("class_alias"), api_name),
        "englishName": _first_string(cls.get("name_en")),
        "description": _first_string(cls.get("description")),
    }
    object_type = _first_string(cls.get("entity_type"), cls.get("type"), (entity_types or {}).get(api_name), "business_entity")
    if object_type:
        payload["objectType"] = object_type
    domain_key = _first_string(cls.get("domain_key"), cls.get("domain"))
    if domain_key:
        payload["domain"] = domain_key
    backing_tables = _source_tables(cls)
    if backing_tables:
        payload["backingTables"] = backing_tables
    pk_fields = _primary_key_fields(cls)
    if pk_fields:
        payload["primaryKey"] = pk_fields
    properties = [item for item in _as_list(cls.get("attributes")) if isinstance(item, dict)]
    if properties:
        payload["properties"] = [_property_payload(item) for item in properties]
    return payload


def _link_type_payload(rel: Dict[str, Any]) -> Dict[str, Any]:
    api_name = _first_string(rel.get("relationship_key"), rel.get("edge_name"), rel.get("id"))
    payload: Dict[str, Any] = {
        "apiName": api_name,
        "displayName": _first_string(rel.get("edge_alias"), rel.get("predicate_zh"), api_name),
        "englishName": _first_string(rel.get("edge_name"), rel.get("predicate_en")),
        "description": _first_string(rel.get("description")),
    }
    source = _first_string(rel.get("from_class"))
    target = _first_string(rel.get("to_class"))
    if source:
        payload["sourceObjectType"] = source
    if target:
        payload["targetObjectType"] = target
    cardinality = _first_string(rel.get("cardinality"))
    if cardinality:
        payload["cardinality"] = cardinality
    direction = _first_string(rel.get("direction"))
    if direction:
        payload["direction"] = direction
    definition = rel.get('relationship_definition')
    if isinstance(definition, dict) and definition:
        payload['relationshipDefinition'] = definition
    mapping = rel.get('relationship_mapping')
    if isinstance(mapping, dict) and mapping:
        payload['relationshipMapping'] = mapping
    refs = rel.get("source_field_refs")
    if isinstance(refs, (dict, list)) and refs:
        payload["sourceFieldRefs"] = refs
    return payload


def _capability_payload(item: Dict[str, Any], kind: str) -> Dict[str, Any]:
    key_field = f"{kind}_key"
    return {
        "apiName": _first_string(item.get(key_field), item.get("key")),
        "displayName": _first_string(item.get("name_zh"), item.get("name_en")),
        "englishName": _first_string(item.get("name_en")),
        "description": _first_string(item.get("description")),
        "objectType": _first_string(item.get("entity_key"), item.get("class_name")),
        "kind": kind,
    }


def _domain_payload(domain: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "apiName": _first_string(domain.get("domain_key"), domain.get("id")),
        "displayName": _first_string(domain.get("name_zh"), domain.get("name")),
        "englishName": _first_string(domain.get("name_en")),
        "description": _first_string(domain.get("description")),
    }


def _mapping_payload(mapping: Dict[str, Any], datasource_names: Optional[Dict[int, str]] = None) -> Dict[str, Any]:
    source = _as_dict(mapping.get("source"))
    target = _as_dict(mapping.get("target"))
    semantic = _as_dict(mapping.get("semantic_mapping"))
    datasource_id = source.get("datasource_id")
    datasource_name = None
    if datasource_id not in (None, ""):
        try:
            datasource_name = (datasource_names or {}).get(int(datasource_id))
        except (TypeError, ValueError):
            datasource_name = None
    payload: Dict[str, Any] = {
        "id": _first_string(mapping.get("id"), mapping.get("mapping_key")),
        "source": {
            "datasourceId": datasource_id,
            "datasourceName": datasource_name,
            "datasourceType": _first_string(source.get("datasource_type")),
            "tableName": _first_string(source.get("table_name"), source.get("table")),
            "fieldName": _first_string(source.get("field_name"), source.get("field")),
            "fieldType": _first_string(source.get("field_type")),
            "fieldComment": _first_string(source.get("field_comment")),
        },
        "target": {
            "objectType": _first_string(target.get("entity_key"), target.get("class_name")),
            "property": _first_string(target.get("attribute_name")),
            "dataType": _first_string(target.get("target_type_final"), target.get("target_type_draft")),
        },
        "mappingType": _first_string(semantic.get("mapping_type"), "direct"),
    }
    confidence = semantic.get("confidence")
    if confidence not in (None, ""):
        payload["confidence"] = confidence
    return payload


def build_ontology_manifest(
    snapshot: Dict[str, Any],
    mappings: Any,
    *,
    entity_types: Optional[Dict[str, str]] = None,
    datasource_names: Optional[Dict[int, str]] = None,
) -> Dict[str, Any]:
    """构建本体模型定义清单。"""
    action_types = [
        _capability_payload(item, "action")
        for item in _as_list(snapshot.get("actions"))
        if isinstance(item, dict)
    ]
    function_types = [
        _capability_payload(item, "function")
        for item in _as_list(snapshot.get("functions"))
        if isinstance(item, dict)
    ]
    mapping_list = [_mapping_payload(item, datasource_names) for item in _mappings(mappings)]

    ontology = {
        "apiName": _first_string(snapshot.get("namespace")),
        "displayName": _first_string(snapshot.get("name"), snapshot.get("namespace")),
        "version": _first_string(snapshot.get("version")),
        "status": _first_string(snapshot.get("status")),
        "domains": [_domain_payload(item) for item in _domains(snapshot)],
        "objectTypes": [_object_type_payload(item, entity_types) for item in _classes(snapshot)],
        "linkTypes": [_link_type_payload(item) for item in _relationships(snapshot)],
        "actionTypes": action_types,
        "functionTypes": function_types,
    }

    manifest: Dict[str, Any] = {
        "contract_version": MANIFEST_CONTRACT_VERSION,
        "description": _MANIFEST_DESCRIPTION,
        "usage": _MANIFEST_USAGE,
        "fieldGlossary": _FIELD_GLOSSARY,
        "ontology": ontology,
        "mappings": mapping_list,
    }
    manifest["stats"] = {
        "domainCount": len(ontology["domains"]),
        "objectTypeCount": len(ontology["objectTypes"]),
        "propertyCount": sum(len(item.get("properties") or []) for item in ontology["objectTypes"]),
        "linkTypeCount": len(ontology["linkTypes"]),
        "actionTypeCount": len(action_types),
        "functionTypeCount": len(function_types),
        "mappingCount": len(mapping_list),
    }
    return manifest


_README_TEMPLATE = """# 本体模型导出包

## 这是什么

本包是 DataGov 平台导出的**本体模型定义**，描述业务的规范化数据模型，包含：

- **业务域**（domains）：业务对象的分类；
- **对象类型**（objectTypes）：业务对象及其属性（字段名、数据类型、中英文名、注释、来源表/字段）；
- **链接类型**（linkTypes）：对象之间的关系（关系名、两端对象、基数）；
- **动作/函数类型**（actionTypes / functionTypes）：对象上可执行的操作与可调用的计算；
- **字段映射**（mappings）：数据源表/字段 到 本体对象/属性 的映射关系。

## 文件说明

- `ontology-manifest.json`：本体模型定义（主文件，各字段含义见其内置的 `fieldGlossary`）。
- `snapshot.json`：完整结构化快照（无损，供二次加工）。
- `README.md`：本说明。

## 怎么用

1. **迁移**：将 `ontology-manifest.json` 导入其他支持数据模型/本体定义的系统；
2. **文档化**：作为数据资产目录与数据治理的模型说明文档；
3. **二次开发**：按 `fieldGlossary` 的字段说明解析 `ontology` 与 `mappings`，生成代码或配置文件；
4. **审计留档**：`snapshot.json` 保留导出时的完整事实源，可用于审计与比对。

## 统计

{stats}
"""


def _stats_text(manifest: Dict[str, Any]) -> str:
    stats = manifest.get("stats") or {}
    return "\n".join(f"- {key}: {value}" for key, value in stats.items())


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _join(values: Any, sep: str = "、") -> str:
    """把列表/单值连接成可读字符串。"""
    if values is None:
        return ""
    items = values if isinstance(values, list) else [values]
    return sep.join(str(item).strip() for item in items if str(item or "").strip())


def _display_width(text: Any) -> int:
    """估算单元格显示宽度（中文按 2 个字符宽度计）。"""
    return sum(2 if ord(ch) > 127 else 1 for ch in str(text or ""))


def _write_data_sheet(wb: Any, title: str, headers: List[str], rows: List[List[Any]]) -> None:
    """写入一张数据表：表头加粗底色、冻结首行、按内容自适应列宽。"""
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    ws = wb.create_sheet(title)
    header_font = Font(bold=True, color="1F2937")
    header_fill = PatternFill("solid", fgColor="DDEBF7")
    ws.append(headers)
    for cell in ws[1]:
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="left", vertical="center")
    for row in rows:
        ws.append(["" if item is None else item for item in row])
    ws.freeze_panes = "A2"
    for index, header in enumerate(headers, start=1):
        cell_widths = [_display_width(header)] + [
            _display_width(row[index - 1]) if index - 1 < len(row) else 0 for row in rows
        ]
        ws.column_dimensions[get_column_letter(index)].width = min(max(max(cell_widths) + 2, 8), 48)


def build_export_xlsx(
    snapshot: Dict[str, Any],
    mappings: Any,
    *,
    entity_types: Optional[Dict[str, str]] = None,
    datasource_names: Optional[Dict[int, str]] = None,
) -> bytes:
    """把本体定义导出为人类可读的多 Sheet Excel 工作簿。"""
    import openpyxl
    from openpyxl.styles import Font

    manifest = build_ontology_manifest(snapshot, mappings, entity_types=entity_types, datasource_names=datasource_names)
    ontology = manifest["ontology"]

    wb = openpyxl.Workbook()
    overview = wb.active
    overview.title = "说明"
    overview["A1"] = "本体模型定义导出"
    overview["A1"].font = Font(bold=True, size=14)
    overview["A3"] = "说明"
    overview["B3"] = manifest["description"]
    overview["A4"] = "用途"
    overview["B4"] = manifest["usage"]
    overview["A6"] = "统计项"
    overview["B6"] = "数量"
    overview["A6"].font = Font(bold=True)
    overview["B6"].font = Font(bold=True)
    stats = manifest["stats"]
    stat_labels = [
        ("domainCount", "业务域"),
        ("objectTypeCount", "对象"),
        ("propertyCount", "属性"),
        ("linkTypeCount", "关系"),
        ("actionTypeCount", "动作"),
        ("functionTypeCount", "函数"),
        ("mappingCount", "字段映射"),
    ]
    for row_index, (key, label) in enumerate(stat_labels, start=7):
        overview.cell(row=row_index, column=1, value=label)
        overview.cell(row=row_index, column=2, value=stats.get(key, 0))
    overview.column_dimensions["A"].width = 16
    overview.column_dimensions["B"].width = 90

    object_rows = [
        [
            obj.get("apiName", ""),
            obj.get("displayName", ""),
            obj.get("englishName", ""),
            obj.get("description", ""),
            obj.get("objectType", ""),
            obj.get("domain", ""),
            _join(obj.get("backingTables")),
            _join(obj.get("primaryKey")),
        ]
        for obj in ontology["objectTypes"]
    ]
    _write_data_sheet(wb, "对象", ["对象键", "中文名", "英文名", "说明", "对象类型", "业务域", "来源表", "主键字段"], object_rows)

    property_rows: List[List[Any]] = []
    for obj in ontology["objectTypes"]:
        for prop in obj.get("properties") or []:
            backing = prop.get("backingColumn") or {}
            property_rows.append([
                obj.get("apiName", ""),
                prop.get("apiName", ""),
                prop.get("displayName", ""),
                prop.get("englishName", ""),
                prop.get("description", ""),
                prop.get("dataType", ""),
                "是" if prop.get("required") else "否",
                "是" if prop.get("primaryKey") else "否",
                backing.get("table", ""),
                backing.get("column", ""),
            ])
    _write_data_sheet(wb, "属性", ["所属对象", "属性键", "中文名", "英文名", "说明", "数据类型", "必填", "主键", "来源表", "来源字段"], property_rows)

    link_rows = [
        [
            item.get("apiName", ""),
            item.get("displayName", ""),
            item.get("englishName", ""),
            item.get("description", ""),
            item.get("sourceObjectType", ""),
            item.get("targetObjectType", ""),
            item.get("cardinality", ""),
            item.get("direction", ""),
        ]
        for item in ontology["linkTypes"]
    ]
    _write_data_sheet(wb, "关系", ["关系键", "中文名", "英文名", "说明", "源对象", "目标对象", "基数", "方向"], link_rows)

    action_rows = [
        [item.get("apiName", ""), item.get("displayName", ""), item.get("englishName", ""), item.get("description", ""), item.get("objectType", "")]
        for item in ontology["actionTypes"]
    ]
    _write_data_sheet(wb, "动作", ["动作键", "中文名", "英文名", "说明", "所属对象"], action_rows)

    function_rows = [
        [item.get("apiName", ""), item.get("displayName", ""), item.get("englishName", ""), item.get("description", ""), item.get("objectType", "")]
        for item in ontology["functionTypes"]
    ]
    _write_data_sheet(wb, "函数", ["函数键", "中文名", "英文名", "说明", "所属对象"], function_rows)

    mapping_rows: List[List[Any]] = []
    for item in manifest["mappings"]:
        source = item.get("source") or {}
        target = item.get("target") or {}
        mapping_rows.append([
            item.get("id", ""),
            source.get("datasourceName", ""),
            source.get("tableName", ""),
            source.get("fieldName", ""),
            source.get("fieldType", ""),
            target.get("objectType", ""),
            target.get("property", ""),
            target.get("dataType", ""),
            item.get("mappingType", ""),
            item.get("confidence", ""),
        ])
    _write_data_sheet(wb, "映射", ["映射ID", "源数据源", "源表", "源字段", "源字段类型", "目标对象", "目标属性", "目标数据类型", "映射方式", "置信度"], mapping_rows)

    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def build_export_artifacts(
    snapshot: Dict[str, Any],
    mappings: Any,
    *,
    entity_types: Optional[Dict[str, str]] = None,
    datasource_names: Optional[Dict[int, str]] = None,
) -> Dict[str, Any]:
    """生成全部导出产物：ontology-manifest.json / ontology.xlsx / snapshot.json / README.md。"""
    manifest = build_ontology_manifest(snapshot, mappings, entity_types=entity_types, datasource_names=datasource_names)
    manifest_json = json.dumps(manifest, ensure_ascii=False, indent=2, default=str)
    snapshot_payload = {
        "contract_version": "datagov-ontology-snapshot/v1",
        "snapshot": snapshot,
        "mapping_definitions": _mappings(mappings),
    }
    snapshot_json = json.dumps(snapshot_payload, ensure_ascii=False, indent=2, default=str)
    xlsx = build_export_xlsx(snapshot, mappings, entity_types=entity_types, datasource_names=datasource_names)
    readme = _README_TEMPLATE.format(stats=_stats_text(manifest))
    content_hash = hashlib.sha256(manifest_json.encode("utf-8")).hexdigest()
    manifest["content_hash"] = content_hash
    manifest_json = json.dumps(manifest, ensure_ascii=False, indent=2, default=str)
    return {
        "ontology-manifest.json": manifest_json,
        "ontology.xlsx": xlsx,
        "snapshot.json": snapshot_json,
        "README.md": readme,
        "content_hash": content_hash,
    }


def build_export_zip(
    snapshot: Dict[str, Any],
    mappings: Any,
    *,
    entity_types: Optional[Dict[str, str]] = None,
    datasource_names: Optional[Dict[int, str]] = None,
) -> bytes:
    """打包为 ZIP 字节流。"""
    artifacts = build_export_artifacts(snapshot, mappings, entity_types=entity_types, datasource_names=datasource_names)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for filename, content in artifacts.items():
            if filename == "content_hash":
                continue
            archive.writestr(filename, content.encode("utf-8") if isinstance(content, str) else content)
    return buffer.getvalue()


__all__ = [
    "MANIFEST_CONTRACT_VERSION",
    "build_export_artifacts",
    "build_export_xlsx",
    "build_export_zip",
    "build_ontology_manifest",
]
