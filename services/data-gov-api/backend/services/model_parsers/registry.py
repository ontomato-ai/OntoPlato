"""CAD / BIM / 三维模型文件解析的统一入口。

定位（见 docs/ai-harness-redesign 与本次 PoC 结论）：
- **解析是确定性代码**，不交给大模型；大模型只在「解析结果的语义归纳」环节参与；
- 常见格式（IFC / DXF）走内置解析器，解析结果统一成「模型结构画像」；
- 暂不支持的格式（DWG / RVT / 网格模型等）**明确回退**并给出可执行建议，
  绝不假装解析成功，也不让上传流程直接报错。

与文档解析结果保持同形（`kind`/`text`/`summary`/`chunks`/`sections`），
调用方（`services.ai_runtime.attachment_tools.inspect_uploaded_file`）无需第二套分支。
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any, Dict, Optional

from .dxf_parser import dxf_parser_available, parse_dxf
from .ifc_parser import ifc_parser_available, parse_ifc
from .profiling import (
    PARSEABLE_FORMATS,
    build_parse_result,
    format_label,
    is_parseable_format,
)

#: 模型文件扩展名 → 格式键。只做识别，不代表一定可解析。
MODEL_FILE_EXTENSIONS: Dict[str, str] = {
    ".ifc": "ifc",
    ".ifczip": "ifc",
    ".dxf": "dxf",
    ".dwg": "dwg",
    ".rvt": "rvt",
    ".rfa": "rvt",
    ".gltf": "gltf",
    ".glb": "gltf",
    ".obj": "obj",
    ".stl": "stl",
    ".fbx": "fbx",
    ".step": "step",
    ".stp": "step",
    ".3dm": "3dm",
    ".skp": "skp",
    ".nwd": "nwd",
    ".nwc": "nwc",
}

#: 模型文件 MIME（用于附件/文件记录；未知时给 application/octet-stream）
MODEL_CONTENT_TYPES: Dict[str, str] = {
    ".ifc": "application/x-step",
    ".ifczip": "application/zip",
    ".dxf": "image/vnd.dxf",
    ".dwg": "image/vnd.dwg",
    ".rvt": "application/octet-stream",
    ".rfa": "application/octet-stream",
    ".gltf": "model/gltf+json",
    ".glb": "model/gltf-binary",
    ".obj": "model/obj",
    ".stl": "model/stl",
    ".fbx": "application/octet-stream",
    ".step": "application/step",
    ".stp": "application/step",
    ".3dm": "model/vnd.3dm",
    ".skp": "application/octet-stream",
    ".nwd": "application/octet-stream",
    ".nwc": "application/octet-stream",
}

#: 不支持解析时的回退建议（按格式给出可执行动作，避免一句「不支持」）
UNSUPPORTED_FORMAT_HINTS: Dict[str, str] = {
    "dwg": "请从 CAD 软件另存为 DXF，或导出 PDF 图纸；DWG 原生解析需要商业 SDK，暂不内置。",
    "rvt": "请在 Revit 中导出 IFC（推荐 IFC4）后上传；RVT 原生解析需要 Revit 环境。",
    "gltf": "当前只做格式识别；如需业务语义，请补充构件清单（Excel/CSV）或模型导出明细。",
    "obj": "当前只做格式识别；如需业务语义，请补充构件清单（Excel/CSV）或模型导出明细。",
    "stl": "当前只做格式识别；STL 无构件语义，如需业务语义请补充构件清单。",
    "fbx": "当前只做格式识别；如需业务语义，请补充构件清单（Excel/CSV）。",
    "step": "当前只做格式识别；STEP 装配体解析需按行业适配，可先提供 BOM/构件清单。",
    "3dm": "当前只做格式识别；请导出 IFC/STEP，或提供构件清单。",
    "skp": "当前只做格式识别；请导出 IFC/DAE，或提供构件清单。",
    "nwd": "当前只做格式识别；请导出 IFC，或提供构件清单。",
    "nwc": "当前只做格式识别；请导出 IFC，或提供构件清单。",
}


def model_format_for_name(file_name: str) -> Optional[str]:
    """按文件名后缀识别模型格式；非模型文件返回 None。"""
    suffix = Path(str(file_name or "").replace("\\", "/")).suffix.lower()
    return MODEL_FILE_EXTENSIONS.get(suffix)


def is_model_file(file_name: str) -> bool:
    return model_format_for_name(file_name) is not None


def content_type_for_model(file_name: str) -> str:
    suffix = Path(str(file_name or "").replace("\\", "/")).suffix.lower()
    return MODEL_CONTENT_TYPES.get(suffix, "application/octet-stream")


def supported_formats() -> Dict[str, Any]:
    """解析能力声明：给前端/接口展示「现在能解析什么」，避免把识别当解析。"""
    return {
        "format_labels": {key: format_label(key) for key in MODEL_FILE_EXTENSIONS.values()},
        "parseable_formats": list(PARSEABLE_FORMATS),
        "recognized_only_formats": sorted(
            {key for key in MODEL_FILE_EXTENSIONS.values() if not is_parseable_format(key)}
        ),
        "parsers": {
            "ifc": {"available": ifc_parser_available(), "preferred": "ifcopenshell", "fallback": "step_text"},
            "dxf": {"available": dxf_parser_available(), "preferred": "ezdxf", "fallback": "dxf_group_codes"},
        },
    }


def _parse_sync(format_key: str, file_path: str) -> Dict[str, Any]:
    if format_key == "ifc":
        return parse_ifc(file_path)
    if format_key == "dxf":
        return parse_dxf(file_path)
    raise ValueError(f"没有可用的解析器：{format_key}")


def _file_size(file_path: str) -> Optional[int]:
    try:
        return os.path.getsize(file_path)
    except OSError:
        return None


async def parse_model_file(file_path: str, file_name: Optional[str] = None) -> Dict[str, Any]:
    """解析模型文件并返回统一结果（异步：解析在线程池跑，不阻塞事件循环）。

    约定：**任何情况下都不向上抛异常**，失败信息写进 `warnings` 与 `facts.parse_error`，
    让上传/对话链路可以继续（用户可以重新导出文件，而不是看到 500）。
    """
    name = file_name or Path(file_path).name
    format_key = model_format_for_name(name)
    if not format_key:
        raise ValueError(f"不是模型文件：{name}")

    size = _file_size(file_path)
    content_type = content_type_for_model(name)

    if not is_parseable_format(format_key):
        hint = UNSUPPORTED_FORMAT_HINTS.get(format_key, "请导出为 IFC / DXF / PDF 后重试。")
        return build_parse_result(
            format_key=format_key,
            file_name=name,
            file_size=size,
            facts={"identified_only": True, "fallback_hint": hint},
            parser="none",
            parser_available=False,
            warnings=[f"{format_label(format_key)} 目前已识别但暂不支持直接解析：{hint}"],
            content_type=content_type,
        )

    try:
        payload = await asyncio.to_thread(_parse_sync, format_key, file_path)
    except Exception as exc:  # 解析失败不抛：降低上传失败率，错误进画像
        return build_parse_result(
            format_key=format_key,
            file_name=name,
            file_size=size,
            facts={"parse_error": str(exc)},
            parser="none",
            parser_available=True,
            warnings=[f"文件识别为 {format_label(format_key)}，但解析失败：{exc}"],
            content_type=content_type,
        )

    facts = dict(payload.get("facts") or {})
    parser_name = str(facts.get("parser") or "unknown")
    warnings = list(payload.get("warnings") or [])
    return build_parse_result(
        format_key=format_key,
        file_name=name,
        file_size=size,
        facts=facts,
        parser=parser_name,
        parser_available=True,
        warnings=warnings,
        samples=payload.get("samples") or [],
        content_type=content_type,
    )
