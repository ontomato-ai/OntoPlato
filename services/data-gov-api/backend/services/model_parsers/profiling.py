"""模型结构画像：把 IFC / DXF 解析出的事实组装成统一的「模型结构画像」。

设计口径（与 `services/document_structure_profile.py` 一致）：
- 解析阶段**能确定的事实**才记，拿不到就记 `None` 或省略，不猜、不补默认值；
- 画像里同时给「机器可读事实」（`facts`）和「人/模型可读摘要」（`summary`），
  摘要只做**确定性模板渲染**，不掺 LLM 生成，保证同一份文件多次解析结果一致；
- 业务对象候选只做**类型到中文名的映射**，不在这里推断业务含义（那是本体建模的活）。

这个模块是纯函数集合，不依赖 ifcopenshell / ezdxf，便于单测与离线环境。
"""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Sequence

# IFC 构件类型 → 中文业务对象名（覆盖常见建筑/机电构件，未收录的保留 IFC 原名）
IFC_TYPE_LABELS: Dict[str, str] = {
    # 空间结构
    "IfcProject": "项目",
    "IfcSite": "场地",
    "IfcBuilding": "建筑单体",
    "IfcBuildingStorey": "楼层",
    "IfcSpace": "空间/房间",
    "IfcZone": "区域",
    # 建筑构件
    "IfcWall": "墙",
    "IfcWallStandardCase": "墙（标准）",
    "IfcCurtainWall": "幕墙",
    "IfcDoor": "门",
    "IfcWindow": "窗",
    "IfcSlab": "楼板",
    "IfcRoof": "屋面",
    "IfcChimney": "烟囱",
    "IfcColumn": "柱",
    "IfcBeam": "梁",
    "IfcMember": "杆件",
    "IfcPlate": "板",
    "IfcStair": "楼梯",
    "IfcStairFlight": "梯段",
    "IfcRailing": "栏杆",
    "IfcRamp": "坡道",
    "IfcCovering": "面层/铺装",
    "IfcFooting": "基础",
    "IfcPile": "桩",
    "IfcBuildingElementProxy": "通用构件",
    # 机电（拟合判断最相关）
    "IfcPipeSegment": "管段",
    "IfcPipeFitting": "管件",
    "IfcValve": "阀门",
    "IfcPump": "泵",
    "IfcSanitaryTerminal": "卫浴终端",
    "IfcFlowTerminal": "末端设备",
    "IfcFlowController": "流量控制设备",
    "IfcDuctSegment": "风管段",
    "IfcDuctFitting": "风管管件",
    "IfcAirTerminal": "风口",
    "IfcCableCarrierSegment": "桥架段",
    "IfcCableSegment": "电缆段",
    "IfcLightFixture": "灯具",
    "IfcOutlet": "插座",
    "IfcElectricDistributionBoard": "配电箱",
    "IfcDistributionSystem": "机电系统",
    "IfcDistributionPort": "连接端口",
    "IfcDistributionChamberElement": "检查井/管井",
    "IfcDistributionElement": "机电构件",
    # 其他
    "IfcFurnishingElement": "家具",
    "IfcFurniture": "家具",
    "IfcAnnotation": "标注",
    "IfcElementAssembly": "构件组",
    "IfcOpeningElement": "洞口",
    "IfcBuildingElementType": "构件类型",
    "IfcElementType": "构件类型",
    "IfcDoorStyle": "门类型",
    "IfcWindowStyle": "窗类型",
    "IfcWallType": "墙类型",
    "IfcSlabType": "楼板类型",
    "IfcSystem": "系统",
    "IfcGroup": "分组",
}

# DXF 图元类型 → 中文名
DXF_TYPE_LABELS: Dict[str, str] = {
    "LINE": "直线",
    "LWPOLYLINE": "轻量多段线",
    "POLYLINE": "多段线",
    "CIRCLE": "圆",
    "ARC": "圆弧",
    "ELLIPSE": "椭圆",
    "SPLINE": "样条曲线",
    "TEXT": "单行文字",
    "MTEXT": "多行文字",
    "ATTDEF": "属性定义",
    "ATTRIB": "块属性",
    "INSERT": "块参照",
    "DIMENSION": "尺寸标注",
    "HATCH": "填充",
    "LEADER": "引线",
    "MLEADER": "多重引线",
    "POINT": "点",
    "SOLID": "实体填充",
    "3DFACE": "三维面",
    "VIEWPORT": "视口",
}

