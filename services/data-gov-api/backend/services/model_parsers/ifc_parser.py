"""IFC（BIM 模型）解析：把 IFC 文件解析成「模型结构画像」所需的事实。

两条通道，优先用后者（准确、能解析属性集与空间包含），前置通道保证降级可用：

1. `ifcopenshell`（推荐安装）：完整解析实体、属性集、空间结构与关系；
2. 内置 STEP 文本解析（零依赖）：IFC 是 ISO 10303-21 纯文本格式，直接按语句/参数解析，
   足以拿到 schema、类型统计、楼层、单位、属性集覆盖率、端口与关系数量。
   精度不如 ifcopenshell（不解析几何、不展开继承），但**离线可用、可审计、无商业 SDK**。

注意：本模块只做「确定性解析」，不推断业务含义；业务语义映射属于本体建模环节。
"""

from __future__ import annotations

import re
import zipfile
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Optional, Sequence, Tuple

from .profiling import IFC_RELATION_LABELS, IFC_TYPE_LABELS

#: STEP 实体名是全大写（IFCWALL），统一还原成 IFC 规范写法（IfcWall）再做业务映射。
_IFC_CANONICAL_NAMES: Dict[str, str] = {
    name.upper(): name for name in (*IFC_TYPE_LABELS.keys(), *IFC_RELATION_LABELS.keys())
}


def _canonical_ifc_type(name: Any) -> str:
    text = str(name or "")
    return _IFC_CANONICAL_NAMES.get(text.upper(), text)


def _count_type(type_counter: Counter, name: str) -> int:
    for key in (name, name.upper()):
        if key in type_counter:
            return int(type_counter[key])
    return 0

#: 参与「构件数量」统计的类型（空间结构、类型对象、端口、系统不算构件）
_SPATIAL_TYPES = {
    "IfcProject",
    "IfcSite",
    "IfcBuilding",
    "IfcBuildingStorey",
    "IfcSpace",
    "IfcZone",
    "IfcSpatialZone",
}
_EXCLUDED_ELEMENT_TYPES = {
    "IfcOpeningElement",
    "IfcOpeningStandardCase",
    "IfcAnnotation",
    "IfcVirtualElement",
    "IfcGrid",
    "IfcGridAxis",
    "IfcDistributionPort",
}

#: 采样上限：属性集解析对每个构件做一次属性查询，全量跑大模型会拖慢上传体验
PROPERTY_SAMPLE_LIMIT = 300
SAMPLE_ELEMENT_LIMIT = 8
TYPE_OBJECT_LIMIT = 20
SYSTEM_LIMIT = 20

_STEP_INSTANCE_RE = re.compile(r"^#(\d+)\s*=\s*([A-Za-z0-9_]+)\s*\((.*)\)\s*$", re.S)
_STEP_NUMBER_RE = re.compile(r"^-?\d+(?:\.\d*)?$")


# ---------------------------------------------------------------------------
# 通用工具
# ---------------------------------------------------------------------------


def _decode_ifc_bytes(raw: bytes) -> Tuple[str, str]:
    """IFC 头里声明编码，但老文件常写错，按 utf-8 → cp1252 → latin-1 依次尝试。"""
    for encoding in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return raw.decode(encoding), encoding
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8(replace)"


def read_ifc_text(file_path: str) -> Tuple[str, str]:
    """读取 IFC 文本；`.ifczip`/ZIP 包自动取第一个 .ifc 成员。"""
    raw = Path(file_path).read_bytes()
    if raw[:2] == b"PK":
        with zipfile.ZipFile(file_path) as archive:
            members = [name for name in archive.namelist() if name.lower().endswith(".ifc")]
            if not members:
                raise ValueError("压缩包内没有 .ifc 文件")
            raw = archive.read(members[0])
    return _decode_ifc_bytes(raw)


def _iter_step_statements(text: str) -> Iterator[str]:
    """按 STEP 语句切分：分号结束、单引号内不分号、支持 `''` 转义与 /* */ 注释。"""
    buffer: List[str] = []
    in_string = False
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        if in_string:
            buffer.append(char)
            if char == "'":
                if index + 1 < length and text[index + 1] == "'":
                    buffer.append(text[index + 1])
                    index += 2
                    continue
                in_string = False
            index += 1
            continue
        if char == "'":
            in_string = True
            buffer.append(char)
            index += 1
            continue
        if char == "/" and index + 1 < length and text[index + 1] == "*":
            end = text.find("*/", index + 2)
            index = length if end < 0 else end + 2
            continue
        if char == ";":
            statement = "".join(buffer).strip()
            buffer = []
            if statement:
                yield statement
            index += 1
            continue
        buffer.append(char)
        index += 1
    tail = "".join(buffer).strip()
    if tail:
        yield tail


