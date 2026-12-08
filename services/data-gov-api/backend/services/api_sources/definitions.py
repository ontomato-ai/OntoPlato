"""Persistence and compilation helpers for user-authored API definitions."""
from __future__ import annotations

import copy
import hashlib
import re
from typing import Any, Mapping
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.api_source_sync import ApiProviderDefinition


PROTOCOL = "rest_json"
RUNTIME_KIND = "declarative_rest_json"
SUPPORTED_CONTROLS = frozenset({
    "text", "url", "password", "select", "number", "boolean", "json",
})
DEFAULT_CAPABILITIES = (
    "test",
    "discover",
    "schema",
    "preview",
    "snapshot_read",
)
RUNTIME_TEMPLATE_KEYS = frozenset({
    "resource_id",
    "page",
    "page_size",
    "offset",
    "cursor",
    "lower_bound",
    "upper_bound",
})
_RUNTIME_ONLY_TEMPLATE_KEYS = RUNTIME_TEMPLATE_KEYS - {"resource_id"}
_PROVIDER_KEY = re.compile(r"^[a-z][a-z0-9_]{2,99}$")
_TEMPLATE = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_.]*)\s*\}\}")
_RESERVED_PROVIDER_KEYS = frozenset({
    "http_api",
    "api_source",
    "declarative_rest_json",
})
_SENSITIVE_REQUEST_KEY_MARKERS = frozenset({
    "api_key",
    "apikey",
    "authorization",
    "client_secret",
    "credential",
    "password",
    "secret",
    "signature",
    "sign",
    "token",
})
_SECRET_BINDING_PREFIXES = ("headers.", "query.", "body.", "auth.")


def generate_provider_key() -> str:
    return f"api_{uuid4().hex[:16]}"


def normalize_provider_key(value: Any, *, allow_empty: bool = False) -> str:
    """Normalize a user-defined Provider key without shadowing runtime identities."""
    key = str(value or "").strip().lower()
    if not key:
        if allow_empty:
            return ""
        raise ValueError("接口提供方标识不能为空")
    if not _PROVIDER_KEY.fullmatch(key):
        raise ValueError("接口提供方标识必须以小写字母开头，只能包含小写字母、数字和下划线")
    if key in _RESERVED_PROVIDER_KEYS:
        raise ValueError("接口提供方标识不能使用系统连接器标识")
    return key


def _contains_template(value: Any) -> bool:
    if isinstance(value, Mapping):
        return any(_contains_template(item) for item in value.values())
    if isinstance(value, list):
        return any(_contains_template(item) for item in value)
    return isinstance(value, str) and bool(_TEMPLATE.search(value))


def _is_sensitive_request_key(value: Any) -> bool:
    normalized = re.sub(r"[^a-z0-9]+", "_", str(value or "").strip().lower()).strip("_")
    if normalized in {
        "token_path",
        "token_path_field",
        "expires_in_field",
        "signature_header",
        "timestamp_header",
        "header_name",
    }:
        return False
    return normalized in _SENSITIVE_REQUEST_KEY_MARKERS or any(
        marker in normalized
        for marker in ("api_key", "apikey", "authorization", "credential", "password", "secret", "signature", "token")
    )


_SIGNATURE_PLACEHOLDER_RE = re.compile(r"\{([a-z_]+)(?::([A-Za-z0-9_.-]+))?\}")
_SIGNATURE_PLACEHOLDER_KEYS = frozenset({
    "method", "path", "query", "query_raw", "body", "body_raw",
    "timestamp", "nonce", "secret", "header", "param",
})
_SIGNATURE_OUTPUT_LOCATIONS = frozenset({"header", "query"})
_SIGNATURE_OUTPUT_ENCODINGS = frozenset({"hex", "base64"})


