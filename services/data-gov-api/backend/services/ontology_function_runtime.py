"""Contracts for governed Python-backed ontology Functions.

This module deliberately keeps a Function's executable surface small.  Code
receives typed ``inputs`` plus a policy-filtered, read-only context; it does
not receive a database session, credentials, filesystem paths, network access,
or arbitrary ToolGateway handles.
"""

from __future__ import annotations

import ast
import asyncio
import hashlib
import importlib.metadata
import json
import os
import re
import sys
import tempfile
import time
from collections.abc import Mapping, Sequence
from typing import Any

from app.config import settings
from jsonschema import Draft202012Validator


class FunctionRuntimePolicyError(ValueError):
    """A Function version violates the managed runtime contract."""


_STANDARD_IMPORTS = frozenset(
    {
        "base64",
        "collections",
        "copy",
        "datetime",
        "decimal",
        "enum",
        "fractions",
        "functools",
        "itertools",
        "json",
        "math",
        "operator",
        "random",
        "re",
        "statistics",
        "string",
        "textwrap",
        "typing",
        "unicodedata",
        "uuid",
        # 用户 2026-10-19（项目 542 真机）：AI 写的本体函数常用
        # `warnings.filterwarnings("ignore")` / `warnings.warn(...)`，标准库白名单漏了 warnings
        # ⇒ 带 import 被拦、不带 import 运行期 NameError「name 'warnings' is not defined」。纯标准库、无 I/O，放行安全。
        "warnings",
    }
)
_RUNTIME_PACKAGE_IMPORTS = {
    "pandas": ("pandas",),
    "numpy": ("numpy",),
    "pyarrow": ("pyarrow",),
    "scipy": ("scipy",),
    "openpyxl": ("openpyxl",),
    "xlsxwriter": ("xlsxwriter",),
    "xlrd": ("xlrd",),
    "jsonschema": ("jsonschema",),
    "python-dateutil": ("dateutil",),
    "pypdf": ("pypdf",),
    "pypdf2": ("PyPDF2",),
    "pdfplumber": ("pdfplumber",),
    "python-docx": ("docx",),
    "pillow": ("PIL",),
    "jieba": ("jieba",),
}
_ALLOWED_ONTOLOGY_CONTEXT = frozenset(
    {
        "semantic_revision",
        "entity_schema",
        "related_entity_schemas",
        "relationship_schema",
        "function_contracts",
    }
)
_ALLOWED_PLATFORM_CONTEXT = frozenset(
    {
        "execution_metadata",
        "locale_time",
        "runtime_profile",
    }
)
_ALLOWED_CAPABILITY_POLICY_KEYS = frozenset(
    {
        "ontology_context",
        "platform_context",
        "tool_calls",
        "data_access",
        "network_access",
        "filesystem_access",
        "secrets_access",
    }
)
_PACKAGE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
_EXACT_VERSION = re.compile(r"^==([A-Za-z0-9][A-Za-z0-9._+!~-]{0,99})$")
_FORBIDDEN_NAMES = frozenset(
    {
        "__builtins__",
        "__import__",
        "breakpoint",
        "compile",
        "delattr",
        "eval",
        "exec",
        "getattr",
        "globals",
        "input",
        "locals",
        "memoryview",
        "open",
        "setattr",
        "vars",
    }
)
_FORBIDDEN_IMPORTS = frozenset(
    {
        "builtins",
        "ctypes",
        "importlib",
        "inspect",
        "marshal",
        "multiprocessing",
        "os",
        "pathlib",
        "pickle",
        "platform",
        "socket",
        "subprocess",
        "sys",
        "threading",
        "urllib",
    }
)
_FORBIDDEN_ATTRIBUTE_ROOTS = _FORBIDDEN_IMPORTS | frozenset(
    {"requests", "httpx", "aiohttp", "shutil"}
)
_FORBIDDEN_REFLECTION_ATTRIBUTES = frozenset(
    {
        "ag_frame",
        "attrgetter",
        "cr_frame",
        "f_back",
        "f_builtins",
        "f_code",
        "f_globals",
        "f_locals",
        "gi_frame",
        "methodcaller",
        "modules",
        "os",
        "pathlib",
        "subprocess",
        "sys",
        "tb_frame",
        "tb_next",
    }
)
_FORBIDDEN_REFLECTION_FORMAT_TOKENS = _FORBIDDEN_REFLECTION_ATTRIBUTES | frozenset(
    {
        "__builtins__",
        "__class__",
        "__closure__",
        "__code__",
        "__defaults__",
        "__dict__",
        "__func__",
        "__getattribute__",
        "__globals__",
        "__mro__",
        "__self__",
        "__subclasses__",
        "__traceback__",
        "_real_import",
    }
)


def _canonical_package_name(value: Any) -> str:
    return re.sub(r"[-_.]+", "-", str(value or "").strip().lower())


def _safe_list(value: Any, *, label: str) -> list[str]:
    if value in (None, ""):
        return []
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        raise FunctionRuntimePolicyError(f"{label} 必须是数组")
    result = []
    for item in value:
        text = str(item or "").strip()
        if not text:
            continue
        result.append(text)
    return list(dict.fromkeys(result))