def _split_step_args(args_text: str) -> List[str]:
    """按顶层逗号切分参数，括号内与字符串内的逗号不切。"""
    parts: List[str] = []
    buffer: List[str] = []
    depth = 0
    in_string = False
    index = 0
    length = len(args_text)
    while index < length:
        char = args_text[index]
        if in_string:
            buffer.append(char)
            if char == "'":
                if index + 1 < length and args_text[index + 1] == "'":
                    buffer.append(args_text[index + 1])
                    index += 2
                    continue
                in_string = False
            index += 1
            continue
        if char == "'":
            in_string = True
            buffer.append(char)
            index += 1
            continue
        if char == "(":
            depth += 1
            buffer.append(char)
            index += 1
            continue
        if char == ")":
            depth -= 1
            buffer.append(char)
            index += 1
            continue
        if char == "," and depth == 0:
            parts.append("".join(buffer).strip())
            buffer = []
            index += 1
            continue
        buffer.append(char)
        index += 1
    parts.append("".join(buffer).strip())
    return parts


def _decode_step_string(token: Any) -> str:
    """解 STEP 字符串：去引号、`''`→`'`、`\\X2\\...\\X0\\`（UTF-16BE）与 `\\S\\` 前缀。"""
    text = str(token or "").strip()
    if len(text) >= 2 and text.startswith("'") and text.endswith("'"):
        text = text[1:-1]
    text = text.replace("''", "'")

    def _unicode_block(match: re.Match) -> str:
        hex_text = match.group(1)
        try:
            return bytes.fromhex(hex_text).decode("utf-16-be", errors="replace")
        except ValueError:
            return hex_text

    text = re.sub(r"\\X2\\([0-9A-Fa-f]+)\\X0\\", _unicode_block, text)
    text = re.sub(r"\\S\\(.)", lambda match: chr(ord(match.group(1)) + 128), text)
    return text.strip()


def _parse_step_number(token: Any) -> Optional[float]:
    text = str(token or "").strip()
    if _STEP_NUMBER_RE.match(text):
        try:
            return float(text)
        except ValueError:
            return None
    return None


# ---------------------------------------------------------------------------
# ifcopenshell 通道（首选）
# ---------------------------------------------------------------------------


def _safe_by_type(model: Any, name: str, include_subtypes: bool = True) -> List[Any]:
    """按类型取实体；schema 里不存在的类型返回空，不抛。

    注意：ifcopenshell 0.9 的 `by_type(include_subtypes=True)` 会把不相干类型也带出来
    （实测 `by_type("IfcSystem")` 返回了 IfcZone），所以「关系/系统」这类必须传
    `include_subtypes=False` 做精确匹配；只有「构件/类型对象」才需要子类展开。
    """
    try:
        return list(model.by_type(name, include_subtypes=include_subtypes))
    except TypeError:  # 老版本 ifcopenshell 没有 include_subtypes 参数
        try:
            return list(model.by_type(name))
        except Exception:
            return []
    except Exception:
        return []


def _header_scalar(value: Any, attribute: str = "") -> Optional[str]:
    """IFC header 在 ifcopenshell 0.9 里是 entity 而不是字符串，取标量属性再转字符串。"""
    if value is None:
        return None
    target = value
    if attribute:
        target = getattr(value, attribute, None)
    if target is None:
        return None
    if isinstance(target, (str, int, float)):
        return str(target)
    # 属性本身仍是 entity（如 author 列表）时，退化为字符串，保证结果可 JSON 序列化
    return str(target)


