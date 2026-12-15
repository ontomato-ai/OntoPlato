"""CAD / BIM / 三维模型文件解析包。

对外只暴露 registry 的公共 API；调用方不需要知道背后是 ifcopenshell / ezdxf
还是内置的零依赖降级解析器。
"""

from .profiling import (
    DXF_TYPE_LABELS,
    IFC_RELATION_LABELS,
    IFC_TYPE_LABELS,
    PARSEABLE_FORMATS,
    build_model_summary,
    build_parse_result,
    business_object_label,
    format_label,
    json_safe,
)
from .ifc_parser import ifc_parser_available, parse_ifc
from .dxf_parser import dxf_parser_available, parse_dxf
from .registry import (
    MODEL_CONTENT_TYPES,
    MODEL_FILE_EXTENSIONS,
    UNSUPPORTED_FORMAT_HINTS,
    content_type_for_model,
    is_model_file,
    model_format_for_name,
    parse_model_file,
    supported_formats,
)

__all__ = [
    "DXF_TYPE_LABELS",
    "IFC_RELATION_LABELS",
    "IFC_TYPE_LABELS",
    "MODEL_CONTENT_TYPES",
    "MODEL_FILE_EXTENSIONS",
    "PARSEABLE_FORMATS",
    "UNSUPPORTED_FORMAT_HINTS",
    "build_model_summary",
    "build_parse_result",
    "business_object_label",
    "content_type_for_model",
    "dxf_parser_available",
    "format_label",
    "ifc_parser_available",
    "is_model_file",
    "json_safe",
    "model_format_for_name",
    "parse_dxf",
    "parse_ifc",
    "parse_model_file",
    "supported_formats",
]