def _installed_package_catalog() -> dict[str, dict[str, Any]]:
    catalog: dict[str, dict[str, Any]] = {}
    configured = _safe_list(
        str(getattr(settings, "FUNCTION_CODE_PREINSTALLED_PACKAGES", "") or "").split(","),
        label="FUNCTION_CODE_PREINSTALLED_PACKAGES",
    )
    package_names = configured or list(_RUNTIME_PACKAGE_IMPORTS)
    for package_name in package_names:
        normalized = _canonical_package_name(package_name)
        if not normalized:
            continue
        try:
            version = importlib.metadata.version(package_name)
        except importlib.metadata.PackageNotFoundError:
            continue
        catalog[normalized] = {
            "version": str(version),
            "import_names": list(
                _RUNTIME_PACKAGE_IMPORTS.get(normalized, (package_name.replace("-", "_"),))
            ),
        }
    return catalog


def get_function_runtime_profile() -> dict[str, Any]:
    """Return the actual managed execution profile exposed to the model.

    The profile is snapshotted on every code version.  It is intentionally
    factual: a package that is not installed in an offline deployment is not
    advertised as available.
    """

    dependency_mode = str(
        getattr(settings, "FUNCTION_CODE_DEPENDENCY_MODE", "preinstalled") or "preinstalled"
    ).strip().lower()
    network_policy = str(
        getattr(settings, "FUNCTION_CODE_NETWORK_POLICY", "offline") or "offline"
    ).strip().lower()
    if dependency_mode not in {"preinstalled", "isolated_install"}:
        dependency_mode = "preinstalled"
    if network_policy not in {"offline", "public"}:
        network_policy = "offline"
    if network_policy != "public":
        dependency_mode = "preinstalled"
    dynamic_allowlist = _safe_list(
        str(getattr(settings, "FUNCTION_CODE_DYNAMIC_PACKAGE_ALLOWLIST", "") or "").split(","),
        label="FUNCTION_CODE_DYNAMIC_PACKAGE_ALLOWLIST",
    )
    dynamic_allowed = bool(
        dependency_mode == "isolated_install"
        and getattr(settings, "FUNCTION_CODE_ALLOW_DYNAMIC_DEPENDENCIES", False)
    )
    return {
        "runtime_key": str(
            getattr(settings, "FUNCTION_CODE_RUNTIME_KEY", "python3.11-managed")
            or "python3.11-managed"
        ),
        "python_version": ".".join(str(part) for part in sys.version_info[:3]),
        "network_policy": network_policy,
        "isolation_mode": "child_process_ast_audit",
        "os_sandbox_provisioned": False,
        "dependency_mode": dependency_mode,
        "dynamic_install_allowed": dynamic_allowed,
        "dynamic_package_allowlist": [_canonical_package_name(item) for item in dynamic_allowlist],
        "allow_unrestricted_dynamic_dependencies": bool(
            getattr(settings, "FUNCTION_CODE_ALLOW_UNRESTRICTED_DYNAMIC_DEPENDENCIES", False)
        ),
        "standard_library_imports": sorted(_STANDARD_IMPORTS),
        "packages": _installed_package_catalog(),
        "execution_timeout_seconds": int(
            getattr(settings, "FUNCTION_CODE_EXECUTION_TIMEOUT_SECONDS", 15) or 15
        ),
        "max_output_bytes": int(
            getattr(settings, "FUNCTION_CODE_MAX_OUTPUT_BYTES", 262144) or 262144
        ),
    }


def get_function_capability_contract() -> dict[str, Any]:
    """Describe the complete, stable Function runtime surface for UI and AI.

    This is a declaration of the runtime boundary, not a grant by itself. A
    specific immutable Function version still chooses a subset through its
    ``capability_policy``.
    """

    return {
        "entrypoint": "main(inputs, context)",
        "execution_mode": "sandbox_code",
        "ontology_context": [
            {
                "key": "semantic_revision",
                "label": "绑定语义修订",
                "description": "修订编号与内容哈希，不包含完整本体快照。",
            },
            {
                "key": "entity_schema",
                "label": "当前对象语义",
                "description": "当前对象及其属性、身份和语义约束。",
            },
            {
                "key": "related_entity_schemas",
                "label": "直接关联对象语义",
                "description": "仅当前对象一跳关系可达的对象及属性。",
            },
            {
                "key": "relationship_schema",
                "label": "直接关系语义",
                "description": "仅当前对象参与的关系定义与约束。",
            },
            {
                "key": "function_contracts",
                "label": "相邻 Function 契约",
                "description": "当前或直接关联对象的输入输出声明，不提供调用句柄。",
            },
        ],
        "platform_context": [
            {
                "key": "execution_metadata",
                "label": "执行元数据",
                "description": "执行、Function 和版本标识，不包含用户或会话内容。",
            },
            {
                "key": "locale_time",
                "label": "平台时间",
                "description": "受控 UTC 时间与时区信息。",
            },
            {
                "key": "runtime_profile",
                "label": "运行环境",
                "description": "版本锁定的 Python、依赖、超时与输出上限。",
            },
        ],
        "fixed_denials": [
            "ToolGateway、其他 Function 或 Action 的直接调用",
            "数据库、数据源、字段映射、原始业务数据与文件",
            "网络、文件系统、进程、凭据和密钥",
        ],
        "output_contract": {
            "json_serializable": True,
            "validated_by": "output_schema",
            "bounded_by": "runtime_profile.max_output_bytes",
            "returned_as": "ToolResultV2.data.response",
        },
    }