def _parse_with_ifcopenshell(file_path: str) -> Dict[str, Any]:
    import ifcopenshell  # 延迟导入：未安装时由调用方降级到 STEP 通道
    import ifcopenshell.util.element

    model = ifcopenshell.open(file_path)
    facts: Dict[str, Any] = {"parser": "ifcopenshell", "schema": getattr(model, "schema", None)}

    elements = [
        element
        for element in _safe_by_type(model, "IfcElement")
        if not element.is_a("IfcFeatureElementSubtraction")
        and not element.is_a("IfcVirtualElement")
    ]
    type_counter = Counter(element.is_a() for element in elements)
    facts["element_count"] = len(elements)
    facts["type_counts"] = dict(type_counter)

    facts["spatial"] = {
        "site": len(_safe_by_type(model, "IfcSite")),
        "building": len(_safe_by_type(model, "IfcBuilding")),
        "storey": len(_safe_by_type(model, "IfcBuildingStorey")),
        "space": len(_safe_by_type(model, "IfcSpace")),
    }
    storeys = []
    for storey in _safe_by_type(model, "IfcBuildingStorey"):
        elevation = getattr(storey, "Elevation", None)
        storeys.append(
            {
                "name": getattr(storey, "Name", None),
                "elevation": None if elevation is None else float(elevation),
            }
        )
    facts["storeys"] = storeys

    facts["units"] = _units_from_ifcopenshell(model)
    facts["property_set"] = _property_coverage_from_ifcopenshell(model, elements)
    facts["relationship_counts"] = {
        name: len(_safe_by_type(model, name, include_subtypes=False))
        for name in (
            "IfcRelContainedInSpatialStructure",
            "IfcRelAggregates",
            "IfcRelNests",
            "IfcRelDefinesByProperties",
            "IfcRelDefinesByType",
            "IfcRelConnectsElements",
            "IfcRelConnectsPorts",
            "IfcRelConnectsPortToElement",
            "IfcRelReferencedInSpatialStructure",
            "IfcRelAssignsToGroup",
            "IfcRelAssociatesMaterial",
            "IfcRelAssociatesClassification",
            "IfcRelAssociatesDocument",
        )
    }
    facts["ports"] = {
        "count": len(_safe_by_type(model, "IfcDistributionPort")),
        "connected_via_rel": len(_safe_by_type(model, "IfcRelConnectsPorts", include_subtypes=False)),
        "port_to_element": len(_safe_by_type(model, "IfcRelConnectsPortToElement", include_subtypes=False)),
    }
    systems = []
    for system in (
        _safe_by_type(model, "IfcDistributionSystem")
        + _safe_by_type(model, "IfcSystem", include_subtypes=False)
    ):
        name = getattr(system, "Name", None) or getattr(system, "LongName", None)
        systems.append({"name": name, "ifc_type": system.is_a()})
        if len(systems) >= SYSTEM_LIMIT:
            break
    facts["systems"] = systems
    facts["type_objects"] = [
        {"ifc_type": item.is_a(), "name": getattr(item, "Name", None)}
        for item in _safe_by_type(model, "IfcElementType")[:TYPE_OBJECT_LIMIT]
    ]
    header = getattr(model, "header", None)
    file_name_entity = getattr(header, "file_name", None) if header is not None else None
    facts["header"] = {
        "file_name": _header_scalar(file_name_entity, "name"),
        "originating_system": _header_scalar(file_name_entity, "originating_system"),
        "preprocessor_version": _header_scalar(file_name_entity, "preprocessor_version"),
        "timestamp": _header_scalar(file_name_entity, "time_stamp"),
    }

    samples = []
    for element in elements[:SAMPLE_ELEMENT_LIMIT]:
        samples.append(
            {
                "global_id": _header_scalar(element, "GlobalId"),
                "ifc_type": element.is_a(),
                "name": _header_scalar(element, "Name"),
                "object_type": _header_scalar(element, "ObjectType"),
            }
        )
    warnings: List[str] = []
    if elements and len(elements) > PROPERTY_SAMPLE_LIMIT:
        warnings.append(
            f"属性集覆盖率仅基于前 {PROPERTY_SAMPLE_LIMIT} 个构件抽样，未全量解析（性能保护）"
        )
    return {"facts": facts, "samples": samples, "warnings": warnings}


#: IFC 单位前缀 + 单位名 → 可读写法（BIM 里 METRE 是名称，前缀才决定量级）
_SI_UNIT_LABELS = {
    ("MILLI", "METRE"): "mm",
    ("CENTI", "METRE"): "cm",
    ("DECI", "METRE"): "dm",
    ("KILO", "METRE"): "km",
    ("", "METRE"): "m",
    ("", "SQUARE_METRE"): "m²",
    ("MILLI", "SQUARE_METRE"): "mm²",
    ("", "CUBIC_METRE"): "m³",
    ("MILLI", "CUBIC_METRE"): "mm³",
}


