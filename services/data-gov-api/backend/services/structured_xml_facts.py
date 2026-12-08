"""机器结构化 XML（SLCL 物理模型）的确定性解析。

目标不是“把 XML 切成文本块再 embedding”，而是直接还原设备层级与端子连接：

    Substation
      Region
        Cubicle
          Unit
            Board
              Terminal
          TerminalBlock
            CTerminal

输出扁平的 facts/relations，查询可直接按名称/上级定位；不调用 LLM、不做语义猜测。
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
from typing import Any, Iterable, Iterator
import xml.etree.ElementTree as ET


@dataclass
class StructuredXmlFacts:
    root_tag: str = ""
    counts: dict[str, int] = field(default_factory=dict)
    regions: list[dict[str, Any]] = field(default_factory=list)
    cubicles: list[dict[str, Any]] = field(default_factory=list)
    units: list[dict[str, Any]] = field(default_factory=list)
    boards: list[dict[str, Any]] = field(default_factory=list)
    terminals: list[dict[str, Any]] = field(default_factory=list)
    terminal_blocks: list[dict[str, Any]] = field(default_factory=list)
    cterminals: list[dict[str, Any]] = field(default_factory=list)
    connections: list[dict[str, str]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "root_tag": self.root_tag,
            "counts": dict(self.counts),
            "regions": self.regions,
            "cubicles": self.cubicles,
            "units": self.units,
            "boards": self.boards,
            "terminals": self.terminals,
            "terminal_blocks": self.terminal_blocks,
            "cterminals": self.cterminals,
            "connections": self.connections,
        }

    def summary(self) -> dict[str, Any]:
        return {
            "root_tag": self.root_tag,
            "counts": dict(self.counts),
            "connection_total": len(self.connections),
            "region_total": len(self.regions),
            "cubicle_total": len(self.cubicles),
            "unit_total": len(self.units),
            "terminal_total": len(self.terminals),
            "cterminal_total": len(self.cterminals),
        }


WANTED_TAGS = {
    "Substation", "Region", "Cubicle", "Unit", "Board",
    "Terminal", "TerminalBlock", "CTerminal",
}


def _attr(element: ET.Element, name: str) -> str:
    return str(element.attrib.get(name) or "").strip()


def _context(stack: list[ET.Element]) -> dict[str, str]:
    """从祖先栈取 region/cubicle/unit/board 的 name/desc，供子级引用。"""
    context: dict[str, str] = {}
    for element in stack:
        tag = str(element.tag)
        if tag in {"Substation", "Region", "Cubicle", "Unit", "Board", "TerminalBlock"}:
            context[f"{tag.lower()}_name"] = _attr(element, "name")
            context[f"{tag.lower()}_desc"] = _attr(element, "desc")
    return context


def _connection(fact: dict[str, Any], opposite_fields: Iterable[str]) -> Iterator[dict[str, str]]:
    for field_name in opposite_fields:
        target = str(fact.get(field_name) or "").strip()
        if not target:
            continue
        own = fact.get("path") or fact.get("name")
        if own:
            yield {
                "source": str(own),
                "source_type": str(fact.get("type") or fact.get("tag") or ""),
                "target": target,
                "field": field_name,
            }


def _consume_end(
    element: ET.Element,
    *,
    context: dict[str, str],
    facts: StructuredXmlFacts,
) -> None:
    """处理一个元素；context 由调用方按缩进还原（SLCL 的父子关系靠缩进，不靠 XML 嵌套）。"""
    tag = str(element.tag)
    base = {
        "tag": tag,
        "name": _attr(element, "name"),
        "desc": _attr(element, "desc"),
        "path": ".".join([
            part for part in [
                context.get("region_name"),
                context.get("cubicle_name"),
                context.get("unit_name"),
                context.get("board_name"),
                _attr(element, "name"),
            ] if part
        ]),
        **context,
    }
    if tag == "Substation":
        facts.regions.append({
            **base,
            "grid_name": _attr(element, "gridName"),
            "area_name": _attr(element, "areaName"),
            "voltage": _attr(element, "voltage"),
        })
    elif tag == "Region":
        facts.regions.append({
            **base,
            "substation_name": context.get("substation_name", ""),
            "area": _attr(element, "area"),
            "voltage": _attr(element, "voltage"),
        })
    elif tag == "Cubicle":
        facts.cubicles.append({
            **base,
            "type": _attr(element, "type"),
            "class": _attr(element, "class"),
            "manufacturer": _attr(element, "manufacturer"),
        })
    elif tag == "Unit":
        facts.units.append({
            **base,
            "type": _attr(element, "type"),
            "class": _attr(element, "class"),
            "manufacturer": _attr(element, "manufacturer"),
            "ied_name": _attr(element, "iedName"),
        })
    elif tag == "Board":
        facts.boards.append({**base, "type": _attr(element, "type"), "slot": _attr(element, "slot")})
    elif tag == "Terminal":
        fact = {
            **base,
            "opposite": _attr(element, "opposite"),
            "match_ter": _attr(element, "matchTer"),
            "class": _attr(element, "class"),
        }
        facts.terminals.append(fact)
        facts.connections.extend(_connection(fact, ["opposite"]))
    elif tag == "TerminalBlock":
        facts.terminal_blocks.append({**base, "type": _attr(element, "type"), "pos": _attr(element, "pos")})
    elif tag == "CTerminal":
        fact = {
            **base,
            "dj_ter": _attr(element, "djTer"),
            "opposite_in1": _attr(element, "oppositeIn1"),
            "opposite_in2": _attr(element, "oppositeIn2"),
            "opposite_out1": _attr(element, "oppositeOut1"),
            "opposite_out2": _attr(element, "oppositeOut2"),
            "cable_name": _attr(element, "cableName"),
            "cable_type": _attr(element, "cableType"),
            "wire_no": _attr(element, "wireNo"),
            "loop_num": _attr(element, "loopNum"),
            "end_cubicle_name": _attr(element, "endCubicleName"),
        }
        facts.cterminals.append(fact)
        facts.connections.extend(_connection(
            fact,
            ["dj_ter", "opposite_in1", "opposite_in2", "opposite_out1", "opposite_out2"],
        ))


def parse_slcl(path: str | Path) -> StructuredXmlFacts:
    """按行 + 缩进解析 SLCL。

    这份文件是“多顶层、自闭合元素”的片段：Substation/Region/Cubicle/Unit 等
    多数是 `<X ... />` 兄弟节点，真实父子关系靠缩进表达，而不是 XML 嵌套。
    因此不能直接 iterparse；按缩进维护祖先栈，元素本身仍用 ElementTree 解析属性。
    """
    facts = StructuredXmlFacts()
    indent_stack: list[tuple[int, ET.Element]] = []
    tag_pattern = __import__("re").compile(r"^<\s*([A-Za-z_][\w.-]*)")
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        for raw_line in handle:
            line = raw_line.rstrip("\r\n")
            stripped = line.lstrip(" \t")
            if not stripped.startswith("<") or stripped.startswith(("</", "<?", "<!")):
                continue
            match = tag_pattern.match(stripped)
            if not match:
                continue
            tag = match.group(1)
            body = stripped
            if body.endswith("/>"):
                xml_text = body
            else:
                # 开标签单独一行（Board 等有子节点）：补结束标签才能解析属性。
                xml_text = f"{body}</{tag}>"
            try:
                element = ET.fromstring(xml_text)
            except ET.ParseError:
                continue
            facts.counts[tag] = facts.counts.get(tag, 0) + 1
            if tag == "Substation" and not facts.root_tag:
                facts.root_tag = tag
            column = len(line) - len(stripped)
            while indent_stack and column <= indent_stack[-1][0]:
                indent_stack.pop()
            context: dict[str, str] = {}
            for _col, ancestor in indent_stack:
                ancestor_tag = str(ancestor.tag)
                if ancestor_tag in {"Substation", "Region", "Cubicle", "Unit", "Board", "TerminalBlock"}:
                    context[f"{ancestor_tag.lower()}_name"] = _attr(ancestor, "name")
                    context[f"{ancestor_tag.lower()}_desc"] = _attr(ancestor, "desc")
            if tag in WANTED_TAGS:
                _consume_end(element, context=context, facts=facts)
            # 自闭合元素也要入栈：Region 常是 `<Region ... />`，但后续 Cubicle
            # 在更深缩进上，需要它作为父级；下一个同级/更浅元素会把它弹掉。
            indent_stack.append((column, element))
    return facts


def write_facts_jsonl(facts: StructuredXmlFacts, path: str | Path) -> int:
    """把事实写 JSONL（首行 summary，其余每行一个 fact），便于检查/复用。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with target.open("w", encoding="utf-8") as handle:
        handle.write(json.dumps({"kind": "summary", **facts.summary()}, ensure_ascii=False) + "\n")
        for kind in ("regions", "cubicles", "units", "boards", "terminals", "terminal_blocks", "cterminals", "connections"):
            for item in getattr(facts, kind):
                handle.write(json.dumps({"kind": kind, **item}, ensure_ascii=False) + "\n")
                count += 1
    return count