def normalize_runtime_profile(profile: Mapping[str, Any] | None) -> dict[str, Any]:
    source = dict(profile or get_function_runtime_profile())
    dependency_mode = str(source.get("dependency_mode") or "preinstalled").strip().lower()
    network_policy = str(source.get("network_policy") or "offline").strip().lower()
    if dependency_mode not in {"preinstalled", "isolated_install"}:
        raise FunctionRuntimePolicyError("运行时 dependency_mode 仅支持 preinstalled 或 isolated_install")
    if network_policy not in {"offline", "public"}:
        raise FunctionRuntimePolicyError("运行时 network_policy 仅支持 offline 或 public")
    if network_policy != "public" and dependency_mode != "preinstalled":
        raise FunctionRuntimePolicyError("离线运行时不能安装动态依赖")
    raw_packages = source.get("packages")
    if not isinstance(raw_packages, Mapping):
        raw_packages = {}
    packages: dict[str, dict[str, Any]] = {}
    for raw_name, raw_entry in raw_packages.items():
        name = _canonical_package_name(raw_name)
        entry = dict(raw_entry or {}) if isinstance(raw_entry, Mapping) else {}
        version = str(entry.get("version") or "").strip()
        if not name or not version:
            continue
        import_names = _safe_list(entry.get("import_names"), label=f"运行时库 {name}.import_names")
        packages[name] = {
            "version": version,
            "import_names": import_names or [name.replace("-", "_")],
        }
    return {
        "runtime_key": str(source.get("runtime_key") or "python3.11-managed").strip(),
        "python_version": str(source.get("python_version") or "").strip(),
        "network_policy": network_policy,
        "isolation_mode": str(
            source.get("isolation_mode") or "child_process_ast_audit"
        ).strip(),
        "os_sandbox_provisioned": bool(source.get("os_sandbox_provisioned", False)),
        "dependency_mode": dependency_mode,
        "dynamic_install_allowed": bool(source.get("dynamic_install_allowed", False)),
        "dynamic_package_allowlist": [
            _canonical_package_name(item)
            for item in _safe_list(source.get("dynamic_package_allowlist"), label="dynamic_package_allowlist")
            if _canonical_package_name(item)
        ],
        "allow_unrestricted_dynamic_dependencies": bool(
            source.get("allow_unrestricted_dynamic_dependencies", False)
        ),
        "standard_library_imports": sorted(
            set(_safe_list(source.get("standard_library_imports"), label="standard_library_imports"))
            or _STANDARD_IMPORTS
        ),
        "packages": packages,
        "execution_timeout_seconds": max(int(source.get("execution_timeout_seconds") or 15), 1),
        # Keep a lower floor only large enough to return the structured error;
        # tests and constrained deployments may intentionally use a much
        # smaller result budget than the default 256 KiB.
        "max_output_bytes": max(int(source.get("max_output_bytes") or 262144), 64),
    }