def _si_unit_label(prefix: Any, name: Any) -> str:
    prefix_text = str(prefix or "").strip(".").upper()
    name_text = str(name or "").strip(".").upper()
    if not name_text:
        return ""
    mapped = _SI_UNIT_LABELS.get((prefix_text, name_text))
    if mapped:
        return mapped
    fallback_prefix = {"MILLI": "m", "CENTI": "c", "KILO": "k", "DECI": "d"}.get(prefix_text, "")
    return f"{fallback_prefix}{name_text.lower()}"


def _units_from_ifcopenshell(model: Any) -> Dict[str, str]:
    units: Dict[str, str] = {}
    # 只认项目 UnitsInContext 指到的那一组：文件里可能有第二套未使用的单位定义
    assignment = None
    for project in _safe_by_type(model, "IfcProject") + _safe_by_type(model, "IfcContext"):
        assignment = getattr(project, "UnitsInContext", None)
        if assignment is not None:
            break
    assignments = [assignment] if assignment is not None else _safe_by_type(model, "IfcUnitAssignment")
    for item in assignments:
        for unit in getattr(item, "Units", None) or []:
            if not unit.is_a("IfcSIUnit"):
                continue
            unit_type = str(getattr(unit, "UnitType", "") or "").strip(".").lower()
            unit_type = unit_type.replace("unit", "") or "unknown"
            value = _si_unit_label(getattr(unit, "Prefix", None), getattr(unit, "Name", None))
            if value:
                units[unit_type] = value
    return units


def _property_coverage_from_ifcopenshell(model: Any, elements: Sequence[Any]) -> Dict[str, Any]:
    import ifcopenshell.util.element

    sampled = list(elements[:PROPERTY_SAMPLE_LIMIT])
    with_pset = 0
    property_counter: Counter = Counter()
    for element in sampled:
        try:
            psets = ifcopenshell.util.element.get_psets(element)
        except Exception:  # 单个构件属性异常不能拖垮整份文件
            continue
        if psets:
            with_pset += 1
            for pset_values in psets.values():
                if isinstance(pset_values, dict):
                    property_counter.update(
                        key for key in pset_values.keys() if key and key != "id"
                    )
    return {
        "sampled": len(sampled),
        "with_property_set": with_pset,
        "coverage_ratio": (with_pset / len(sampled)) if sampled else None,
        "top_properties": [name for name, _ in property_counter.most_common(20)],
        "property_count": len(property_counter),
    }


# ---------------------------------------------------------------------------
# STEP 文本通道（零依赖降级）
# ---------------------------------------------------------------------------


def _entity_type_counts(type_counter: Counter) -> Dict[str, int]:
    return {
        name: count
        for name, count in type_counter.items()
        if name.upper().startswith("IFC")
    }


#: 构件类型名的后缀白名单：STEP 通道没有 schema 继承信息，只能按命名约定识别构件，
#: 宁可少算（把未知类型留给 ifcopenshell 通道），也不能把单位/属性/关系算成构件。
_PRODUCT_TYPE_SUFFIXES = (
    "WALL",
    "DOOR",
    "WINDOW",
    "SLAB",
    "ROOF",
    "COLUMN",
    "BEAM",
    "MEMBER",
    "PLATE",
    "STAIR",
    "RAILING",
    "COVERING",
    "FOOTING",
    "PILE",
    "FURNITURE",
    "FURNISHINGELEMENT",
    "FIXTURE",
    "OUTLET",
    "VALVE",
    "PUMP",
    "CHIMNEY",
    "SEGMENT",
    "FITTING",
    "TERMINAL",
    "CONTROLLER",
    "PROXY",
    "ELEMENTASSEMBLY",
    "BUILDINGELEMENT",
    "SANITARYTERMINAL",
    "AIRTERMINAL",
    "LIGHTFIXTURE",
    "CHAMBERELEMENT",
    "SHADINGDEVICE",
    "RAMP",
    "FLIGHT",
    "CURTAINWALL",
    "OPENINGELEMENT",
    "DISTRIBUTIONELEMENT",
)


