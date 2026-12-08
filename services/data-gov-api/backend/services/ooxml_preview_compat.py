"""把「OOXML 合法但 exceljs 读不了」的工作簿归一化成可预览形态。

背景（项目 199 实测，2026-09-18）：用户上传的 `电商售后服务系统数据.xlsx` 在通用预览里报
``Cannot read properties of undefined (reading 'sheets')``，而同一批上传的另一个 xlsx 正常。
根因不在我们的数据，而在写入器写法 + 预览器的解析假设：

1. 该工作簿把所有元素名写成带命名空间前缀的形式（``<x:workbook>`` / ``<x:sheet>`` /
   ``<x:sheetData>``），关系 Target 写成包绝对路径（``/xl/tables/table1.xml``）；
2. 两种写法都符合 OOXML/OPC 规范（Excel、WPS、openpyxl 都能正常打开）；
3. 但前端预览用的 ``@vue-office/excel``（exceljs + x-data-spreadsheet）按**字面元素名**匹配
   （``case 'table':``）、把 Target 当**相对路径**拼接，于是 workbook 解析返回 undefined，
   最终抛上面那句 TypeError。

本模块只在**预览**路径使用：下载必须还给用户原始字节。识别不到问题（或归一化失败）时返回
``None``，调用方回退原始字节，行为不会比现在更差。
"""

from __future__ import annotations

import io
import logging
import posixpath
import re
import zipfile
from typing import Optional

logger = logging.getLogger(__name__)

# 单个文件的归一化上限：超过就放弃（预览本来也不该塞超大工作簿给浏览器解析）
MAX_PREVIEW_NORMALIZE_BYTES = 64 * 1024 * 1024

# exceljs **按字面元素名**匹配的部件：只有这些部件里的前缀元素名会让它解析失败。
# 刻意不含 docProps/* 与 xl/theme/*——openpyxl 正常产出的工作簿就带 <cp:coreProperties>、
# <a:theme> 前缀，exceljs 不解析它们，改了只会平白改写正常文件。
_ELEMENT_SENSITIVE_PARTS = re.compile(
    r"^xl/(?:workbook\.xml|sharedStrings\.xml|styles\.xml"
    r"|worksheets/[^/]+\.xml|tables/[^/]+\.xml"
    r"|comments\d*\.xml|drawings/[^/]+\.xml)$"
)
# exceljs 按**相对路径**拼接关系 Target 的部件：工作簿级关系它自己能容错，工作表/绘图级不行。
_TARGET_SENSITIVE_RELS = re.compile(r"^xl/(?:worksheets|drawings)/_rels/[^/]+\.rels$")

# 只有绑定到 OOXML 主命名空间的前缀才需要处理。标准 Excel/WPS 文件里也常见 mc:/x14:/xcalcf:/
# xr9:/xdr: 这类**扩展与兼容**前缀（openpyxl 也会写 <a:theme>/<cp:coreProperties>），
# 它们不绑主命名空间，exceljs 也不解析这些元素——绝不能顺手改写，否则每个正常文件都会被重打包。
_MAIN_NAMESPACE = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_XMLNS_DECL_RE = re.compile(r'xmlns:([A-Za-z_][\w.-]*)\s*=\s*"([^"]*)"')
_RELATIONSHIP_RE = re.compile(r"<Relationship\b[^>]*?/?>")
_TARGET_RE = re.compile(r'(Target=")(/[^"]*)(")')
_ZIP_MAGIC = b"PK\x03\x04"


def _base_dir(part_name: str) -> str:
    """关系部件所属的基目录：``xl/worksheets/_rels/sheet1.xml.rels`` → ``xl/worksheets``。"""
    head = posixpath.dirname(part_name)
    return posixpath.dirname(head) if posixpath.basename(head) == "_rels" else head


def _deprefix_elements(text: str) -> str:
    """去掉绑定到 OOXML 主命名空间的前缀的元素名（属性名与其它前缀保持不动）。"""
    prefixes = sorted({
        prefix for prefix, uri in _XMLNS_DECL_RE.findall(text) if uri == _MAIN_NAMESPACE
    })
    if not prefixes:
        return text
    pattern = re.compile(
        r"<(/?)(" + "|".join(re.escape(prefix) for prefix in prefixes) + r"):([A-Za-z_][\w.-]*)"
    )
    return pattern.sub(lambda match: f"<{match.group(1)}{match.group(3)}", text)


def _relativize_targets(text: str, *, base_dir: str) -> str:
    def fix_relationship(match: re.Match[str]) -> str:
        element = match.group(0)
        # 外部关系（TargetMode="External"）的 Target 是 URL，不能动
        if 'TargetMode="External"' in element:
            return element
        return _TARGET_RE.sub(
            lambda target: (
                f"{target.group(1)}"
                f"{posixpath.relpath(target.group(2).lstrip('/'), base_dir or '.')}"
                f"{target.group(3)}"
            ),
            element,
        )

    return _RELATIONSHIP_RE.sub(fix_relationship, text)


def _normalize_part(part_name: str, raw: bytes) -> Optional[bytes]:
    """归一化单个 XML/RELS 部件；无需改动时返回 None。"""
    wants_deprefix = bool(_ELEMENT_SENSITIVE_PARTS.match(part_name))
    wants_target_fix = bool(_TARGET_SENSITIVE_RELS.match(part_name))
    if not wants_deprefix and not wants_target_fix:
        return None
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None
    normalized = _deprefix_elements(text) if wants_deprefix else text
    if wants_target_fix:
        normalized = _relativize_targets(normalized, base_dir=_base_dir(part_name))
    if normalized == text:
        return None
    return normalized.encode("utf-8")


def normalize_ooxml_for_preview(data: Optional[bytes], filename: str = "") -> Optional[bytes]:
    """按需返回预览用的工作簿字节；不需要或无法处理时返回 None。

    只在同时满足「是 zip 容器 + 含 xl/workbook.xml + 确实存在前缀元素名或绝对关系 Target」
    时重打包，避免对正常文件做无谓改写。
    """
    if not data or len(data) > MAX_PREVIEW_NORMALIZE_BYTES:
        return None
    if not data.startswith(_ZIP_MAGIC):
        return None
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as source:
            items = source.infolist()
            if "xl/workbook.xml" not in {item.filename for item in items}:
                return None
            normalized_parts: dict[str, bytes] = {}
            changed = False
            for item in items:
                raw = source.read(item.filename)
                replacement = (
                    _normalize_part(item.filename, raw)
                    if item.filename.endswith((".xml", ".rels"))
                    else None
                )
                if replacement is not None:
                    changed = True
                    normalized_parts[item.filename] = replacement
                else:
                    normalized_parts[item.filename] = raw
            if not changed:
                return None
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as target:
            for name, payload in normalized_parts.items():
                target.writestr(name, payload)
        return buffer.getvalue()
    except Exception:  # pragma: no cover - 任何异常都退回原始字节
        logger.warning("OOXML 预览归一化失败，回退原始字节：%s", filename or "<unknown>", exc_info=True)
        return None


__all__ = ["MAX_PREVIEW_NORMALIZE_BYTES", "normalize_ooxml_for_preview"]