def resolve_server_runtime_profile(
    *,
    requested_runtime_key: Any = None,
    requested_runtime_profile: Mapping[str, Any] | None = None,
    server_profile: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Snapshot the real server runtime without accepting client authority.

    ``runtime_profile`` contains deployment facts such as installed package
    versions and resource limits. Accepting it from a browser would let a
    Function version claim an environment that never existed, so callers may
    at most select the currently exposed runtime key.
    """

    if requested_runtime_profile is not None:
        raise FunctionRuntimePolicyError("Function 运行时 Profile 由服务端决定，客户端不能提交 runtime_profile")
    actual = normalize_runtime_profile(server_profile or get_function_runtime_profile())
    requested_key = str(requested_runtime_key or "").strip()
    if requested_key and requested_key != str(actual["runtime_key"]):
        raise FunctionRuntimePolicyError("请求的 runtime_key 与当前服务端运行时不匹配")
    return actual


def normalize_dependency_spec(
    value: Any,
    *,
    runtime_profile: Mapping[str, Any] | None,
) -> list[dict[str, str]]:
    """Normalize reproducible third-party dependencies for one code version."""

    profile = normalize_runtime_profile(runtime_profile)
    if value in (None, ""):
        return []
    if not isinstance(value, list):
        raise FunctionRuntimePolicyError("dependency_spec 必须是数组")
    if len(value) > 12:
        raise FunctionRuntimePolicyError("dependency_spec 最多允许 12 个依赖")
    normalized: list[dict[str, str]] = []
    seen: set[str] = set()
    packages = profile["packages"]
    for item in value:
        if not isinstance(item, Mapping):
            raise FunctionRuntimePolicyError("dependency_spec 每一项必须是对象")
        name = _canonical_package_name(item.get("name"))
        if not _PACKAGE_NAME.fullmatch(str(item.get("name") or "").strip()):
            raise FunctionRuntimePolicyError("依赖名称不合法")
        if name in seen:
            continue
        seen.add(name)
        raw_specifier = str(item.get("specifier") or "").strip()
        installed = packages.get(name)
        if profile["dependency_mode"] == "preinstalled":
            if installed is None:
                raise FunctionRuntimePolicyError(f"离线运行时未预集成依赖: {name}")
            expected = f"=={installed['version']}"
            if raw_specifier and raw_specifier != expected:
                raise FunctionRuntimePolicyError(
                    f"离线依赖 {name} 必须锁定为当前预集成版本 {expected}"
                )
            normalized.append(
                {"name": name, "specifier": expected, "resolved_version": installed["version"]}
            )
            continue

        if not profile["dynamic_install_allowed"]:
            raise FunctionRuntimePolicyError("当前公网运行时未启用动态依赖安装")
        allowlist = set(profile["dynamic_package_allowlist"])
        if allowlist and name not in allowlist:
            raise FunctionRuntimePolicyError(f"动态依赖未获管理员批准: {name}")
        if not allowlist and not profile["allow_unrestricted_dynamic_dependencies"]:
            raise FunctionRuntimePolicyError("动态依赖白名单为空，不能安装第三方库")
        matched = _EXACT_VERSION.fullmatch(raw_specifier)
        if matched is None:
            raise FunctionRuntimePolicyError(f"公网依赖 {name} 必须使用精确版本，例如 ==1.2.3")
        normalized.append(
            {"name": name, "specifier": raw_specifier, "resolved_version": matched.group(1)}
        )
    return normalized


def normalize_capability_policy(value: Mapping[str, Any] | None) -> dict[str, Any]:
    """Normalize the only context surfaces a Python Function may consume."""

    if value is not None and not isinstance(value, Mapping):
        raise FunctionRuntimePolicyError("capability_policy 必须是对象")
    source = dict(value or {})
    unknown_keys = sorted(set(source) - _ALLOWED_CAPABILITY_POLICY_KEYS)
    if unknown_keys:
        raise FunctionRuntimePolicyError(f"不支持的 capability_policy 字段: {', '.join(unknown_keys)}")
    ontology_context = _safe_list(source.get("ontology_context"), label="ontology_context")
    platform_context = _safe_list(source.get("platform_context"), label="platform_context")
    unknown_ontology = sorted(set(ontology_context) - _ALLOWED_ONTOLOGY_CONTEXT)
    unknown_platform = sorted(set(platform_context) - _ALLOWED_PLATFORM_CONTEXT)
    if unknown_ontology:
        raise FunctionRuntimePolicyError(f"不支持的 ontology_context: {', '.join(unknown_ontology)}")
    if unknown_platform:
        raise FunctionRuntimePolicyError(f"不支持的 platform_context: {', '.join(unknown_platform)}")
    tool_calls = _safe_list(source.get("tool_calls"), label="tool_calls")
    if tool_calls:
        raise FunctionRuntimePolicyError("Function 不允许直接调用 ToolGateway 或平台 Tool")
    if source.get("data_access", "none") != "none":
        raise FunctionRuntimePolicyError("Function 不允许直接访问数据库或源数据")
    if bool(source.get("network_access", False)):
        raise FunctionRuntimePolicyError("Function 执行阶段不允许网络访问")
    if str(source.get("filesystem_access", "none") or "none") != "none":
        raise FunctionRuntimePolicyError("Function 不允许文件系统访问")
    if bool(source.get("secrets_access", False)):
        raise FunctionRuntimePolicyError("Function 不允许读取凭据或密钥")
    return {
        "ontology_context": ontology_context,
        "platform_context": platform_context,
        "tool_calls": [],
        "data_access": "none",
        "network_access": False,
        "filesystem_access": "none",
        "secrets_access": False,
    }


def allowed_import_roots(
    dependency_spec: Any,
    *,
    runtime_profile: Mapping[str, Any] | None,
) -> set[str]:
    profile = normalize_runtime_profile(runtime_profile)
    dependencies = normalize_dependency_spec(dependency_spec, runtime_profile=profile)
    allowed = set(profile["standard_library_imports"])
    for item in dependencies:
        package = profile["packages"].get(item["name"])
        if package:
            allowed.update(package.get("import_names") or [])
        else:
            allowed.add(item["name"].replace("-", "_").split(".")[0])
    return {name.split(".")[0] for name in allowed}


def _validation_error(code: str, message: str, *, line: int | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {"code": code, "message": message}
    if line is not None:
        payload["line"] = int(line)
    return payload


def _is_static_assignment(node: ast.AST) -> bool:
    value = node.value if isinstance(node, (ast.Assign, ast.AnnAssign)) else None
    if value is None:
        return True
    for item in ast.walk(value):
        if isinstance(item, (ast.Call, ast.Await, ast.GeneratorExp, ast.ListComp, ast.SetComp, ast.DictComp)):
            return False
    return isinstance(value, (ast.Constant, ast.List, ast.Tuple, ast.Dict, ast.Set))


def _definition_executes_at_import(node: ast.AST) -> bool:
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        annotations = [
            argument.annotation
            for argument in [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]
            if argument.annotation is not None
        ]
        if node.args.vararg is not None and node.args.vararg.annotation is not None:
            annotations.append(node.args.vararg.annotation)
        if node.args.kwarg is not None and node.args.kwarg.annotation is not None:
            annotations.append(node.args.kwarg.annotation)
        if node.returns is not None:
            annotations.append(node.returns)
        return bool(
            node.decorator_list
            or node.args.defaults
            or node.args.kw_defaults
            or annotations
        )
    if isinstance(node, ast.ClassDef):
        return True
    return False


class _FunctionSourceValidator(ast.NodeVisitor):
    def __init__(self, *, allowed_imports: set[str]) -> None:
        self.allowed_imports = allowed_imports
        self.errors: list[dict[str, Any]] = []
        self.imports: set[str] = set()

    def _error(self, code: str, message: str, node: ast.AST) -> None:
        self.errors.append(_validation_error(code, message, line=getattr(node, "lineno", None)))

    def visit_Import(self, node: ast.Import) -> Any:
        for alias in node.names:
            root = str(alias.name).split(".")[0]
            self.imports.add(root)
            if root in _FORBIDDEN_IMPORTS:
                self._error("forbidden_import", f"禁止导入 {root}", node)
            elif root not in self.allowed_imports:
                self._error("dependency_not_declared", f"导入 {root} 未在 dependency_spec 或运行时中声明", node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> Any:
        if node.level:
            self._error("relative_import_forbidden", "不允许相对导入", node)
            return
        root = str(node.module or "").split(".")[0]
        if not root:
            self._error("import_invalid", "导入模块不能为空", node)
            return
        self.imports.add(root)
        self._error(
            "forbidden_reflection_access",
            "Function 不允许 from ... import ...；请导入模块后使用公开属性",
            node,
        )
        if root in _FORBIDDEN_IMPORTS:
            self._error("forbidden_import", f"禁止导入 {root}", node)
        elif root not in self.allowed_imports:
            self._error("dependency_not_declared", f"导入 {root} 未在 dependency_spec 或运行时中声明", node)

    def visit_Name(self, node: ast.Name) -> Any:
        if node.id in _FORBIDDEN_NAMES or node.id.startswith("__"):
            self._error("forbidden_name", f"不允许使用 {node.id}", node)

    def visit_Attribute(self, node: ast.Attribute) -> Any:
        if node.attr.startswith("_") or node.attr in _FORBIDDEN_REFLECTION_ATTRIBUTES:
            self._error(
                "forbidden_reflection_access",
                f"不允许访问反射或解释器内部属性 {node.attr}",
                node,
            )
        root = node.value
        while isinstance(root, ast.Attribute):
            root = root.value
        if isinstance(root, ast.Name) and root.id in _FORBIDDEN_ATTRIBUTE_ROOTS:
            self._error("forbidden_runtime_access", f"不允许通过 {root.id} 访问运行时资源", node)
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> Any:
        if isinstance(node.func, ast.Name) and node.func.id in _FORBIDDEN_NAMES:
            self._error("forbidden_call", f"不允许调用 {node.func.id}", node)
        if isinstance(node.func, ast.Attribute):
            if node.func.attr in {"get_field", "vformat"}:
                self._error(
                    "forbidden_reflection_access",
                    f"不允许使用动态格式字段能力 {node.func.attr}",
                    node,
                )
            elif node.func.attr in {"format", "format_map"}:
                template = node.func.value.value if isinstance(node.func.value, ast.Constant) else None
                if not isinstance(template, str) or any(
                    token in template for token in _FORBIDDEN_REFLECTION_FORMAT_TOKENS
                ):
                    self._error(
                        "forbidden_reflection_access",
                        "字符串格式化模板必须是静态文本，且不能访问对象内部属性",
                        node,
                    )
        self.generic_visit(node)


class _ContextReadValidator(ast.NodeVisitor):
    def __init__(self) -> None:
        self.reads: list[ast.Name] = []

    def visit_Name(self, node: ast.Name) -> Any:
        if node.id == "context" and isinstance(node.ctx, ast.Load):
            self.reads.append(node)


def validate_function_source_for_purity(source_code: Any, *, purity: Any) -> None:
    """Reject code whose context usage exceeds the final Function purity."""

    normalized = str(purity or "pure").strip().lower()
    if normalized != "pure":
        return
    try:
        tree = ast.parse(str(source_code or ""))
    except SyntaxError:
        return
    visitor = _ContextReadValidator()
    visitor.visit(tree)
    if visitor.reads:
        line = getattr(visitor.reads[0], "lineno", None)
        suffix = f"（第 {line} 行）" if line is not None else ""
        raise FunctionRuntimePolicyError(
            f"纯计算 Function 不能读取 context{suffix}；请改为只使用 inputs，或重新选择依赖只读上下文"
        )


def validate_function_source(
    source_code: Any,
    *,
    dependency_spec: Any,
    runtime_profile: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Perform deterministic validation before a code version may run."""

    source = str(source_code or "")
    max_bytes = int(getattr(settings, "FUNCTION_CODE_MAX_SOURCE_BYTES", 100_000) or 100_000)
    errors: list[dict[str, Any]] = []
    if not source.strip():
        errors.append(_validation_error("source_empty", "Function 源码不能为空"))
    if len(source.encode("utf-8")) > max_bytes:
        errors.append(_validation_error("source_too_large", f"Function 源码超过 {max_bytes} 字节限制"))
    try:
        dependencies = normalize_dependency_spec(dependency_spec, runtime_profile=runtime_profile)
    except FunctionRuntimePolicyError as exc:
        dependencies = []
        errors.append(_validation_error("dependency_policy_invalid", str(exc)))
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        errors.append(_validation_error("syntax_error", f"源码语法错误: {exc.msg}", line=exc.lineno))
        return {
            "valid": False,
            "entrypoint": "main",
            "dependencies": dependencies,
            "imports": [],
            "errors": errors,
            "warnings": [],
        }

    try:
        allowed = allowed_import_roots(dependencies, runtime_profile=runtime_profile)
    except FunctionRuntimePolicyError as exc:
        allowed = set(_STANDARD_IMPORTS)
        errors.append(_validation_error("dependency_policy_invalid", str(exc)))
    visitor = _FunctionSourceValidator(allowed_imports=allowed)
    visitor.visit(tree)
    errors.extend(visitor.errors)

    main_nodes = [
        item
        for item in tree.body
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name == "main"
    ]
    if len(main_nodes) != 1:
        errors.append(_validation_error("entrypoint_invalid", "必须且只能定义一个 main(inputs, context) 函数"))
    else:
        main = main_nodes[0]
        positional = list(main.args.posonlyargs) + list(main.args.args)
        names = [argument.arg for argument in positional]
        if names != ["inputs", "context"] or main.args.vararg or main.args.kwarg or main.args.kwonlyargs:
            errors.append(
                _validation_error(
                    "entrypoint_signature_invalid",
                    "入口函数必须使用 main(inputs, context) 签名",
                    line=main.lineno,
                )
            )
        if isinstance(main, ast.AsyncFunctionDef):
            errors.append(_validation_error("async_entrypoint_forbidden", "Function 不支持 async main", line=main.lineno))

    for item in tree.body:
        if isinstance(item, (ast.Import, ast.ImportFrom, ast.Pass)):
            continue
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if not _definition_executes_at_import(item):
                continue
        if isinstance(item, ast.Assign) and _is_static_assignment(item):
            continue
        errors.append(
            _validation_error(
                "top_level_execution_forbidden",
                "源码顶层只允许导入、函数/类定义和静态常量，不能在导入时执行逻辑",
                line=getattr(item, "lineno", None),
            )
        )

    return {
        "valid": not errors,
        "entrypoint": "main",
        "dependencies": dependencies,
        "imports": sorted(visitor.imports),
        "errors": errors,
        "warnings": [],
    }


def _json_schema_error(schema: Any, value: Any, *, label: str) -> str | None:
    if not isinstance(schema, Mapping) or not schema:
        return None
    try:
        errors = sorted(Draft202012Validator(dict(schema)).iter_errors(value), key=lambda item: list(item.path))
    except Exception as exc:
        return f"{label} Schema 无效"
    if not errors:
        return None
    first = errors[0]
    location = ".".join(str(item) for item in first.path)
    return f"{label} 不符合 Schema{' (' + location + ')' if location else ''}: {first.message}"


def _function_runner_script(
    *,
    source_code: str,
    inputs: Mapping[str, Any],
    context: Mapping[str, Any],
    allowed_imports: set[str],
    max_output_bytes: int,
) -> str:
    """Build a policy-constrained child interpreter for one Function call.

    Source validation limits the language surface, imports finish before the
    audit policy is activated, and OS-facing audit events are then rejected.
    The child receives JSON copies of ``inputs`` and filtered ``context``. It
    is defense in depth, not a replacement for a separately provisioned OS
    container sandbox.
    """

    source_literal = json.dumps(source_code)
    inputs_literal = json.dumps(dict(inputs), ensure_ascii=False, separators=(",", ":"))
    context_literal = json.dumps(dict(context), ensure_ascii=False, separators=(",", ":"))
    imports_literal = json.dumps(sorted(allowed_imports))
    return f'''# -*- coding: utf-8 -*-
import builtins as _builtins
import json as _json
import sys as _sys

_ALLOWED_IMPORTS = set({imports_literal})
_SAFE_BUILTINS = {{
    "abs": abs, "all": all, "any": any, "bool": bool, "dict": dict,
    "enumerate": enumerate, "filter": filter, "float": float, "int": int,
    "isinstance": isinstance, "len": len, "list": list, "map": map,
    "max": max, "min": min, "range": range, "reversed": reversed,
    "round": round, "set": set, "slice": slice, "sorted": sorted,
    "str": str, "sum": sum, "tuple": tuple, "zip": zip,
    "Exception": Exception, "ValueError": ValueError, "KeyError": KeyError,
    "TypeError": TypeError, "ArithmeticError": ArithmeticError, "RuntimeError": RuntimeError,
    "True": True, "False": False, "None": None,
}}
def _restricted_import(name, globals=None, locals=None, fromlist=(), level=0, _import=_builtins.__import__):
    root = str(name).split(".")[0]
    if level or root not in _ALLOWED_IMPORTS:
        raise ImportError(f"Function import is not allowed: {{name}}")
    return _import(name, globals, locals, fromlist, level)
_SAFE_BUILTINS["__import__"] = _restricted_import
__builtins__ = _SAFE_BUILTINS
_dumps = _json.dumps
_write = _sys.stdout.write
_audit_active = False
_BLOCKED_AUDIT_PREFIXES = (
    "socket.", "subprocess.", "ctypes.", "os.", "pathlib.", "shutil.", "tempfile.",
)
_BLOCKED_AUDIT_EVENTS = {{
    "open", "os.chdir", "os.chmod", "os.chown", "os.link", "os.listdir",
    "os.mkdir", "os.remove", "os.rename", "os.rmdir", "os.scandir",
    "os.symlink", "os.system", "os.truncate", "pathlib.Path.glob",
    "pathlib.Path.rglob", "shutil.copyfile", "shutil.copymode", "shutil.copystat",
    "shutil.copytree", "shutil.move", "shutil.rmtree", "tempfile.mkstemp",
    "tempfile.mkdtemp", "tempfile.NamedTemporaryFile", "tempfile.TemporaryFile",
    "tempfile.TemporaryDirectory", "compile", "exec", "marshal.loads",
}}
def _function_audit(event, args):
    if not _audit_active:
        return
    if event in _BLOCKED_AUDIT_EVENTS or event.startswith(_BLOCKED_AUDIT_PREFIXES):
        category = "filesystem" if event == "open" or event.startswith(("os.", "pathlib.", "shutil.", "tempfile.")) else "runtime"
        raise RuntimeError(f"Function {{category}} access is not allowed: {{event}}")
_sys.addaudithook(_function_audit)
del _builtins, _json, _sys
_result = {{"success": False, "data": None, "error": ""}}
try:
    _namespace = {{"__builtins__": _SAFE_BUILTINS, "__name__": "__function__"}}
    exec(compile({source_literal}, "<ontology_function>", "exec"), _namespace, _namespace)
    _audit_active = True
    _data = _namespace["main"]({inputs_literal}, {context_literal})
    _encoded = _dumps(_data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    if len(_encoded.encode("utf-8")) > {int(max_output_bytes)}:
        _result = {{"success": False, "error_code": "output_too_large", "error": "Function 输出超过大小限制"}}
    else:
        _result = {{"success": True, "data": _data}}
except Exception as _exc:
    _result = {{"success": False, "error_code": "execution_failed", "error": f"{{type(_exc).__name__}}: {{_exc}}"}}
_write(_dumps(_result, ensure_ascii=False, separators=(",", ":"), allow_nan=False))
'''


async def execute_function_source(
    source_code: Any,
    *,
    inputs: Mapping[str, Any] | None,
    context: Mapping[str, Any] | None,
    dependency_spec: Any,
    runtime_profile: Mapping[str, Any] | None,
    input_schema: Mapping[str, Any] | None = None,
    output_schema: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Run a validated Function in a policy-constrained child process.

    It is deliberately not a general-purpose sandbox.  The published-version
    service is responsible for revision ownership and authorization; this
    runtime accepts only source, JSON inputs, and pre-filtered context.
    """

    profile = normalize_runtime_profile(runtime_profile)
    safe_inputs = dict(inputs or {})
    safe_context = dict(context or {})
    source_report = validate_function_source(
        source_code,
        dependency_spec=dependency_spec,
        runtime_profile=profile,
    )
    if not source_report["valid"]:
        return {
            "success": False,
            "error_code": "source_invalid",
            "error": "Function 源码未通过系统校验",
            "validation_report": source_report,
            "sandbox_layer": "function_process",
        }
    input_error = _json_schema_error(input_schema, safe_inputs, label="Function 输入")
    if input_error:
        return {
            "success": False,
            "error_code": "input_invalid",
            "error": input_error,
            "sandbox_layer": "function_process",
        }
    try:
        json.dumps(safe_inputs, ensure_ascii=False, allow_nan=False)
        json.dumps(safe_context, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        return {
            "success": False,
            "error_code": "context_not_json",
            "error": "Function 输入或上下文必须是 JSON 可序列化数据",
            "sandbox_layer": "function_process",
        }

    started = time.monotonic()
    script = _function_runner_script(
        source_code=str(source_code or ""),
        inputs=safe_inputs,
        context=safe_context,
        allowed_imports=allowed_import_roots(dependency_spec, runtime_profile=profile),
        max_output_bytes=int(profile["max_output_bytes"]),
    )
    # ``-I`` prevents sitecustomize/user site imports.  A temporary file is
    # only a transport to the child interpreter and is removed immediately.
    path = ""
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", suffix=".py", delete=False) as handle:
            handle.write(script)
            path = handle.name
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-I",
            path,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env={"PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"},
        )
        try:
            stdout, stderr = await asyncio.wait_for(
                process.communicate(), timeout=int(profile["execution_timeout_seconds"])
            )
        except asyncio.TimeoutError:
            process.kill()
            await process.communicate()
            return {
                "success": False,
                "error_code": "execution_timeout",
                "error": "Function 执行超时",
                "sandbox_layer": "function_process",
                "execution_time_ms": round((time.monotonic() - started) * 1000),
            }
        raw_output = stdout.decode("utf-8", errors="replace")
        if process.returncode != 0:
            return {
                "success": False,
                "error_code": "execution_failed",
                "error": (stderr.decode("utf-8", errors="replace") or "Function 子进程执行失败")[:2000],
                "sandbox_layer": "function_process",
                "execution_time_ms": round((time.monotonic() - started) * 1000),
            }
        try:
            result = json.loads(raw_output)
        except json.JSONDecodeError:
            return {
                "success": False,
                "error_code": "runtime_protocol_invalid",
                "error": "Function 运行时没有返回有效 JSON",
                "sandbox_layer": "function_process",
                "execution_time_ms": round((time.monotonic() - started) * 1000),
            }
        if not isinstance(result, Mapping) or not result.get("success"):
            return {
                "success": False,
                "error_code": str(result.get("error_code") or "execution_failed") if isinstance(result, Mapping) else "execution_failed",
                "error": str(result.get("error") or "Function 执行失败") if isinstance(result, Mapping) else "Function 执行失败",
                "sandbox_layer": "function_process",
                "execution_time_ms": round((time.monotonic() - started) * 1000),
            }
        data = result.get("data")
        output_error = _json_schema_error(output_schema, data, label="Function 输出")
        if output_error:
            return {
                "success": False,
                "error_code": "output_invalid",
                "error": output_error,
                "sandbox_layer": "function_process",
                "execution_time_ms": round((time.monotonic() - started) * 1000),
            }
        return {
            "success": True,
            "data": data,
            "sandbox_layer": "function_process",
            "execution_time_ms": round((time.monotonic() - started) * 1000),
        }
    finally:
        if path:
            try:
                os.unlink(path)
            except OSError:
                pass


def compute_function_version_hash(
    *,
    source_code: Any,
    language: Any,
    runtime_key: Any,
    runtime_profile: Mapping[str, Any] | None = None,
    dependency_spec: Any,
    capability_policy: Mapping[str, Any] | None,
    input_schema: Mapping[str, Any] | None,
    output_schema: Mapping[str, Any] | None,
    ontology_revision_id: Any,
    test_inputs: Any = None,
    change_summary: Any = None,
) -> str:
    """Hash every fact that can affect a Function's semantics or execution."""

    profile_input: Mapping[str, Any] | None = runtime_profile
    if profile_input is None:
        profile_input = {"runtime_key": runtime_key}
    normalized_profile = normalize_runtime_profile(profile_input)
    normalized_dependencies = [
        dict(item)
        for item in dependency_spec
        if isinstance(item, Mapping)
    ] if isinstance(dependency_spec, list) else []
    normalized_dependencies.sort(
        key=lambda item: json.dumps(item, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    )
    normalized_test_inputs = [
        dict(item)
        for item in test_inputs
        if isinstance(item, Mapping)
    ] if isinstance(test_inputs, list) else []
    payload = {
        "source_code": str(source_code or "").replace("\r\n", "\n").replace("\r", "\n"),
        "language": str(language or "python").strip().lower(),
        "runtime_key": str(normalized_profile["runtime_key"]),
        "runtime_profile": normalized_profile,
        "dependency_spec": normalized_dependencies,
        "capability_policy": normalize_capability_policy(capability_policy),
        "input_schema": dict(input_schema or {}),
        "output_schema": dict(output_schema or {}),
        "ontology_revision_id": int(ontology_revision_id) if ontology_revision_id is not None else None,
        "test_inputs": normalized_test_inputs,
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


__all__ = [
    "FunctionRuntimePolicyError",
    "allowed_import_roots",
    "compute_function_version_hash",
    "execute_function_source",
    "get_function_capability_contract",
    "get_function_runtime_profile",
    "normalize_capability_policy",
    "normalize_dependency_spec",
    "normalize_runtime_profile",
    "resolve_server_runtime_profile",
    "validate_function_source",
    "validate_function_source_for_purity",
]