def _is_element_type(ifc_type: str) -> bool:
    name = ifc_type or ""
    if name in _SPATIAL_TYPES or name in _EXCLUDED_ELEMENT_TYPES:
        return False
    upper = name.upper()
    if upper.endswith(("TYPE", "STYLE", "SYSTEM", "GROUP", "PORT", "ZONE")):
        return False
    if upper.startswith("IFCREL"):
        return False
    return upper.endswith(_PRODUCT_TYPE_SUFFIXES)


def _parse_with_step_text(file_path: str) -> Dict[str, Any]:
    text, encoding = read_ifc_text(file_path)
    entities: Dict[str, Tuple[str, List[str]]] = {}
    schema: Optional[str] = None
    for statement in _iter_step_statements(text):
        if statement.upper().startswith("FILE_SCHEMA"):
            raw_schema = _decode_step_string(
                statement[statement.find("(") + 1 : statement.rfind(")")]
            )
            # FILE_SCHEMA(('IFC4')) → 去掉外层括号与引号，保留 'IFC4'
            schema = raw_schema.strip().strip("()").strip().strip("'\"") or None
            continue
        match = _STEP_INSTANCE_RE.match(statement)
        if not match:
            continue
        _, ifc_type, args_text = match.groups()
        entities[match.group(1)] = (ifc_type, _split_step_args(args_text))

    type_counter = Counter(ifc_type for ifc_type, _ in entities.values())
    if not entities and not schema:
        raise ValueError("不是有效的 IFC/STEP 文本：未发现 FILE_SCHEMA 或 DATA 段实体")
    facts: Dict[str, Any] = {
        "parser": "step_text",
        "encoding": encoding,
        "schema": schema,
    }

    def _instances(*names: str) -> List[Tuple[str, List[str]]]:
        wanted = {name.upper() for name in names}
        return [item for item in entities.values() if item[0].upper() in wanted]

    element_types = {name for name in type_counter if _is_element_type(name)}
    facts["element_count"] = sum(type_counter[name] for name in element_types)
    facts["type_counts"] = {
        _canonical_ifc_type(name): type_counter[name] for name in element_types
    }
    facts["spatial"] = {
        "site": _count_type(type_counter, "IfcSite"),
        "building": _count_type(type_counter, "IfcBuilding"),
        "storey": _count_type(type_counter, "IfcBuildingStorey"),
        "space": _count_type(type_counter, "IfcSpace"),
    }

    storeys = []
    for _, args in _instances("IfcBuildingStorey"):
        name = _decode_step_string(args[2]) if len(args) > 2 else ""
        elevation = _parse_step_number(args[9]) if len(args) > 9 else None
        storeys.append({"name": name or None, "elevation": elevation})
    facts["storeys"] = storeys

    facts["units"] = _units_from_step_entities(entities)
    facts["property_set"] = _property_coverage_from_step(entities, type_counter)
    facts["relationship_counts"] = {
        _canonical_ifc_type(name): count
        for name, count in type_counter.items()
        if name.upper().startswith("IFCREL")
    }
    facts["ports"] = {
        "count": _count_type(type_counter, "IfcDistributionPort"),
        "connected_via_rel": _count_type(type_counter, "IfcRelConnectsPorts"),
        "port_to_element": _count_type(type_counter, "IfcRelConnectsPortToElement"),
    }
    systems = []
    for ifc_type, args in _instances("IfcDistributionSystem", "IfcSystem"):
        name = _decode_step_string(args[2]) if len(args) > 2 else ""
        systems.append({"name": name or None, "ifc_type": _canonical_ifc_type(ifc_type)})
        if len(systems) >= SYSTEM_LIMIT:
            break
    facts["systems"] = systems
    facts["type_objects"] = [
        {
            "ifc_type": _canonical_ifc_type(ifc_type),
            "name": _decode_step_string(args[2]) if len(args) > 2 else None,
        }
        for ifc_type, args in _instances("IfcElementType", "IfcTypeObject")[:TYPE_OBJECT_LIMIT]
    ]
    facts["header"] = {}

    samples = []
    for ifc_type, args in entities.values():
        if ifc_type not in element_types:
            continue
        samples.append(
            {
                "global_id": _decode_step_string(args[0]) if args else None,
                "ifc_type": _canonical_ifc_type(ifc_type),
                "name": _decode_step_string(args[2]) if len(args) > 2 else None,
                "object_type": _decode_step_string(args[4]) if len(args) > 4 else None,
            }
        )
        if len(samples) >= SAMPLE_ELEMENT_LIMIT:
            break

    warnings = ["使用内置 STEP 文本解析（未安装 ifcopenshell）：不解析几何与继承展开，属性集覆盖为近似值"]
    return {"facts": facts, "samples": samples, "warnings": warnings}