def _normalize_signature_auth(auth: dict[str, Any], *, legacy_hmac: bool = False) -> None:
    """Normalize a declarative signature (HMAC or plain digest) auth block.

    ``legacy_hmac`` keeps the old ``type="hmac"`` shape working while defaulting
    to the same generalized field contract as ``type="signature"``.
    """
    mode = str(auth.get("mode") or ("hmac" if legacy_hmac else "hmac")).strip().lower()
    if mode not in {"hmac", "digest", "static"}:
        raise ValueError("签名模式只支持 hmac、digest 或 static")
    auth["mode"] = mode
    if mode == "static":
        # 静态预计算签名（AppKey + Sign 静态请求头）：签名由服务商预计算，作为
        # 静态 Header 原样携带，运行时不计算 HMAC/摘要。AppKey/Sign 的请求头名
        # 与凭据字段由 runtime_spec.headers + form_schema 声明，这里只保留 mode。
        auth.pop("algorithm", None)
        auth.pop("canonical", None)
        auth.pop("secret", None)
        auth.pop("output", None)
        auth.pop("timestamp", None)
        auth.pop("nonce", None)
        auth.pop("header_appkey", None)
        auth.pop("header_sign", None)
        return
    algorithm = str(auth.get("algorithm") or "sha256").strip().lower()
    if algorithm not in hashlib.algorithms_available:
        raise ValueError(f"签名算法不受支持: {algorithm}")
    auth["algorithm"] = algorithm
    if mode == "hmac" and not str(auth.get("secret") or "").strip():
        raise ValueError("HMAC 签名必须配置 secret")
    canonical = str(auth.get("canonical") or "{method}\n{path}\n{query}\n{timestamp}\n{body}")
    for match in _SIGNATURE_PLACEHOLDER_RE.finditer(canonical):
        key = match.group(1)
        if key not in _SIGNATURE_PLACEHOLDER_KEYS:
            raise ValueError(f"签名模板占位符不受支持: {key}")
        if key in {"header", "param"} and not match.group(2):
            raise ValueError("签名模板的 header/param 占位符必须带参数名")
    auth["canonical"] = canonical
    output = auth.get("output")
    if isinstance(output, Mapping):
        normalized_output = dict(output)
        if str(normalized_output.get("location") or "header").strip().lower() not in _SIGNATURE_OUTPUT_LOCATIONS:
            raise ValueError("签名输出位置只支持 header 或 query")
        if str(normalized_output.get("encoding") or "hex").strip().lower() not in _SIGNATURE_OUTPUT_ENCODINGS:
            raise ValueError("签名输出编码只支持 hex 或 base64")
        if not str(normalized_output.get("name") or "").strip():
            raise ValueError("签名输出必须配置 name")
        auth["output"] = normalized_output
    for key in ("timestamp", "nonce"):
        cfg = auth.get(key)
        if isinstance(cfg, Mapping):
            normalized_cfg = dict(cfg)
            if str(normalized_cfg.get("location") or "header").strip().lower() not in _SIGNATURE_OUTPUT_LOCATIONS:
                raise ValueError(f"签名{key}位置只支持 header 或 query")
            auth[key] = normalized_cfg


