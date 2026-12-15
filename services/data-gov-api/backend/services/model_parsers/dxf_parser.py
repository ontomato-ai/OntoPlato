"""DXF（CAD 图纸）解析：把图纸解析成「模型结构画像」所需的事实。

两条通道：

1. `ezdxf`（推荐安装）：完整解析图层、块、图元、文字与包围盒；
2. 内置 ASCII DXF 组码解析（零依赖）：DXF 是「组码 + 值」逐行文本，直接按组码状态机读取，
   能拿到版本、单位、图层、块名、图元构成、图面文字与图签属性，不解析几何坐标。

口径：图纸解析只产出**线索**（图层名、块名、文字、标注），业务含义由本体建模 + 人工确认补齐。
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

#: DXF 组码 $INSUNITS 取值 → 可读单位
_INSUNITS_LABELS = {
    0: "无单位（沿用绘图约定）",
    1: "英寸",
    2: "英尺",
    4: "毫米",
    5: "厘米",
    6: "米",
    8: "微英寸",
    9: "密尔",
    10: "码",
    13: "微米",
    14: "分米",
    15: "十米",
    16: "百米",
    17: "千米",
}

_TEXT_TYPE_LIMIT = 30
_LAYER_LIMIT = 40
_BLOCK_LIMIT = 40
_TITLE_BLOCK_LIMIT = 20

#: HEADER 变量名映射（保留原始大小写无意义，统一内部键更好测）
_HEADER_VARIABLE_KEYS = {
    "ACADVER": "dxf_version",
    "INSUNITS": "ins_units",
    "MEASUREMENT": "measurement",
    "DWGCODEPAGE": "code_page",
}


def _iter_dxf_group_pairs(text: str) -> Iterator[Tuple[int, str]]:
    """遍历 ASCII DXF 的「组码 / 值」对（每两行一组）。"""
    lines = text.splitlines()
    index = 0
    total = len(lines)
    while index + 1 < total:
        code_text = lines[index].strip()
        value = lines[index + 1].strip()
        try:
            code = int(code_text)
        except ValueError:
            index += 1
            continue
        yield code, value
        index += 2


def _read_dxf_text(file_path: str) -> Tuple[str, str]:
    raw = Path(file_path).read_bytes()
    if raw[:22].lstrip().startswith(b"AutoCAD Binary DXF"):
        raise ValueError("二进制 DXF 暂不支持，请另存为 ASCII DXF 或导出 PDF")
    for encoding in ("utf-8-sig", "utf-8", "cp936", "cp1252", "latin-1"):
        try:
            return raw.decode(encoding), encoding
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8(replace)"


# ---------------------------------------------------------------------------
# ezdxf 通道（首选）
# ---------------------------------------------------------------------------


def _parse_with_ezdxf(file_path: str) -> Dict[str, Any]:
    import ezdxf  # 延迟导入：未安装时降级到组码解析

    doc = ezdxf.readfile(file_path)
    modelspace = doc.modelspace()

    type_counter = Counter(entity.dxftype() for entity in modelspace)
    facts: Dict[str, Any] = {
        "parser": "ezdxf",
        "dxf_version": getattr(doc, "dxfversion", None),
        "encoding": getattr(doc, "encoding", None),
        "entity_count": sum(type_counter.values()),
        "type_counts": dict(type_counter),
    }

    insunits = doc.header.get("$INSUNITS")
    facts["units"] = _INSUNITS_LABELS.get(int(insunits), f"未登记（$INSUNITS={insunits}）") if insunits is not None else None

    layers = []
    for layer in doc.layers:
        layers.append({"name": layer.dxf.name, "color": int(layer.dxf.color)})
    facts["layer_count"] = len(layers)
    facts["layers"] = layers[:_LAYER_LIMIT]

    blocks = []
    for block in doc.blocks:
        if block.name.startswith("*"):
            continue
        has_attribs = any(entity.dxftype() == "ATTDEF" for entity in block)
        blocks.append(
            {
                "name": block.name,
                "entity_count": len(block),
                "has_attributes": has_attribs,
            }
        )
    facts["block_count"] = len(blocks)
    facts["blocks"] = blocks[:_BLOCK_LIMIT]

    facts["dimension_count"] = len(modelspace.query("DIMENSION"))
    facts["texts"], facts["title_block"] = _collect_texts_with_ezdxf(modelspace)

    box = _bounding_box_with_ezdxf(modelspace)
    if box is not None:
        facts["bounding_box"] = box

    return {"facts": facts, "samples": [], "warnings": []}


def _collect_texts_with_ezdxf(modelspace: Any) -> Tuple[List[str], Dict[str, str]]:
    texts: List[str] = []
    title_block: Dict[str, str] = {}
    for entity in modelspace.query("TEXT MTEXT"):
        if entity.dxftype() == "TEXT":
            value = str(getattr(entity.dxf, "text", "") or "")
        else:
            try:
                value = str(entity.plain_text() or "")
            except Exception:
                value = str(getattr(entity, "text", "") or "")
        value = value.strip()
        if value and len(texts) < _TEXT_TYPE_LIMIT:
            texts.append(value)
    for insert in modelspace.query("INSERT"):
        for attrib in getattr(insert, "attribs", []) or []:
            tag = str(getattr(attrib.dxf, "tag", "") or "").strip()
            value = str(getattr(attrib.dxf, "text", "") or "").strip()
            if tag and value and len(title_block) < _TITLE_BLOCK_LIMIT:
                title_block[tag] = value
    return texts, title_block


def _bounding_box_with_ezdxf(modelspace: Any) -> Optional[Dict[str, Any]]:
    try:
        from ezdxf import bbox

        box = bbox.extents(modelspace)
        if not box.has_data:
            return None
        size = box.size
        return {
            "min": [round(float(value), 3) for value in box.extmin],
            "max": [round(float(value), 3) for value in box.extmax],
            "size": [round(float(value), 3) for value in size],
        }
    except Exception:
        return None


# ---------------------------------------------------------------------------
# 组码解析通道（零依赖降级）
# ---------------------------------------------------------------------------


def _parse_with_group_codes(file_path: str) -> Dict[str, Any]:
    text, encoding = _read_dxf_text(file_path)
    facts: Dict[str, Any] = {"parser": "dxf_group_codes", "encoding": encoding}

    section: Optional[str] = None
    pending_section_name = False
    saw_section = False
    current_entity: Optional[str] = None
    current_header_var: Optional[str] = None
    type_counter: Counter = Counter()
    layers: List[Dict[str, Any]] = []
    blocks: List[Dict[str, Any]] = []
    texts: List[str] = []
    title_block: Dict[str, str] = {}
    pending_attrib_tag: Optional[str] = None
    current_layer: Optional[Dict[str, Any]] = None
    current_block: Optional[Dict[str, Any]] = None

    for code, value in _iter_dxf_group_pairs(text):
        # ---- 记录结束：先处理，避免被 HEADER/BLOCKS 状态机吞掉 ----
        if code == 0 and value == "SECTION":
            pending_section_name = True
            current_entity = None
            current_block = None
            current_layer = None
            current_header_var = None
            continue
        if code == 0 and value == "ENDSEC":
            section = None
            current_entity = None
            current_block = None
            current_layer = None
            current_header_var = None
            continue

        if code == 0 and pending_section_name:
            # SECTION 后没等到 section 名又出现记录：丢弃标记，按普通记录处理
            pending_section_name = False

        if pending_section_name:
            if code == 2:
                section = value.upper()
                saw_section = True
            pending_section_name = False
            continue

        if section == "HEADER":
            if code == 9:
                current_header_var = value
            elif current_header_var and code in (1, 70):
                facts[_header_variable_key(current_header_var)] = int(value) if code == 70 else value
            continue

        if code == 0:
            pending_attrib_tag = None
            if value == "ENDBLK":
                current_block = None
                current_entity = value
                continue
            if value == "BLOCK":
                current_block = {"name": None, "entity_count": 0, "has_attributes": False}
                blocks.append(current_block)
                current_entity = value
                continue
            current_entity = value
            if section == "ENTITIES":
                type_counter[value] += 1
            elif section == "TABLES" and value == "LAYER":
                current_layer = {"name": None, "color": None}
                layers.append(current_layer)
            elif section == "BLOCKS" and current_block is not None:
                # 块定义里的图元（含 ATTDEF 属性定义）
                current_block["entity_count"] += 1
                if value == "ATTDEF":
                    current_block["has_attributes"] = True
            continue

        # ---- 表/块内的字段 ----
        if section == "TABLES" and current_entity == "LAYER" and current_layer is not None:
            if code == 2:
                current_layer["name"] = value
            elif code == 62:
                try:
                    current_layer["color"] = int(value)
                except ValueError:
                    current_layer["color"] = None
            continue
        if section == "BLOCKS" and current_entity == "BLOCK" and current_block is not None:
            if code == 2:
                current_block["name"] = value
            continue
        if section == "BLOCKS" and current_block is not None:
            # 块内图元的非 0 组码字段：不解析具体几何，保持块上下文
            continue

        # ---- 图元字段 ----
        if section != "ENTITIES":
            continue
        if current_entity == "TEXT" and code == 1:
            _append_text(texts, value)
        elif current_entity == "MTEXT" and code in (1, 3):
            _append_text(texts, value)
        elif current_entity == "ATTRIB":
            if code == 2:
                pending_attrib_tag = value
            elif code == 1 and pending_attrib_tag and len(title_block) < _TITLE_BLOCK_LIMIT:
                title_block[pending_attrib_tag] = value

    if not saw_section:
        raise ValueError("不是有效的 DXF 文本：未发现 SECTION 段")

    facts["dxf_version"] = facts.get("dxf_version") or None
    insunits = facts.pop("ins_units", None)
    if insunits is not None:
        try:
            facts["units"] = _INSUNITS_LABELS.get(int(insunits), f"未登记（$INSUNITS={insunits}）")
        except (TypeError, ValueError):
            facts["units"] = None
    filtered_layers = [item for item in layers if item.get("name")]
    facts["layers"] = filtered_layers[:_LAYER_LIMIT]
    facts["layer_count"] = len(filtered_layers)
    filtered_blocks = [item for item in blocks if item.get("name")]
    facts["blocks"] = filtered_blocks[:_BLOCK_LIMIT]
    facts["block_count"] = len(filtered_blocks)
    facts["entity_count"] = sum(type_counter.values())
    facts["type_counts"] = dict(type_counter)
    facts["dimension_count"] = type_counter.get("DIMENSION", 0)
    facts["texts"] = texts[:_TEXT_TYPE_LIMIT]
    facts["title_block"] = title_block

    warnings = ["使用内置组码解析（未安装 ezdxf）：不解析几何坐标与包围盒"]
    return {"facts": facts, "samples": [], "warnings": warnings}


def _append_text(texts: List[str], value: str) -> None:
    text = str(value or "").strip()
    if text and len(texts) < _TEXT_TYPE_LIMIT:
        texts.append(text)


def _header_variable_key(variable: str) -> str:
    """DXF 头变量统一成内部键：`$ACADVER` → `dxf_version`、`$INSUNITS` → `ins_units`。"""
    name = str(variable or "").strip().lstrip("$").upper()
    return _HEADER_VARIABLE_KEYS.get(name, name.lower())


# ---------------------------------------------------------------------------
# 公共入口
# ---------------------------------------------------------------------------


def parse_dxf(file_path: str) -> Dict[str, Any]:
    """解析 DXF 文件；优先 ezdxf，未安装时降级到内置组码解析。"""
    try:
        return _parse_with_ezdxf(file_path)
    except ImportError:
        return _parse_with_group_codes(file_path)
    except Exception as exc:
        try:
            fallback = _parse_with_group_codes(file_path)
            fallback["warnings"].append(f"ezdxf 解析失败，已降级组码解析：{exc}")
            fallback["facts"]["parser"] = "dxf_group_codes(fallback)"
            return fallback
        except Exception:
            raise exc


def dxf_parser_available() -> bool:
    try:
        import ezdxf  # noqa: F401

        return True
    except Exception:
        return False