# 拟合/配套判断最相关的 IFC 关系类型 → 中文说明
IFC_RELATION_LABELS: Dict[str, str] = {
    "IfcRelContainedInSpatialStructure": "构件所属空间（楼层/房间）",
    "IfcRelAggregates": "分解聚合关系",
    "IfcRelNests": "嵌套关系",
    "IfcRelDefinesByProperties": "属性集挂载",
    "IfcRelDefinesByType": "构件类型归属",
    "IfcRelConnectsElements": "构件直接连接",
    "IfcRelConnectsPorts": "端口对端口连接（可接性证据）",
    "IfcRelConnectsPortToElement": "端口挂到构件",
    "IfcRelReferencedInSpatialStructure": "跨空间引用",
    "IfcRelAssignsToGroup": "分组归属（系统/区域）",
    "IfcRelAssignsToGroupByFactor": "分组归属（带系数）",
    "IfcRelAssociatesMaterial": "材质关联",
    "IfcRelAssociatesClassification": "分类关联",
    "IfcRelAssociatesDocument": "文档关联",
}

_FORMAT_LABELS: Dict[str, str] = {
    "ifc": "IFC（BIM 模型）",
    "dxf": "DXF（CAD 图纸）",
    "dwg": "DWG（AutoCAD 原生图纸）",
    "rvt": "RVT（Revit 原生模型）",
    "gltf": "glTF/GLB（三维场景模型）",
    "obj": "OBJ（网格模型）",
    "stl": "STL（网格模型）",
    "fbx": "FBX（网格/动画模型）",
    "step": "STEP（机械 CAD 模型）",
    "3dm": "3DM（Rhino 模型）",
}

#: 当前内置解析器覆盖的格式。其余格式只做格式识别 + 明确回退，不假装能解析。
PARSEABLE_FORMATS = ("ifc", "dxf")


def format_label(format_key: str) -> str:
    return _FORMAT_LABELS.get(str(format_key or "").lower(), str(format_key or "").upper())


def is_parseable_format(format_key: str) -> bool:
    return str(format_key or "").lower() in PARSEABLE_FORMATS


def business_object_label(ifc_type: str) -> str:
    """IFC 类型名 → 中文业务对象名；未收录时原样返回，避免编造。"""
    text = str(ifc_type or "")
    return IFC_TYPE_LABELS.get(text, text)


def dxf_type_label(dxf_type: str) -> str:
    text = str(dxf_type or "")
    return DXF_TYPE_LABELS.get(text, text)


def relation_label(ifc_relation: str) -> str:
    text = str(ifc_relation or "")
    return IFC_RELATION_LABELS.get(text, text)


def _fmt_int(value: Any) -> str:
    try:
        return f"{int(value):,}"
    except (TypeError, ValueError):
        return "0"


def _fmt_ratio(value: Any) -> str:
    try:
        return f"{float(value) * 100:.0f}%"
    except (TypeError, ValueError):
        return "—"


def _fmt_size(value: Any) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "未知大小"
    for unit in ("B", "KB", "MB", "GB"):
        if number < 1024 or unit == "GB":
            return f"{number:.0f}{unit}" if unit == "B" else f"{number:.1f}{unit}"
        number /= 1024.0
    return "未知大小"