def _validate_public_request_values(value: Any, *, location: str) -> None:
    """Keep credentials out of persisted runtime specs.

    Authentication values must be entered as visual form fields and referenced
    with ``{{field_key}}``.  Non-sensitive request metadata remains declarative
    and can be stored directly in the project-scoped definition.
    """
    if isinstance(value, Mapping):
        for key, item in value.items():
            if _is_sensitive_request_key(key) and not _contains_template(item):
                raise ValueError(
                    f"{location}.{key} 敏感请求参数必须引用认证参数模板"
                )
            _validate_public_request_values(item, location=f"{location}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _validate_public_request_values(item, location=f"{location}[{index}]")


def normalize_form_schema(value: Mapping[str, Any] | None) -> dict[str, Any]:
    schema = dict(value or {})
    fields = schema.get("fields")
    if not isinstance(fields, list):
        raise ValueError("接口提供方必须声明连接参数字段")
    normalized: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in fields:
        if not isinstance(raw, Mapping):
            raise ValueError("连接参数字段格式无效")
        field = dict(raw)
        key = str(field.get("key") or "").strip()
        if not _PROVIDER_KEY.fullmatch(key):
            raise ValueError(f"连接参数标识无效: {key or '<empty>'}")
        if key in _RUNTIME_ONLY_TEMPLATE_KEYS:
            raise ValueError(f"连接参数不能使用运行时保留标识: {key}")
        if key in seen:
            raise ValueError(f"连接参数标识重复: {key}")
        seen.add(key)
        control = str(field.get("control") or "text").strip().lower()
        if control not in SUPPORTED_CONTROLS:
            raise ValueError(f"连接参数控件不受支持: {control}")
        secret = bool(field.get("secret") or field.get("write_only") or control == "password")
        binding = str(field.get("binding") or "").strip()
        if secret and not binding:
            raise ValueError(f"密钥参数必须配置绑定路径: {key}")
        if secret and not any(binding.startswith(prefix) for prefix in _SECRET_BINDING_PREFIXES):
            raise ValueError("密钥参数绑定路径必须以 headers、query 或 body 开头")
        normalized.append({
            **field,
            "key": key,
            "label": str(field.get("label") or key).strip(),
            "control": "password" if secret and control == "text" else control,
            "required": bool(field.get("required")),
            "secret": secret,
            "write_only": secret,
            **(
                {"binding": str(field.get("binding") or "").strip()}
                if binding
                else {}
            ),
        })
    return {**schema, "fields": normalized}


def infer_secret_fields(runtime_spec: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """Derive secret credential-field declarations from ``{{field}}`` templates.

    An AI-authored provider may describe its request templates inside
    ``runtime_spec.headers/query/auth`` yet omit the visual ``form_schema``.
    Reconstruct password-style secret fields from those ``{{field}}``
    references so the datasource edit dialog can render the credential
    parameters, and so later drafts can reuse the stored credentials instead
    of re-asking the user for keys.
    """
    spec = dict(runtime_spec or {})
    keys: set[str] = set()

    def _visit(value: Any) -> None:
        if isinstance(value, str):
            for match in _TEMPLATE.finditer(value):
                key = match.group(1)
                if key not in RUNTIME_TEMPLATE_KEYS:
                    keys.add(key)
        elif isinstance(value, Mapping):
            for item in value.values():
                _visit(item)
        elif isinstance(value, list):
            for item in value:
                _visit(item)

    # Credentials may appear in top-level request sections, in the auth block,
    # or in per-operation (discovery/schema) request sections.  Runtime-only
    # templates (resource_id/page/...) are skipped above.
    for name in ("headers", "query", "body", "auth", "discovery", "schema"):
        value = spec.get(name)
        if value is not None:
            _visit(value)

    fields: list[dict[str, Any]] = []
    for key in sorted(keys):
        # Only simple keys become form fields; dotted templates are nested
        # runtime references and never credentials.
        if not _PROVIDER_KEY.fullmatch(key):
            continue
        fields.append({
            "key": key,
            "label": key,
            "control": "password",
            "secret": True,
            "write_only": True,
            "required": True,
            "binding": _infer_template_binding(spec, key),
        })
    return fields


def _infer_template_binding(runtime_spec: Mapping[str, Any], field_key: str) -> str:
    """Return the binding path (``headers.<name>`` etc.) of a template field."""
    for location in ("headers", "query"):
        value = runtime_spec.get(location)
        if not isinstance(value, Mapping):
            continue
        for name, item in value.items():
            if isinstance(item, str) and item.strip() == f"{{{{{field_key}}}}}":
                return f"{location}.{name}"
    return f"headers.{field_key}"


def normalize_runtime_spec(value: Mapping[str, Any] | None) -> dict[str, Any]:
    spec = copy.deepcopy(dict(value or {}))
    base_url = str(spec.get("base_url") or "").strip()
    if not base_url:
        raise ValueError("接口提供方必须配置 API 根地址")
    allow_insecure_http = bool(spec.get("allow_insecure_http", False))
    if base_url.lower().startswith("http://") or allow_insecure_http:
        # The development switch is checked at definition-write time as well
        # as in the runtime provider.  A templated URL is not a reason to
        # bypass this gate: its resolved value can still be plain HTTP.
        from app.config import settings

        if not allow_insecure_http or not bool(getattr(settings, "API_SOURCE_ALLOW_INSECURE_HTTP", False)):
            raise ValueError("HTTP API 根地址只允许在显式开发开关 API_SOURCE_ALLOW_INSECURE_HTTP 下使用")
    elif not (base_url.startswith("https://") or "{{" in base_url):
        raise ValueError("API 根地址必须使用 HTTPS")
    resource_path = str(spec.get("resource_path") or spec.get("path") or "").strip()
    if not resource_path:
        raise ValueError("接口提供方必须配置数据请求路径")
    record_path = spec.get("record_path")
    if record_path is None:
        record_path = ""
    method = str(spec.get("method") or "GET").strip().upper()
    if method not in {"GET", "POST", "PUT", "PATCH"}:
        raise ValueError("数据请求方法不受支持")
    spec["base_url"] = base_url.rstrip("/")
    spec["allow_insecure_http"] = allow_insecure_http
    spec["resource_path"] = resource_path
    spec["record_path"] = record_path
    spec["method"] = method
    spec["id_field"] = str(spec.get("id_field") or "id").strip()
    spec["source_timezone"] = str(spec.get("source_timezone") or "Asia/Shanghai").strip()
    auth = spec.get("auth")
    if auth in (None, ""):
        auth = {}
    if not isinstance(auth, Mapping):
        raise ValueError("接口认证配置必须是 JSON 对象")
    auth = copy.deepcopy(dict(auth))
    auth_type = str(auth.get("type") or "none").strip().lower()
    if auth_type not in {
        "none", "basic", "bearer", "api_key",
        "oauth2_client_credentials", "oauth2_authorization_code",
        "hmac", "signature",
    }:
        raise ValueError(f"接口认证方式不受支持: {auth_type}")
    if auth_type == "oauth2_client_credentials" and not str(auth.get("token_path") or "").strip():
        raise ValueError("OAuth2 Client Credentials 必须配置 token_path")
    if auth_type in {"hmac", "signature"}:
        _normalize_signature_auth(auth, legacy_hmac=auth_type == "hmac")
    spec["auth"] = auth
    async_job = spec.get("async_job")
    if async_job not in (None, ""):
        if not isinstance(async_job, Mapping):
            raise ValueError("异步任务配置必须是 JSON 对象")
        async_job = copy.deepcopy(dict(async_job))
        if async_job.get("read_only_submit") is not True:
            raise ValueError("异步任务必须明确声明 read_only_submit=true")
        submit = async_job.get("submit") if isinstance(async_job.get("submit"), Mapping) else {}
        poll = async_job.get("poll") if isinstance(async_job.get("poll"), Mapping) else {}
        if not str(submit.get("path") or "").strip() or not str(poll.get("path") or "").strip():
            raise ValueError("异步任务必须配置 submit.path 和 poll.path")
        if str(poll.get("method") or "GET").strip().upper() != "GET":
            raise ValueError("异步任务轮询只允许 GET")
        spec["async_job"] = async_job
    for request_name in ("headers", "query", "body", "auth"):
        _validate_public_request_values(
            spec.get(request_name),
            location=request_name,
        )
    preview = spec.get("preview")
    if preview is not None:
        from .preview_query import normalize_preview_query

        spec["preview"] = normalize_preview_query(preview)
    for operation_name in ("discovery", "schema"):
        operation = spec.get(operation_name)
        if operation in (None, ""):
            continue
        if not isinstance(operation, Mapping):
            raise ValueError(f"{operation_name} 配置必须是 JSON 对象")
        normalized_operation = copy.deepcopy(dict(operation))
        operation_path = str(
            normalized_operation.get("path")
            or normalized_operation.get("resource_path")
            or ""
        ).strip()
        if not operation_path:
            raise ValueError(f"{operation_name} 配置必须包含请求路径")
        operation_method = str(normalized_operation.get("method") or "GET").strip().upper()
        if operation_method not in {"GET", "POST", "PUT", "PATCH"}:
            raise ValueError(f"{operation_name} 请求方法不受支持")
        operation_record_path = normalized_operation.get("record_path")
        response = normalized_operation.get("response")
        if operation_record_path in (None, "") and isinstance(response, Mapping):
            operation_record_path = response.get("record_path")
        if operation_record_path is None:
            operation_record_path = ""
        for request_name in ("headers", "query", "body", "auth"):
            _validate_public_request_values(
                normalized_operation.get(request_name),
                location=f"{operation_name}.{request_name}",
            )
        if isinstance(response, Mapping):
            for request_name in ("headers", "query", "body", "auth"):
                _validate_public_request_values(
                    response.get(request_name),
                    location=f"{operation_name}.response.{request_name}",
                )
        normalized_operation.update({
            "path": operation_path,
            "method": operation_method,
            "record_path": operation_record_path,
            "id_field": str(
                normalized_operation.get("id_field")
                or normalized_operation.get("id_path")
                or "id"
            ).strip(),
            "name_field": str(
                normalized_operation.get("name_field")
                or normalized_operation.get("name_path")
                or "name"
            ).strip(),
        })
        if operation_name == "schema":
            source_key_field = str(
                normalized_operation.get("source_key_field")
                or normalized_operation.get("source_key_path")
                or ""
            ).strip()
            identity_field = str(normalized_operation.get("identity_field") or "").strip()
            normalized_operation.pop("source_key_path", None)
            if source_key_field:
                normalized_operation["source_key_field"] = source_key_field
            else:
                normalized_operation.pop("source_key_field", None)
            if identity_field:
                normalized_operation["identity_field"] = identity_field
            else:
                normalized_operation.pop("identity_field", None)
        spec[operation_name] = normalized_operation
    view_resolution = spec.get("view_resolution")
    if view_resolution not in (None, ""):
        if not isinstance(view_resolution, Mapping):
            raise ValueError("view_resolution 配置必须是 JSON 对象")
        normalized_resolution = copy.deepcopy(dict(view_resolution))
        resolution_path = str(normalized_resolution.get("path") or "").strip()
        if not resolution_path:
            raise ValueError("view_resolution 配置必须包含请求路径")
        resolution_method = str(normalized_resolution.get("method") or "GET").strip().upper()
        if resolution_method not in {"GET", "POST", "PUT", "PATCH"}:
            raise ValueError("view_resolution 请求方法不受支持")
        raw_preferred = normalized_resolution.get("preferred_names")
        if raw_preferred in (None, ""):
            preferred_names = ["全部", "All"]
        elif isinstance(raw_preferred, str):
            preferred_names = [raw_preferred]
        elif isinstance(raw_preferred, (list, tuple)):
            preferred_names = [str(item) for item in raw_preferred]
        else:
            raise ValueError("view_resolution.preferred_names 必须是字符串数组")
        inject = normalized_resolution.get("inject")
        if inject in (None, ""):
            inject = {}
        if not isinstance(inject, Mapping):
            raise ValueError("view_resolution.inject 必须是 JSON 对象")
        normalized_inject = copy.deepcopy(dict(inject))
        inject_location = str(normalized_inject.get("location") or "body").strip().lower()
        if inject_location not in {"body", "query"}:
            raise ValueError("view_resolution.inject.location 只支持 body 或 query")
        normalized_inject["location"] = inject_location
        normalized_inject["field"] = (
            str(normalized_inject.get("field") or "viewId").strip() or "viewId"
        )
        normalized_resolution.update({
            "path": resolution_path,
            "method": resolution_method,
            "record_path": (
                ""
                if normalized_resolution.get("record_path") is None
                else normalized_resolution.get("record_path")
            ),
            "id_field": str(normalized_resolution.get("id_field") or "id").strip(),
            "name_field": str(normalized_resolution.get("name_field") or "name").strip(),
            "preferred_names": [item for item in preferred_names if item.strip()],
            "inject": normalized_inject,
        })
        spec["view_resolution"] = normalized_resolution
    return spec


def normalize_capabilities(values: list[str] | tuple[str, ...] | None, runtime_spec: Mapping[str, Any]) -> list[str]:
    declared = {
        str(item or "").strip().lower()
        for item in (values or DEFAULT_CAPABILITIES)
        if str(item or "").strip()
    }
    declared.update(DEFAULT_CAPABILITIES)
    incremental = runtime_spec.get("incremental")
    if str(runtime_spec.get("updated_at_field") or "").strip() and isinstance(incremental, Mapping):
        declared.add("incremental_read")
    allowed = {
        "test", "discover", "schema", "preview", "snapshot_read",
        "incremental_read", "identity_inventory", "delete_stream",
    }
    unknown = declared - allowed
    if unknown:
        raise ValueError(f"接口提供方能力不受支持: {', '.join(sorted(unknown))}")
    return sorted(declared)


def definition_snapshot(row: ApiProviderDefinition) -> dict[str, Any]:
    form_schema = copy.deepcopy(dict(row.form_schema or {}))
    runtime_spec = copy.deepcopy(dict(row.runtime_spec or {}))
    # 自愈历史遗留的空 form_schema：早期会话里 AI 只在 runtime_spec 的请求
    # 头里写了 {{app_key}}/{{sign}} 模板、却漏写了表单声明，导致编辑数据源
    # 时认证参数完全不可见。这里按模板引用反向补齐密钥字段，无需数据迁移。
    if not (form_schema.get("fields") or []):
        inferred = infer_secret_fields(runtime_spec)
        if inferred:
            form_schema["fields"] = inferred
    return {
        "id": int(row.id),
        "project_id": int(row.project_id),
        "provider_key": str(row.provider_key),
        "provider_version": str(row.provider_version),
        "label": str(row.label),
        "protocol": str(row.protocol),
        "runtime_kind": str(row.runtime_kind),
        "form_schema": form_schema,
        "runtime_spec": runtime_spec,
        "capabilities": list(row.capabilities or []),
    }


def definition_payload(row: ApiProviderDefinition) -> dict[str, Any]:
    payload = definition_snapshot(row)
    form_schema = dict(payload.get("form_schema") or {})
    form_schema["fields"] = [
        {
            **dict(field),
            **({"has_value": True} if row.credential_ref and field.get("secret") else {}),
        }
        for field in form_schema.get("fields") or []
    ]
    payload["form_schema"] = form_schema
    payload.update({
        "provider_definition_id": int(row.id),
        "status": str(row.status),
        "created_by": row.created_by,
        "updated_by": row.updated_by,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "has_secret": bool(row.credential_ref),
    })
    return payload


def _lookup(values: Mapping[str, Any], path: str) -> Any:
    current: Any = values
    for part in path.split("."):
        if not isinstance(current, Mapping) or part not in current:
            raise KeyError(path)
        current = current[part]
    return current


def _render(value: Any, values: Mapping[str, Any]) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _render(item, values) for key, item in value.items()}
    if isinstance(value, list):
        return [_render(item, values) for item in value]
    if not isinstance(value, str):
        return value
    matches = list(_TEMPLATE.finditer(value))
    if not matches:
        return value
    if len(matches) == 1 and matches[0].span() == (0, len(value)):
        key = matches[0].group(1)
        if key in _RUNTIME_ONLY_TEMPLATE_KEYS:
            return value
        try:
            return copy.deepcopy(_lookup(values, key))
        except KeyError as exc:
            raise ValueError(f"接口连接参数缺失: {key}") from exc
    rendered = value
    for match in reversed(matches):
        key = match.group(1)
        if key in RUNTIME_TEMPLATE_KEYS:
            continue
        try:
            replacement = str(_lookup(values, key))
        except KeyError as exc:
            raise ValueError(f"接口连接参数缺失: {key}") from exc
        rendered = rendered[:match.start()] + replacement + rendered[match.end():]
    return rendered


def render_runtime_templates(value: Any, values: Mapping[str, Any]) -> Any:
    """Render read-time placeholders while retaining unknown user variables."""
    if isinstance(value, Mapping):
        return {str(key): render_runtime_templates(item, values) for key, item in value.items()}
    if isinstance(value, list):
        return [render_runtime_templates(item, values) for item in value]
    if not isinstance(value, str):
        return value
    matches = list(_TEMPLATE.finditer(value))
    if not matches:
        return value
    if len(matches) == 1 and matches[0].span() == (0, len(value)):
        key = matches[0].group(1)
        if key in values:
            return copy.deepcopy(values[key])
        return value
    rendered = value
    for match in reversed(matches):
        key = match.group(1)
        if key not in values:
            continue
        rendered = rendered[:match.start()] + str(values[key]) + rendered[match.end():]
    return rendered


def _set_path(target: dict[str, Any], path: str, value: Any) -> None:
    parts = [part for part in str(path or "").split(".") if part]
    if not parts:
        return
    current = target
    for part in parts[:-1]:
        child = current.get(part)
        if not isinstance(child, dict):
            child = {}
            current[part] = child
        current = child
    current[parts[-1]] = copy.deepcopy(value)


def compile_provider_runtime_config(config: Mapping[str, Any]) -> dict[str, Any]:
    values = dict(config or {})
    snapshot = values.get("provider_definition_snapshot")
    if not isinstance(snapshot, Mapping):
        raise ValueError("API 数据源缺少接口提供方定义快照，请重新配置")
    if str(snapshot.get("runtime_kind") or "") != RUNTIME_KIND:
        raise ValueError("接口提供方运行时类型不受支持")
    provider_values = dict(values.get("provider_config") or {})
    form_schema = normalize_form_schema(snapshot.get("form_schema") or {"fields": []})
    for field in form_schema["fields"]:
        key = field["key"]
        if provider_values.get(key) in (None, "") and field.get("default") not in (None, ""):
            provider_values[key] = copy.deepcopy(field["default"])
        if field.get("required") and provider_values.get(key) in (None, ""):
            raise ValueError(f"接口连接参数缺失: {field['label']}")
    runtime = copy.deepcopy(dict(snapshot.get("runtime_spec") or {}))
    for field in form_schema["fields"]:
        if field.get("binding") and field["key"] in provider_values:
            _set_path(runtime, field["binding"], provider_values[field["key"]])
    runtime = _render(runtime, provider_values)
    runtime.update({
        "runtime_kind": RUNTIME_KIND,
        "provider_definition_id": int(values.get("provider_definition_id") or snapshot.get("id") or 0),
        "provider_key": str(values.get("provider_key") or snapshot.get("provider_key") or "").strip().lower(),
        "provider_version": str(values.get("provider_version") or snapshot.get("provider_version") or ""),
        "protocol": str(values.get("protocol") or snapshot.get("protocol") or PROTOCOL),
    })
    if bool(runtime.get("allow_insecure_http")):
        runtime["require_tls"] = False
    for key in ("timeout", "connect_timeout", "read_timeout", "verify_tls"):
        if key in values:
            runtime[key] = values[key]
    return runtime


async def require_provider_definition(
    db: AsyncSession,
    *,
    project_id: int,
    definition_id: int,
    active_only: bool = True,
) -> ApiProviderDefinition:
    query = select(ApiProviderDefinition).where(
        ApiProviderDefinition.id == int(definition_id),
        ApiProviderDefinition.project_id == int(project_id),
    )
    if active_only:
        query = query.where(ApiProviderDefinition.status == "active")
    row = await db.scalar(query)
    if row is None:
        raise LookupError("接口提供方不存在、已停用或不属于当前项目")
    return row


async def prepare_api_datasource_config(
    db: AsyncSession,
    *,
    project_id: int,
    config: Mapping[str, Any],
) -> dict[str, Any]:
    values = dict(config or {})
    raw_id = values.get("provider_definition_id")
    if raw_id in (None, ""):
        snapshot = values.get("provider_definition_snapshot")
        raw_id = snapshot.get("id") if isinstance(snapshot, Mapping) else None
    try:
        definition_id = int(raw_id)
    except (TypeError, ValueError) as exc:
        raise ValueError("请先选择在当前项目中配置的接口提供方") from exc
    if definition_id <= 0:
        raise ValueError("请先选择在当前项目中配置的接口提供方")
    row = await require_provider_definition(
        db,
        project_id=project_id,
        definition_id=definition_id,
    )
    # Keep this boundary defensive even when callers replace the lookup
    # helper in tests or adapters. A datasource may only capture an active
    # definition owned by the same project.
    if int(row.project_id) != int(project_id) or str(row.status or "").lower() != "active":
        raise LookupError("接口提供方不存在、已停用或不属于当前项目")
    supplied_key = str(values.get("provider_key") or "").strip().lower()
    if supplied_key and supplied_key != str(row.provider_key).strip().lower():
        raise ValueError("接口提供方标识与所选定义不一致")
    supplied_version = str(values.get("provider_version") or "").strip()
    if supplied_version and supplied_version != str(row.provider_version):
        raise ValueError("接口提供方版本已变化，请重新加载后再保存")
    return {
        **values,
        "provider_definition_id": int(row.id),
        "provider_key": str(row.provider_key),
        "provider_version": str(row.provider_version),
        "protocol": str(row.protocol),
        "provider_definition_snapshot": definition_snapshot(row),
        "provider_config": dict(values.get("provider_config") or {}),
        **({"secret_ref": str(row.credential_ref)} if row.credential_ref else {}),
    }


__all__ = [
    "DEFAULT_CAPABILITIES",
    "PROTOCOL",
    "RUNTIME_KIND",
    "compile_provider_runtime_config",
    "definition_payload",
    "definition_snapshot",
    "generate_provider_key",
    "infer_secret_fields",
    "normalize_capabilities",
    "normalize_form_schema",
    "normalize_provider_key",
    "normalize_runtime_spec",
    "prepare_api_datasource_config",
    "render_runtime_templates",
    "require_provider_definition",
]