def _units_from_step_entities(entities: Dict[str, Tuple[str, List[str]]]) -> Dict[str, str]:
    # 只认 IfcProject/IfcContext.UnitsInContext 指到的那一组单位：
    # 文件里可能同时存在「毫米」和「米」两套定义，只取项目实际引用的那套。
    project_unit_refs: List[str] = []
    for ifc_type, args in entities.values():
        if ifc_type.upper() in {"IFCPROJECT", "IFCCONTEXT"} and len(args) > 8:
            project_unit_refs.extend(re.findall(r"#(\d+)", args[8]))
    assignment_unit_refs: List[str] = []
    for reference in project_unit_refs:
        item = entities.get(reference)
        if item and item[0].upper() == "IFCUNITASSIGNMENT" and item[1]:
            assignment_unit_refs.extend(re.findall(r"#(\d+)", item[1][0]))

    targets = assignment_unit_refs or [
        entity_id
        for entity_id, (ifc_type, _) in entities.items()
        if ifc_type.upper() == "IFCSIUNIT"
    ]
    units: Dict[str, str] = {}
    for entity_id in targets:
        item = entities.get(entity_id)
        if not item:
            continue
        ifc_type, args = item
        if ifc_type.upper() != "IFCSIUNIT" or len(args) < 4:
            continue
        unit_type = str(args[1] or "").strip(".").lower().replace("unit", "") or "unknown"
        prefix = args[2]
        name = args[3]
        if str(prefix).strip() in {"$", ""}:
            prefix = ""
        value = _si_unit_label(prefix, name)
        if value:
            units[unit_type] = value
    return units


def _property_coverage_from_step(
    entities: Dict[str, Tuple[str, List[str]]],
    type_counter: Counter,
) -> Dict[str, Any]:
    """STEP 通道：用 `IfcRelDefinesByProperties.RelatedObjects` 估算属性集覆盖率。"""
    element_ids = {
        entity_id
        for entity_id, (ifc_type, _) in entities.items()
        if _is_element_type(ifc_type)
    }
    covered: set = set()
    property_counter: Counter = Counter()
    for ifc_type, args in entities.values():
        if ifc_type.upper() == "IFCRELDEFINESBYPROPERTIES" and len(args) >= 5:
            for reference in re.findall(r"#(\d+)", args[4]):
                if reference in element_ids:
                    covered.add(reference)
        elif ifc_type.upper() == "IFCPROPERTYSINGLEVALUE" and args:
            name = _decode_step_string(args[0])
            if name:
                property_counter[name] += 1

    element_count = len(element_ids)
    return {
        "sampled": element_count,
        "with_property_set": len(covered),
        "coverage_ratio": (len(covered) / element_count) if element_count else None,
        "top_properties": [name for name, _ in property_counter.most_common(20)],
        "property_count": len(property_counter),
        "note": "STEP 通道按关系引用统计覆盖，未解析属性集成员明细",
    }


# ---------------------------------------------------------------------------
# 公共入口
# ---------------------------------------------------------------------------


def parse_ifc(file_path: str) -> Dict[str, Any]:
    """解析 IFC 文件；优先 ifcopenshell，未安装时降级到内置 STEP 解析。

    返回 `{"facts", "samples", "warnings"}`，不抛业务异常（文件损坏仍抛 ValueError）。
    """
    try:
        return _parse_with_ifcopenshell(file_path)
    except ImportError:
        return _parse_with_step_text(file_path)
    except Exception as exc:  # ifcopenshell 对个别文件会抛底层错误，降级再试一次
        try:
            fallback = _parse_with_step_text(file_path)
            fallback["warnings"].append(f"ifcopenshell 解析失败，已降级 STEP 通道：{exc}")
            fallback["facts"]["parser"] = "step_text(fallback)"
            return fallback
        except Exception:
            raise exc


def ifc_parser_available() -> bool:
    """当前环境是否装了 ifcopenshell（用于结果里标注解析通道，不是能力开关）。"""
    try:
        import ifcopenshell  # noqa: F401

        return True
    except Exception:
        return False