def json_safe(value: Any) -> Any:
    """把解析事实收敛成可 JSON 序列化的结构。

    解析器偶尔会把第三方库对象（如 ifcopenshell 的 entity）带进事实里；
    这里统一转成字符串，避免上传/落库阶段因为一个元数据字段直接 500。
    """
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {str(key): json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [json_safe(item) for item in value]
    return str(value)


def _top_items(type_counts: Mapping[str, int], limit: int = 8) -> List[Dict[str, Any]]:
    """按数量取前 N 类构件，保留中文业务名（用于摘要与前端展示）。"""
    items = sorted(
        ((str(name), int(count)) for name, count in (type_counts or {}).items()),
        key=lambda item: (-item[1], item[0]),
    )
    return [
        {"ifc_type": name, "label": business_object_label(name), "count": count}
        for name, count in items[:limit]
    ]


def build_ifc_summary(facts: Mapping[str, Any]) -> str:
    """IFC 模型画像 → 中文摘要（确定性模板，不含 LLM 生成）。"""
    facts = facts or {}
    lines: List[str] = []
    schema = facts.get("schema") or "IFC"
    element_count = facts.get("element_count") or 0
    spatial = facts.get("spatial") or {}
    storeys = facts.get("storeys") or []
    header = f"{schema} 模型，共 {_fmt_int(element_count)} 个构件"
    spatial_parts = [
        f"{label} {_fmt_int(spatial.get(key))} 个"
        for key, label in (("site", "场地"), ("building", "单体"), ("storey", "楼层"), ("space", "空间"))
        if spatial.get(key)
    ]
    if spatial_parts:
        header += "（" + "、".join(spatial_parts) + "）"
    lines.append(header + "。")

    if storeys:
        storey_text = "、".join(
            f"{item.get('name') or '未命名楼层'}"
            + (
                f"（标高 {item.get('elevation')}）"
                if item.get("elevation") is not None
                else ""
            )
            for item in storeys[:6]
        )
        lines.append(f"楼层：{storey_text}" + ("…" if len(storeys) > 6 else "") + "。")

    top = _top_items(facts.get("type_counts") or {})
    if top:
        lines.append(
            "构件类型 Top："
            + "、".join(f"{item['label']}({item['ifc_type']}) {item['count']}" for item in top)
            + "。"
        )

    pset = facts.get("property_set") or {}
    if pset:
        sampled = pset.get("sampled") or 0
        with_pset = pset.get("with_property_set") or 0
        coverage = pset.get("coverage_ratio")
        pset_line = (
            f"属性集覆盖：抽样 {_fmt_int(sampled)} 个构件中 {_fmt_int(with_pset)} 个带属性集"
            f"（覆盖率 {_fmt_ratio(coverage)}）"
        )
        top_props = [str(name) for name in (pset.get("top_properties") or [])[:6] if name]
        if top_props:
            pset_line += "，高频属性：" + "、".join(top_props)
        lines.append(pset_line + "。")

    units = (facts.get("units") or {}).get("length")
    if units:
        lines.append(f"长度单位：{units}。")

    rel_counts = facts.get("relationship_counts") or {}
    if rel_counts:
        rel_parts = [
            f"{relation_label(name)} {_fmt_int(count)}"
            for name, count in sorted(rel_counts.items(), key=lambda item: (-int(item[1]), item[0]))[:6]
            if count
        ]
        if rel_parts:
            lines.append("关系：" + "、".join(rel_parts) + "。")

    ports = facts.get("ports") or {}
    systems = facts.get("systems") or []
    fit_parts: List[str] = []
    if ports.get("count"):
        fit_parts.append(f"{_fmt_int(ports.get('count'))} 个连接端口")
    if ports.get("connected_via_rel"):
        fit_parts.append(f"{_fmt_int(ports.get('connected_via_rel'))} 条端口连接关系")
    if systems:
        fit_parts.append("、".join(str(item.get("name") or item.get("ifc_type")) for item in systems[:5]) + " 等系统分组")
    if fit_parts:
        lines.append("拟合判断可用信号：" + "；".join(fit_parts) + "。")
    else:
        lines.append("拟合判断可用信号：未发现端口/系统/连接关系，配套性判断需要外部参数或人工确认。")

    type_objects = facts.get("type_objects") or []
    if type_objects:
        names = [str(item.get("name") or item.get("ifc_type")) for item in type_objects[:5] if item.get("name")]
        if names:
            lines.append("类型对象（可复用族/型号）：" + "、".join(names) + "。")
    return "".join(lines)


def build_dxf_summary(facts: Mapping[str, Any]) -> str:
    """DXF 图纸画像 → 中文摘要（确定性模板）。"""
    facts = facts or {}
    lines: List[str] = []
    version = facts.get("dxf_version") or "DXF"
    entity_count = facts.get("entity_count") or 0
    lines.append(
        f"{version} 图纸，图元 {_fmt_int(entity_count)} 个，图层 {_fmt_int(facts.get('layer_count'))} 个，"
        f"块定义 {_fmt_int(facts.get('block_count'))} 个，尺寸标注 {_fmt_int(facts.get('dimension_count'))} 个。"
    )
    units = facts.get("units")
    if units:
        lines.append(f"图纸单位：{units}。")
    layer_names = [str(item.get("name")) for item in (facts.get("layers") or [])[:8] if item.get("name")]
    if layer_names:
        lines.append("图层：" + "、".join(layer_names) + ("…" if facts.get("layer_count", 0) > len(layer_names) else "") + "。")
    top = [
        {"type": name, "count": count}
        for name, count in sorted(
            ((str(k), int(v)) for k, v in (facts.get("type_counts") or {}).items()),
            key=lambda item: (-item[1], item[0]),
        )[:8]
    ]
    if top:
        lines.append(
            "图元构成："
            + "、".join(f"{dxf_type_label(item['type'])} {item['count']}" for item in top)
            + "。"
        )
    title_block = facts.get("title_block") or {}
    if title_block:
        pairs = [f"{key}={value}" for key, value in list(title_block.items())[:8]]
        lines.append("图签/属性：" + "、".join(pairs) + "。")
    texts = [str(item) for item in (facts.get("texts") or [])[:10] if str(item).strip()]
    if texts:
        lines.append("图面文字样例：" + "；".join(texts) + "。")
    box = facts.get("bounding_box") or {}
    size = box.get("size") or []
    if len(size) == 3:
        try:
            lines.append("图形范围：" + " × ".join(f"{float(value):.1f}" for value in size) + f"（单位 {units or '图纸单位'}）。")
        except (TypeError, ValueError):
            pass
    lines.append("说明：CAD 图纸只提供图层/块/文字等几何与标注线索，业务含义需结合图签、命名规则与人工确认。")
    return "".join(lines)


def build_model_summary(format_key: str, facts: Mapping[str, Any]) -> str:
    key = str(format_key or "").lower()
    if key == "ifc":
        return build_ifc_summary(facts)
    if key == "dxf":
        return build_dxf_summary(facts)
    return f"{format_label(key)} 文件已识别，但暂无内置解析器。"


def build_parse_result(
    *,
    format_key: str,
    file_name: str,
    file_size: Optional[int],
    facts: Mapping[str, Any],
    parser: str,
    parser_available: bool = True,
    warnings: Optional[Sequence[str]] = None,
    samples: Optional[Sequence[Mapping[str, Any]]] = None,
    content_type: str = "",
) -> Dict[str, Any]:
    """组装统一的模型解析结果。

    返回结构刻意与文档解析结果**同形**（`kind`/`text`/`summary`/`chunks`/`sections`），
    这样 `inspect_uploaded_file` 的调用方不需要为模型文件写第二套分支。
    """
    facts = json_safe(dict(facts or {}))
    format_key = str(format_key or "").lower()
    summary = build_model_summary(format_key, facts)
    # IFC 的 type_counts 是业务构件；DXF 的 type_counts 是图元，不能混称「业务对象」
    if format_key == "ifc":
        objects = [
            {"ifc_type": item["ifc_type"], "label": item["label"], "count": item["count"]}
            for item in _top_items(facts.get("type_counts") or {}, limit=20)
        ]
        entity_types: List[Dict[str, Any]] = []
    else:
        objects = []
        entity_types = [
            {"type": name, "label": dxf_type_label(name), "count": count}
            for name, count in sorted(
                ((str(k), int(v)) for k, v in (facts.get("type_counts") or {}).items()),
                key=lambda item: (-item[1], item[0]),
            )[:20]
        ]
    relations = [
        {"ifc_type": name, "label": relation_label(name), "count": int(count)}
        for name, count in sorted(
            ((str(k), int(v)) for k, v in (facts.get("relationship_counts") or {}).items()),
            key=lambda item: (-item[1], item[0]),
        )
        if int(count) > 0
    ]
    label = format_label(format_key)
    result: Dict[str, Any] = {
        "kind": "model_file",
        "file_type": "model",
        "file_name": file_name,
        "file_size": file_size,
        "format": str(format_key or "").lower(),
        "format_label": label,
        "parser": parser,
        "parser_available": bool(parser_available),
        "content_type": content_type,
        # 与文档解析对齐的通用字段：模型文件没有章节/分片，给空数组而不是缺失键
        "text": summary,
        "text_preview": summary[:2000],
        "summary": summary,
        "sections": [],
        "chapters": [],
        "chapter_count": 0,
        "chunks": (
            [{"chunk_index": 0, "content": summary, "summary": summary[:160]}]
            if summary
            else []
        ),
        "chunk_count": 1 if summary else 0,
        "char_count": len(summary),
        "facts": facts,
        "business_objects": objects,
        "entity_types": entity_types,
        "relations": relations,
        "samples": [json_safe(dict(item)) for item in (samples or [])],
        "warnings": [str(item) for item in (warnings or []) if str(item).strip()],
        "capabilities": {
            # 模型文件不是文档：能用于本体建模，但不进知识提取的文档分片链路
            "can_extract_knowledge": False,
            "can_model_ontology": True,
            "can_sync_data": False,
            "has_structured_tables": bool(objects),
            "has_document_chunks": False,
            "has_geometry": True,
            "has_bim_relations": bool(relations),
        },
    }
    return result
