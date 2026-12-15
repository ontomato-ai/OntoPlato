"""Declarative REST/JSON API provider.

The provider deliberately owns no vendor-specific protocol.  A datasource
instance supplies the endpoint, response path, authentication headers and
pagination contract; the stable connector and sync pipeline keep the same
``http_api`` identity for every such instance.
"""
from __future__ import annotations

import copy
import base64
import asyncio
import hashlib
import hmac
import json
import re
import secrets
import time
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any, Callable, Iterable, Mapping, Optional
from urllib.parse import urlsplit
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx

from ..contracts import (
    ChangeEnvelope,
    ChangeOperation,
    ReadPage,
    ReadRequest,
    SourceCapability,
    SourceField,
    SourceResource,
    SourceSchema,
)
from ..http_runtime import DeclarativeHttpRuntime, HttpRequestDefinition, HttpResult
from ..scan_pagination import scan_pagination
from ..security import OutboundSecurityPolicy
from ..definitions import render_runtime_templates


# 字段定义里常见"行数据实际 key"的候选属性。2026-10-20 真机（明道云）：
# schema 字段定义 id=6acaff…、name="名称"、alias="biz_mtg_name"，而行数据 key 是
# alias（biz_mtg_name）——未配置 source_key_field 时按 id 取值全是空值，
# 关系校验 / 字段映射因此整批阻断。这里把 alias 等常见属性作为自动回退候选，
# 让任何声明式 REST 接口（不限于某一家）在未显式配置时也能对上行 key。
_ROW_KEY_ATTRIBUTES = (
    "alias",
    "name",
    "code",
    "key",
    "field_name",
    "fieldName",
    "source_field",
    "sourceField",
)


def _row_key_candidates(
    raw: Any,
    *,
    field_id: str,
    explicit_source_key: str,
) -> list[str]:
    """返回某字段在行数据里可能使用的 key 候选（按优先级）。

    顺序：显式 source_key_field → 字段定义常见属性（alias/name/code…）→ 字段 ID。
    读取时按顺序取「行里真实存在且未被别的字段占用」的第一个 key。
    """

    candidates: list[str] = []

    def add(value: Any) -> None:
        text = str(value).strip() if value not in (None, "") else ""
        if text and text not in candidates:
            candidates.append(text)

    add(explicit_source_key)
    if isinstance(raw, Mapping):
        for attribute in _ROW_KEY_ATTRIBUTES:
            add(raw.get(attribute))
    add(field_id)
    return candidates


def _mapping(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    if isinstance(value, str) and value.strip():
        try:
            decoded = json.loads(value)
        except (TypeError, ValueError):
            return {}
        return dict(decoded) if isinstance(decoded, Mapping) else {}
    return {}


def _string_set(value: Any) -> set[str]:
    if isinstance(value, str):
        return {item.strip().lower().rstrip(".") for item in value.split(",") if item.strip()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return {str(item).strip().lower().rstrip(".") for item in value if str(item).strip()}
    return set()


def _lookup(payload: Any, path: Any, default: Any = None) -> Any:
    if path in (None, ""):
        return payload
    current = payload
    for part in str(path).split("."):
        if not part:
            continue
        if isinstance(current, Mapping) and part in current:
            current = current[part]
            continue
        if isinstance(current, list) and part.isdigit():
            index = int(part)
            if 0 <= index < len(current):
                current = current[index]
                continue
        return default
    return current


# 声明式签名（signature）占位符：{method} {path} {query} {query_raw} {body}
# {body_raw} {timestamp} {nonce} {secret} {header:Name} {param:Name}
_SIGNATURE_PLACEHOLDER_RE = re.compile(r"\{([a-z_]+)(?::([A-Za-z0-9_.-]+))?\}")


def _canonical_query(query: Mapping[str, Any]) -> str:
    if not isinstance(query, Mapping):
        return ""
    return "&".join(
        f"{key}={query[key]}"
        for key in sorted(query)
        if query[key] not in (None, "")
    )


def _canonical_body(body: Any) -> str:
    if body in (None, ""):
        return ""
    return json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _signature_timestamp(fmt: str) -> str:
    normalized = str(fmt or "unix_seconds").strip().lower()
    if normalized == "unix_seconds":
        return str(int(time.time()))
    if normalized == "unix_millis":
        return str(int(time.time() * 1000))
    if normalized == "iso8601":
        return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    if normalized == "rfc1123":
        return datetime.now(UTC).strftime("%a, %d %b %Y %H:%M:%S GMT")
    raise ValueError(f"签名时间戳格式不受支持: {fmt}")


def _signature_nonce(fmt: str) -> str:
    normalized = str(fmt or "uuid").strip().lower()
    if normalized in {"uuid", "uuid4"}:
        return uuid4().hex
    if normalized in {"random16", "hex16"}:
        return secrets.token_hex(16)
    if normalized in {"random32", "hex32"}:
        return secrets.token_hex(32)
    raise ValueError(f"签名随机数格式不受支持: {fmt}")


def render_signature_canonical(
    template: str,
    *,
    method: str,
    path: str,
    query: Mapping[str, Any],
    body: Any,
    timestamp: str,
    nonce: str,
    secret: str,
    headers: Mapping[str, Any],
) -> str:
    """Render the declarative string-to-sign from a placeholder template."""
    values = {
        "method": str(method or "").upper(),
        "path": str(path or ""),
        "query": _canonical_query(query),
        "query_raw": "&".join(
            f"{key}={value}"
            for key, value in (query or {}).items()
            if value not in (None, "")
        ),
        "body": _canonical_body(body),
        "body_raw": str(body or ""),
        "timestamp": str(timestamp or ""),
        "nonce": str(nonce or ""),
        "secret": str(secret or ""),
    }

    def replace(match: re.Match[str]) -> str:
        key = match.group(1)
        argument = match.group(2)
        if key == "header" and argument:
            for candidate in (argument, argument.lower(), argument.casefold()):
                if candidate in headers:
                    return str(headers[candidate])
            return ""
        if key == "param" and argument and isinstance(query, Mapping):
            return str(query.get(argument) if query.get(argument) is not None else "")
        return values.get(key, "")

    return _SIGNATURE_PLACEHOLDER_RE.sub(replace, template)


def compute_signature_digest(algorithm: str, mode: str, secret: str, canonical: str) -> bytes:
    if str(mode or "hmac").strip().lower() == "digest":
        return hashlib.new(algorithm, canonical.encode()).digest()
    return hmac.new(secret.encode(), canonical.encode(), algorithm).digest()


def encode_signature(digest: bytes, encoding: str) -> str:
    if str(encoding or "hex").strip().lower() == "base64":
        return base64.b64encode(digest).decode()
    return digest.hex()


def _parse_timestamp(value: Any, *, source_timezone: str) -> Optional[datetime]:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        parsed = value
    else:
        text = str(value).strip()
        try:
            parsed = datetime.fromisoformat(text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text)
        except ValueError:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=_timezone(source_timezone))
    return parsed.astimezone(UTC)


def _utc_timestamp(value: Any, *, source_timezone: str) -> Optional[str]:
    parsed = _parse_timestamp(value, source_timezone=source_timezone)
    if parsed is None:
        return None
    rendered = parsed.isoformat(timespec="microseconds").replace("+00:00", "Z")
    if "." in rendered:
        prefix, suffix = rendered.split("Z", 1)
        rendered = f"{prefix.rstrip('0').rstrip('.')}Z{suffix}"
    return rendered


def _timezone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(str(name or "Asia/Shanghai"))
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"invalid API source timezone: {name}") from exc


def _field_type(value: Any) -> str:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int) and not isinstance(value, bool):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, Mapping):
        return "object"
    if isinstance(value, list):
        return "array"
    if _parse_timestamp(value, source_timezone="UTC") is not None:
        return "datetime"
    return "string"


class GenericRestProvider:
    """Run a user-described REST/JSON collection without vendor branches."""

    key = "declarative_rest_json"
    version = "1.0.0"
    capabilities = frozenset({
        SourceCapability.TEST,
        SourceCapability.DISCOVER,
        SourceCapability.SCHEMA,
        SourceCapability.PREVIEW,
        SourceCapability.SNAPSHOT_READ,
        SourceCapability.INCREMENTAL_READ,
    })

    def __init__(
        self,
        config: Mapping[str, Any],
        *,
        transport: Optional[httpx.AsyncBaseTransport] = None,
        address_resolver: Optional[Callable[[str], Iterable[str]]] = None,
    ) -> None:
        self.config = dict(config or {})
        self.provider_key = str(self.config.get("provider_key") or self.key).strip().lower()
        self.provider_version = str(self.config.get("provider_version") or self.version)
        self.base_url = str(self.config.get("base_url") or "").rstrip("/")
        if not self.base_url:
            raise ValueError("generic REST API base_url is required")
        parsed = urlsplit(self.base_url)
        host = str(parsed.hostname or "").lower().rstrip(".")
        if not host:
            raise ValueError("generic REST API base_url host is required")
        self.method = str(self.config.get("method") or "GET").upper()
        if self.method not in {"GET", "POST", "PUT", "PATCH"}:
            raise ValueError("generic REST API method is not supported")
        self.resource_id = str(
            self.config.get("resource_id")
            or self.config.get("resource_name")
            or self.config.get("resource_path")
            or "resource"
        )
        self.resource_name = str(self.config.get("resource_name") or self.resource_id)
        self.resource_path = str(self.config.get("resource_path") or self.config.get("path") or "")
        if not self.resource_path:
            raise ValueError("generic REST API resource_path is required")
        self.headers = {
            str(key): value
            for key, value in _mapping(self.config.get("headers") or self.config.get("headers_json")).items()
            if str(key).lower() != "host"
        }
        self.query = _mapping(self.config.get("query") or self.config.get("query_json"))
        self.body = _mapping(self.config.get("body") or self.config.get("body_json"))
        self.incremental = _mapping(
            self.config.get("incremental") or self.config.get("incremental_json")
        )
        self.record_path = (
            self.config.get("record_path")
            if "record_path" in self.config
            else self.config.get("records_path")
        )
        self.id_field = str(self.config.get("id_field") or "id")
        self.updated_at_field = str(
            self.config.get("updated_at_field")
            or self.config.get("cursor_field")
            or ""
        )
        self.source_timezone = str(self.config.get("source_timezone") or "Asia/Shanghai")
        _timezone(self.source_timezone)
        pagination = _mapping(self.config.get("pagination"))
        self.pagination = {
            **pagination,
            **_mapping(self.config.get("pagination_json")),
        }
        self.discovery = _mapping(self.config.get("discovery"))
        self.schema = _mapping(self.config.get("schema"))
        self.view_resolution = _mapping(self.config.get("view_resolution"))
        self._resolved_view_ids: dict[str, str] = {}
        self._field_bindings: dict[str, dict[str, str]] = {}
        # 每字段的行 key 候选（field_id -> [显式 source_key, alias, name, …, field_id]）
        self._field_candidates: dict[str, dict[str, list[str]]] = {}
        self._binding_diagnostics: dict[str, dict[str, Any]] = {}
        self._identity_fields: dict[str, str] = {}
        self.auth = _mapping(self.config.get("auth"))
        self.async_job = _mapping(self.config.get("async_job"))
        self.preview_spec = _mapping(self.config.get("preview"))
        self._oauth_token: str = ""
        self._oauth_expires_at: float = 0.0
        self.pagination_mode = str(
            self.pagination.get("mode")
            or self.config.get("pagination_mode")
            or "none"
        ).strip().lower()
        if self.pagination_mode not in {"none", "page", "offset", "cursor"}:
            raise ValueError("generic REST API pagination mode is not supported")
        allowed_hosts = _string_set(self.config.get("allowed_hosts")) or {host}
        private_hosts = _string_set(self.config.get("allow_private_hosts"))
        raw_require_tls = self.config.get("require_tls", True)
        require_tls = not (
            raw_require_tls is False
            or str(raw_require_tls).strip().lower() in {"0", "false", "no", "off"}
        )
        if not require_tls:
            from app.config import settings

            if not bool(getattr(settings, "API_SOURCE_ALLOW_INSECURE_HTTP", False)):
                raise ValueError(
                    "HTTP API Provider 需要显式启用 API_SOURCE_ALLOW_INSECURE_HTTP 开发开关"
                )
        self.runtime = DeclarativeHttpRuntime(
            base_url=self.base_url,
            headers=self.headers,
            security=OutboundSecurityPolicy(
                allowed_hosts=allowed_hosts,
                allow_private_hosts=private_hosts,
                require_tls=require_tls,
                **({"address_resolver": address_resolver} if address_resolver is not None else {}),
            ),
            transport=transport,
            timeout_seconds=float(self.config.get("timeout") or 30),
        )
        runtime_secrets = [
            str(value)
            for key, value in self.auth.items()
            if str(key).lower() in {"password", "secret", "client_secret", "token", "api_key", "value"}
            and value not in (None, "")
        ]
        self.runtime._secret_values.extend(runtime_secrets)

    def read_request(self, resource_id: str, *, page_size: int = 1000) -> ReadRequest:
        return ReadRequest(resource_id=str(resource_id), page_size=page_size)

    async def test_connection(self) -> bool:
        if self.discovery:
            await self.discover_resources()
            return True
        await self.read_page(self.read_request(self.resource_id, page_size=1))
        return True

    def _view_injection(self) -> tuple[str, str]:
        inject = _mapping(self.view_resolution.get("inject"))
        location = str(inject.get("location") or "body").strip().lower()
        if location not in {"body", "query"}:
            location = "body"
        field = str(inject.get("field") or "viewId").strip() or "viewId"
        return location, field

    def _view_configured_value(self) -> Any:
        location, field = self._view_injection()
        source = self.query if location == "query" else self.body
        return source.get(field)

    async def _ensure_view_resolved(self, resource_id: str) -> str:
        """Resolve the default view only when the caller left the view blank.

        A configured view is authoritative; auto-resolution is an opt-in
        convenience for providers whose row-list API requires a worksheet
        view id (for example Mingdao HAP).  The result is cached per resource
        on this provider instance so paging does not refetch the view list.
        """

        if not self.view_resolution:
            return ""
        configured = self._view_configured_value()
        if configured not in (None, "") and str(configured).strip():
            return ""
        return await self._resolve_view_id(str(resource_id))

    def fixed_view_id(self) -> str:
        return str(self._view_configured_value() or "").strip()

    async def probe_read_view(self, resource_id: str) -> dict[str, Any]:
        """接入预检需要明确视图，避免按上游列表顺序选择业务范围。"""
        if fixed := self.fixed_view_id():
            return {"id": fixed, "mode": "fixed"}
        if not self.view_resolution:
            return {}
        details = {}
        await self._resolve_view_id(resource_id, probe_details=details)
        return details

    async def _resolve_view_id(self, resource_id: str, *, probe_details: dict[str, Any] | None = None) -> str:
        resolution = self.view_resolution
        if not resolution:
            return ""
        cache_key = str(resource_id)
        cached = self._resolved_view_ids.get(cache_key)
        if cached is not None and probe_details is None:
            return cached
        records = await self._read_operation_records(
            resolution,
            resource_id=cache_key,
        )
        id_path = str(resolution.get("id_field") or "id")
        name_path = str(resolution.get("name_field") or "name")
        preferred = [
            str(item)
            for item in (resolution.get("preferred_names") or ["全部", "All"])
            if str(item).strip()
        ]
        selected: Mapping[str, Any] | None = None
        for name in preferred:
            matches = [row for row in records if str(_lookup(row, name_path, "") or "").strip() == name]
            if matches:
                if probe_details is not None and len(matches) > 1:
                    raise ValueError("多个视图使用了相同的默认名称，请明确选择视图")
                selected = matches[0]
                break
        if selected is None and records:
            if probe_details is not None and len(records) > 1:
                raise ValueError("该表有多个视图，请明确选择一个视图")
            selected = records[0]
        view_id = str(_lookup(selected, id_path, "") or "").strip() if selected is not None else ""
        if not view_id:
            raise ValueError("默认视图解析失败：视图列表中没有可用视图")
        self._resolved_view_ids[cache_key] = view_id
        if probe_details is not None:
            probe_details.update(id=view_id, name=str(_lookup(selected, name_path, "") or ""), mode="resolved")
        return view_id

    async def execute_operation(
        self,
        definition: HttpRequestDefinition,
        *,
        variables: Optional[Mapping[str, Any]] = None,
    ):
        """Execute one already-governed declarative operation.

        The capability executor owns authorization and binding validation;
        this method deliberately only reuses the provider's authenticated
        runtime, retry policy, host allow-list and response-size limits.
        """
        method = str(definition.method or "").strip().upper()
        if method not in {"GET", "POST", "PUT", "PATCH"}:
            raise ValueError("generic REST API operation method is not supported")
        if not str(definition.path or "").strip():
            raise ValueError("generic REST API operation path is required")
        render_values = dict(variables or {})
        return await self._request(
            HttpRequestDefinition(
                method=method,
                path=render_runtime_templates(definition.path, render_values),
                headers=render_runtime_templates(definition.headers, render_values),
                query=render_runtime_templates(definition.query, render_values),
                json_body=render_runtime_templates(definition.json_body, render_values),
                record_path=definition.record_path,
            ),
            variables=render_values,
        )

    def build_source_access_grant(self, *, resource_id: str, expires_at: str) -> dict[str, Any]:
        provider_config = copy.deepcopy(self.config)
        provider_config.pop("secret_ref", None)
        provider_config["scan_pagination"] = scan_pagination(self, resource_id)
        provider_config["resource_id"] = str(resource_id)
        resource_key = str(resource_id)
        resolved_view_id = self._resolved_view_ids.get(resource_key)
        if resolved_view_id:
            # 同步侧运行旧版本时不会做默认视图解析；把已经解析好的具体
            # viewId 固化进 grant，保证控制面预览与同步读取同一份视图。
            location, field = self._view_injection()
            target_key = "query" if location == "query" or self.method == "GET" else "body"
            target = dict(provider_config.get(target_key) or {})
            if not str(target.get(field) or "").strip():
                target[field] = resolved_view_id
            provider_config[target_key] = target
        return {
            "connector_key": self.key,
            "provider_key": self.provider_key,
            "provider_version": self.provider_version,
            "resource_id": str(resource_id),
            "base_url": self.base_url,
            "headers": dict(self.headers),
            "provider_config": provider_config,
            "source_timezone": self.source_timezone,
            # 字段 ID → 行数据 key 候选：data-sync 侧按同一规则把行 key 绑回字段 ID，
            # 否则「平台按字段 ID 取值」与「同步按原始行 key 取值」会分叉
            # （明道云 alias=biz_mtg_name 真机，2026-10-20）。调用方通常已先
            # fetch_schema（用于 schema 指纹校验），因此候选已就绪。
            "field_bindings": {
                field_id: list(candidates)
                for field_id, candidates in (self._field_candidates.get(resource_key) or {}).items()
            },
            "expires_at": str(expires_at),
        }

    async def discover_resources(self) -> list[SourceResource]:
        if self.discovery:
            records = await self._read_operation_records(
                self.discovery,
                resource_id=self.resource_id,
            )
            id_path = str(
                self.discovery.get("id_field")
                or self.discovery.get("id_path")
                or "id"
            )
            name_path = str(
                self.discovery.get("name_field")
                or self.discovery.get("name_path")
                or "name"
            )
            type_path = str(
                self.discovery.get("type_field")
                or self.discovery.get("type_path")
                or "type"
            )
            resources: list[SourceResource] = []
            for index, raw in enumerate(records):
                resource_id = _lookup(raw, id_path)
                if resource_id in (None, ""):
                    raise ValueError(
                        f"configured discovery record {index} is missing {id_path}"
                    )
                resource_id = str(resource_id)
                name = str(_lookup(raw, name_path, resource_id) or resource_id)
                resource_type = str(
                    _lookup(raw, type_path, "api_collection") or "api_collection"
                )
                resources.append(SourceResource(
                    resource_id=resource_id,
                    name=name,
                    resource_type=resource_type,
                    metadata={
                        "provider": self.provider_key,
                        "provider_version": self.provider_version,
                        "discovery": True,
                        "raw": dict(raw),
                    },
                ))
            return resources
        return [SourceResource(
            resource_id=self.resource_id,
            name=self.resource_name,
            resource_type="api_collection",
            metadata={
                "provider": self.provider_key,
                "provider_version": self.provider_version,
                "path": self.resource_path,
                "method": self.method,
            },
        )]

    async def fetch_schema(self, resource_id: str) -> SourceSchema:
        if self.schema:
            records = await self._read_operation_records(
                self.schema,
                resource_id=str(resource_id),
            )
            id_path = str(
                self.schema.get("id_field")
                or self.schema.get("id_path")
                or "id"
            )
            name_path = str(
                self.schema.get("name_field")
                or self.schema.get("name_path")
                or id_path
            )
            type_path = str(
                self.schema.get("type_field")
                or self.schema.get("type_path")
                or "type"
            )
            nullable_path = self.schema.get("nullable_field") or self.schema.get("nullable_path")
            # 字段 ID 是稳定引用，source key 是行数据的实际取值键。两者必须成对
            # 保留，不能再用 alias 覆盖 ID，否则 Schema 漂移与既有映射会失去稳定身份。
            source_key_path = str(
                self.schema.get("source_key_field")
                or self.schema.get("source_key_path")
                or ""
            ).strip()
            fields: list[SourceField] = []
            field_bindings: dict[str, str] = {}
            field_candidates: dict[str, list[str]] = {}
            source_key_owners: dict[str, str] = {}
            for index, raw in enumerate(records):
                field_id = _lookup(raw, id_path)
                if field_id in (None, ""):
                    raise ValueError(
                        f"configured schema record {index} is missing {id_path}"
                    )
                field_id = str(field_id)
                if field_id in field_bindings:
                    raise ValueError(f"configured schema contains duplicate field id: {field_id}")
                raw_source_key = _lookup(raw, source_key_path) if source_key_path else None
                source_key = str(raw_source_key) if raw_source_key not in (None, "") else field_id
                owner = source_key_owners.get(source_key)
                if owner is not None and owner != field_id:
                    raise ValueError(
                        f"configured schema source key is ambiguous: {source_key} ({owner}, {field_id})"
                    )
                source_key_owners[source_key] = field_id
                field_bindings[field_id] = source_key
                # 行数据 key 可能与字段 ID 不一致（明道云 alias=biz_mtg_name）。
                # 显式配置优先；未配置时按字段定义里的 alias/name 等属性自动回退。
                field_candidates[field_id] = _row_key_candidates(
                    raw,
                    field_id=field_id,
                    explicit_source_key=source_key if source_key_path else "",
                )
                source_type = _lookup(raw, type_path)
                normalized_type = self._normalize_declared_type(source_type)
                if normalized_type == "string" and source_type in (None, ""):
                    normalized_type = "string"
                nullable = True
                if nullable_path:
                    nullable_value = _lookup(raw, str(nullable_path))
                    if nullable_value is not None:
                        nullable = bool(nullable_value)
                elif _lookup(raw, "required") is not None:
                    nullable = not bool(_lookup(raw, "required"))
                fields.append(SourceField(
                    field_id=field_id,
                    name=str(_lookup(raw, name_path, field_id) or field_id),
                    normalized_type=normalized_type,
                    source_key=source_key,
                    source_type=source_type,
                    nullable=nullable,
                    metadata={"source_key": source_key, "raw": dict(raw)},
                ))
            conflicting_keys = sorted(
                source_key
                for field_id, source_key in field_bindings.items()
                if source_key != field_id
                and source_key in field_bindings
                and field_bindings[source_key] != source_key
            )
            if conflicting_keys:
                raise ValueError(
                    "configured schema source key conflicts with another field id: "
                    + ", ".join(conflicting_keys)
                )
            resource_key = str(resource_id)
            self._field_bindings[resource_key] = field_bindings
            self._field_candidates[resource_key] = field_candidates
            self._binding_diagnostics[resource_key] = {
                "source_key_field": source_key_path,
                "field_count": len(field_bindings),
            }
            configured_identity = str(self.schema.get("identity_field") or self.id_field)
            identity_field = configured_identity
            if configured_identity not in field_bindings:
                identity_matches = [
                    field_id
                    for field_id, source_key in field_bindings.items()
                    if source_key == configured_identity
                ]
                if len(identity_matches) == 1:
                    identity_field = identity_matches[0]
            self._identity_fields[resource_key] = identity_field
            await self._ensure_view_resolved(resource_key)
            return SourceSchema(
                resource_id=resource_key,
                name=self.resource_name,
                fields=fields,
                identity_field=identity_field,
                metadata={
                    "provider": self.provider_key,
                    "provider_version": self.provider_version,
                    "schema": True,
                    "field_bindings": dict(field_bindings),
                },
            )
        page = await self.read_page(self.read_request(resource_id, page_size=100))
        rows = [dict(item.data) for item in page.records]
        keys: list[str] = []
        for row in rows:
            for key in row:
                if key not in keys:
                    keys.append(str(key))
        fields = [SourceField(
            field_id=key,
            name=key,
            normalized_type=next((_field_type(row.get(key)) for row in rows if row.get(key) is not None), "string"),
            source_key=key,
            nullable=any(row.get(key) is None for row in rows),
        ) for key in keys]
        return SourceSchema(
            resource_id=str(resource_id),
            name=self.resource_name,
            fields=fields,
            identity_field=self.id_field,
            metadata={"provider": self.provider_key, "provider_version": self.provider_version},
        )

    async def _read_operation_records(
        self,
        operation: Mapping[str, Any],
        *,
        resource_id: str,
    ) -> list[Mapping[str, Any]]:
        """Execute a user-configured discovery/schema operation.

        Operations inherit the provider's authenticated HTTP runtime but own
        their method, path, response path and optional pagination contract.
        This keeps vendor APIs declarative while retaining the same retry and
        outbound security controls as row reads.
        """
        spec = dict(operation or {})
        response = _mapping(spec.get("response"))
        path = str(spec.get("path") or spec.get("resource_path") or "").strip()
        if not path:
            raise ValueError("configured API operation path is required")
        method = str(spec.get("method") or "GET").strip().upper()
        if method not in {"GET", "POST", "PUT", "PATCH"}:
            raise ValueError("configured API operation method is not supported")
        record_path = spec.get("record_path") or response.get("record_path") or ""
        query_template = _mapping(spec.get("query") or response.get("query"))
        body_template = _mapping(spec.get("body") or response.get("body"))
        operation_headers = _mapping(spec.get("headers"))
        pagination = _mapping(spec.get("pagination"))
        mode = str(pagination.get("mode") or "none").strip().lower()
        if mode not in {"none", "page", "offset", "cursor"}:
            raise ValueError("configured API operation pagination mode is not supported")
        page_number = 1
        offset = 0
        cursor: Any = None
        records: list[Mapping[str, Any]] = []
        seen_cursors: set[str] = set()
        max_pages = max(1, min(int(spec.get("max_pages") or 100), 1000))
        for _ in range(max_pages):
            values = {
                "resource_id": str(resource_id),
                "page": page_number,
                "page_size": int(spec.get("page_size") or 1000),
                "offset": offset,
                "cursor": cursor,
            }
            query = render_runtime_templates(copy.deepcopy(query_template), values)
            body = render_runtime_templates(copy.deepcopy(body_template), values)
            request_values = query if method == "GET" else body
            template_source = query_template if method == "GET" else body_template
            if mode == "page":
                if not self._template_declares(template_source, "page"):
                    request_values[str(pagination.get("page_param") or "page")] = page_number
                if not self._template_declares(template_source, "page_size"):
                    request_values[str(pagination.get("page_size_param") or "page_size")] = values["page_size"]
            elif mode == "offset":
                if not self._template_declares(template_source, "offset"):
                    request_values[str(pagination.get("offset_param") or "offset")] = offset
                if not self._template_declares(template_source, "page_size"):
                    request_values[str(pagination.get("page_size_param") or "limit")] = values["page_size"]
            elif mode == "cursor" and cursor not in (None, ""):
                if not self._template_declares(template_source, "cursor"):
                    request_values[str(pagination.get("cursor_param") or "cursor")] = cursor
            if method == "GET":
                query = request_values
            else:
                body = request_values
            result = await self._request(
                HttpRequestDefinition(
                    method=method,
                    path=render_runtime_templates(path, values),
                    headers=operation_headers,
                    query=query,
                    json_body=body,
                    record_path=record_path,
                ),
                variables=values,
            )
            page_records = [item for item in result.records if isinstance(item, Mapping)]
            records.extend(page_records)
            if mode == "none":
                break
            total = _lookup(result.payload, pagination.get("total_path"))
            try:
                total = int(total) if total is not None else None
            except (TypeError, ValueError):
                total = None
            if mode == "page":
                has_more = (
                    page_number * values["page_size"] < total
                    if total is not None
                    else len(page_records) >= values["page_size"]
                )
                if not has_more:
                    break
                page_number += 1
            elif mode == "offset":
                has_more = (
                    offset + values["page_size"] < total
                    if total is not None
                    else len(page_records) >= values["page_size"]
                )
                if not has_more:
                    break
                offset += values["page_size"]
            else:
                next_cursor = _lookup(result.payload, pagination.get("next_cursor_path"))
                if next_cursor in (None, "", False):
                    break
                marker = json.dumps(next_cursor, sort_keys=True, default=str)
                if marker in seen_cursors:
                    raise ValueError("configured API operation cursor pagination did not make progress")
                seen_cursors.add(marker)
                cursor = next_cursor
        else:
            raise ValueError("configured API operation page limit exceeded")
        return records

    @staticmethod
    def _normalize_declared_type(value: Any) -> str:
        normalized = str(value or "").strip().lower()
        if normalized in {"bool", "boolean", "checkbox"}:
            return "boolean"
        if normalized in {"int", "integer", "long"}:
            return "integer"
        if normalized in {"float", "double", "decimal", "number", "numeric"}:
            return "number"
        if normalized in {"datetime", "timestamp", "date", "time"}:
            return "datetime"
        if normalized in {"object", "json", "map"}:
            return "object"
        if normalized in {"array", "list", "multi"}:
            return "array"
        return "string"

    def preview_query_spec(self, resource_id: str) -> dict[str, Any]:
        overrides = _mapping(self.preview_spec.get('resources'))
        return {**self.preview_spec, **_mapping(overrides.get(str(resource_id)))}

    async def lookup_preview_key(self, resource_id: str, column: str, value: Any) -> dict[str, Any] | None:
        from urllib.parse import quote

        from ..preview_query import normalize_exact_key_lookup

        raw_spec = self.preview_query_spec(resource_id).get('key_lookup')
        if raw_spec is None:
            return None
        spec = normalize_exact_key_lookup(raw_spec)
        if spec['column'] != column:
            return None
        path = spec['path']
        resource_param = spec.get('resource_param')
        if not resource_param and '{{resource_id}}' not in path and not self.discovery and resource_id != self.resource_id:
            return None
        if not resource_param and '{{resource_id}}' not in path and self.discovery:
            # 对多资源 Provider，固定路径只能在资源级配置中声明。
            override = _mapping(_mapping(self.preview_spec.get('resources')).get(str(resource_id)))
            if not override.get('key_lookup'):
                return None
        auth_parameter = None
        if str(self.auth.get('type') or '').strip().lower() == 'api_key' and str(self.auth.get('location') or '').strip().lower() == 'query':
            auth_parameter = str(self.auth.get('param') or self.auth.get('param_name') or 'api_key')
        if auth_parameter in {spec['key_param'], resource_param} and auth_parameter is not None:
            raise ValueError('key_lookup 参数与接口认证参数冲突')
        query = {spec['key_param']: value}
        if resource_param:
            query[resource_param] = resource_id
        path = path.replace('{{resource_id}}', quote(str(resource_id), safe=''))
        result = await self._request(HttpRequestDefinition(method='GET', path=path, query=query, record_path=None))
        records = _lookup(result.payload, spec['record_path'])
        if not isinstance(records, list):
            raise ValueError('key_lookup 响应路径没有返回记录数组')
        if not records:
            return {'rows': [], 'complete': bool(spec.get('complete_response')), 'rows_examined': 0}
        field_candidates, _ = await self._read_binding_context(resource_id)
        fields = _mapping(self.preview_query_spec(resource_id).get('field_map'))
        candidates = list(dict.fromkeys([column, fields.get(column, column), *field_candidates.get(column, [])]))
        rows = []
        complete = bool(spec.get('complete_response')) and len(records) <= 100
        for raw in records[:100]:
            if not isinstance(raw, Mapping):
                complete = False
                continue
            present = next((raw[key] for key in candidates if key in raw), None)
            if type(present) not in (str, int, float) or str(present) != str(value):
                complete = False
                continue
            row = dict(raw)
            for field, aliases in field_candidates.items():
                if field not in row:
                    for alias in aliases:
                        if alias in raw:
                            row[field] = raw[alias]
                            break
            for field, raw_field in fields.items():
                if field not in row and raw_field in raw:
                    row[field] = raw[raw_field]
            row[column] = present
            rows.append(row)
        return {'rows': rows, 'complete': complete, 'rows_examined': min(len(records), 100)}

    def preview_capabilities(self, resource_id: str) -> dict[str, Any]:
        if self.async_job:
            return {"mode": "single", "filter_operators": [], "projection": False, "sortable_fields": []}
        spec = self.preview_query_spec(resource_id)
        ops = spec.get("filter_ops")
        return {
            "mode": "single" if self.pagination_mode == "none" else self.pagination_mode,
            "filter_operators": list(ops) if isinstance(ops, list) and spec.get("filter_param") else [],
            "filter_fields": spec.get("filter_fields"),
            "projection": bool(spec.get("projection_param")),
            "sortable_fields": list(spec.get("sort_fields") or []) if spec.get("sort_param") else [],
        }

    async def preview(self, resource_id: str, limit: int = 100) -> ReadPage:
        return await self.read_page(self.read_request(resource_id, page_size=min(max(limit, 1), 1000)))

    def preview_columns(
        self,
        resource_id: str,
        rows: list[Mapping[str, Any]],
    ) -> list[str]:
        """返回预览列顺序：字段 ID（字段定义顺序）在前，未绑定的原始 key 在后。

        行数据里同一字段可能同时存在原始 key（如明道云 biz_mtg_name）与绑定后的
        字段 ID；直接展示 ``rows[0].keys()`` 会同一字段出现两列。
        """

        if not rows:
            return []
        candidates = self._field_candidates.get(str(resource_id)) or {}
        if not candidates:
            return list(rows[0].keys())
        bound_row_keys: set[str] = set()
        for keys in candidates.values():
            for key in keys:
                if key in rows[0]:
                    bound_row_keys.add(key)
                    break
        # 行里同时有「原始 alias key」与「绑定后的字段 ID key」：alias 已被字段 ID 代表，
        # 字段 ID 已在 candidates.keys() 里，两者都从 extras 排除，避免同一列出现两次。
        field_ids = set(candidates.keys())
        extras = [
            key
            for key in rows[0].keys()
            if key not in bound_row_keys and key not in field_ids
        ]
        return list(candidates.keys()) + extras

    async def certify_capabilities(self, resource_id: str) -> dict[str, Any]:
        request = self.read_request(resource_id, page_size=16)
        page = await self.read_page(request)
        samples = [page]
        if page.has_more and page.next_page_token:
            samples.append(await self.read_page(replace(request, page_token=page.next_page_token)))
        records = [row for sample in samples for row in sample.records]
        ids = [str(item.record_id or "").strip() for item in records]
        timestamps = [str((item.source_cursor or {}).get("updated_at") or "").strip() for item in records]
        stable_identity = (bool(ids) and all(ids) and len(ids) == len(set(ids))
                           and not any(sample.metadata.get("synthetic_identity_count") for sample in samples))
        total = page.metadata.get("total")
        mode = "none" if self.async_job else self.pagination_mode
        progressed = not page.has_more
        if len(samples) == 2:
            next_page = samples[1]
            progressed = (next_page.next_page_token != page.next_page_token and
                          (bool(next_page.records) or next_page.has_more or total in (None, len(records))))
        if any(sample.metadata.get("invalid_record_count") for sample in samples):
            progressed = False
        if mode == "cursor" and not page.has_more:
            progressed = bool(page.metadata.get("verified_page_end") or total is not None and total == len(page.records))
        if total is not None and not page.has_more and total != len(page.records):
            progressed = False
        system_updated_at = bool(timestamps) and all(timestamps)
        checks = {
            "resource_readable": True,
            "pagination_progress": progressed,
            "stable_record_identity": stable_identity,
            "system_updated_at": system_updated_at,
            "stable_composite_sort": bool(self.updated_at_field and stable_identity and system_updated_at),
        }
        return {
            "incremental_certified": all(checks.values()),
            "identity_inventory_certified": False,
            "delete_capability_certified": False,
            "checks": checks,
            "pagination_evidence": {"mode": mode, "sample_pages": len(samples), "sample_rows": len(records),
                                    "source_total": total, "full_scan_verified": False,
                                    "full_scan_validation": "during_execution",
                                    "incremental_ordering": "local_window_merge"},
            "provider": self.provider_key,
            "provider_version": self.provider_version,
            "resource_id": str(resource_id),
            "requires_environment_validation": not all(checks.values()),
        }

    async def read_page(self, request: ReadRequest) -> ReadPage:
        field_candidates, field_bindings = await self._read_binding_context(request.resource_id)
        page_number, offset, cursor = self._pagination_values(request)
        if self.async_job:
            result = await self._read_async_job(request)
        else:
            view_id = await self._ensure_view_resolved(request.resource_id)
            result = await self._request(
                self._request_definition(
                    resource_id=request.resource_id,
                    page_size=request.page_size,
                    page_number=page_number,
                    offset=offset,
                    cursor=cursor,
                    lower_bound=request.lower_bound,
                    upper_bound=request.upper_bound,
                    view_id=view_id,
                    preview_filters=request.preview_filters,
                    preview_fields=request.preview_fields,
                    preview_sort=request.preview_sort,
                ),
                variables={"resource_id": request.resource_id},
            )
        raw_records = [item for item in result.records if isinstance(item, Mapping)]
        preview_fields = _mapping(self.preview_query_spec(request.resource_id).get('field_map')) if request.preview_query else {}
        envelopes: list[ChangeEnvelope] = []
        synthetic_identity_count = 0
        mapped_fields: set[str] = set()
        for index, row in enumerate(raw_records):
            canonical_row = dict(row)
            for field, remote in preview_fields.items():
                if remote in row:
                    canonical_row.setdefault(field, row[remote])
            # 行 key 可能与字段 ID 不同（明道云 alias=biz_mtg_name）：按候选顺序把
            # 行值绑回稳定字段 ID，后续采样/字段映射/关系校验都按字段 ID 取值。
            used_row_keys: set[str] = set()
            for field_id, candidates in field_candidates.items():
                matched_key = next(
                    (
                        candidate
                        for candidate in candidates
                        if candidate in row and candidate not in used_row_keys
                    ),
                    None,
                )
                if matched_key is None:
                    continue
                canonical_row[field_id] = row[matched_key]
                mapped_fields.add(field_id)
                used_row_keys.add(matched_key)
            # 兼容旧行为：显式 field_bindings（候选列表已覆盖，这里只兜底未命中项）。
            for field_id, source_key in field_bindings.items():
                if field_id not in mapped_fields and source_key in row:
                    canonical_row[field_id] = row[source_key]
                    mapped_fields.add(field_id)
            identity_field = self._identity_fields.get(str(request.resource_id), self.id_field)
            identity_value = self._row_value(row, identity_field, field_candidates)
            record_id = "" if identity_value is None else str(identity_value).strip()
            if not record_id:
                # 明道云行数据的稳定 ID 是 `_id`；字段定义里的 `id` 是字段 ID，不是记录 ID。
                # 未显式配置或配置值在行里不存在时，按常见系统 ID 字段回退，避免
                # 增量同步把每行都退化成 row-N（游标不稳定、去重失效）。
                record_id = self._record_id_fallback(row, field_candidates)
            if not record_id:
                record_id = f"row-{index}"
                synthetic_identity_count += 1
            raw_updated_at = (
                self._row_value(row, self.updated_at_field, field_candidates)
                if self.updated_at_field
                else None
            )
            updated_at = _utc_timestamp(raw_updated_at, source_timezone=self.source_timezone)
            if not self._within_window(updated_at, record_id, request):
                continue
            envelopes.append(ChangeEnvelope(
                record_id=record_id,
                operation=ChangeOperation.UPSERT,
                data=canonical_row,
                occurred_at=_parse_timestamp(raw_updated_at, source_timezone=self.source_timezone),
                source_cursor={
                    "updated_at": updated_at,
                    "record_id": record_id,
                    "page": page_number,
                    "offset": offset,
                },
            ))
        total_path = self.pagination.get("total_path")
        raw_total = _lookup(result.payload, total_path) if total_path else None
        try:
            total = int(str(raw_total)) if raw_total is not None else None
            if total is not None and total < 0:
                total = None
        except (TypeError, ValueError):
            total = None
        next_token: Optional[dict[str, Any]] = None
        has_more = False
        has_more_path = self.pagination.get("has_more_path")
        reported_more = _lookup(result.payload, has_more_path) if has_more_path else None
        more_basis = "none"
        if not self.async_job and self.pagination_mode in {"page", "offset"}:
            position = (page_number - 1) * request.page_size if self.pagination_mode == "page" else offset
            if isinstance(reported_more, bool):
                has_more, more_basis = reported_more, "provider"
            elif total is not None:
                has_more, more_basis = position + request.page_size < total, "total"
            else:
                has_more, more_basis = len(raw_records) >= request.page_size, "page_size_inference"
            if has_more:
                next_token = ({"page": page_number + 1} if self.pagination_mode == "page"
                              else {"offset": offset + request.page_size})
        elif not self.async_job and self.pagination_mode == "cursor":
            cursor_path = self.pagination.get("next_cursor_path")
            next_cursor = _lookup(result.payload, cursor_path) if cursor_path else None
            more_basis = "provider"
            if next_cursor is not None and next_cursor is not False and next_cursor != "":
                has_more = True
                next_token = {"cursor": next_cursor}
        last = envelopes[-1] if envelopes else None
        metadata: dict[str, Any] = {"total": total, "provider": self.provider_key, "has_more_basis": more_basis}
        missing_cursor = object()
        metadata["verified_page_end"] = ((not self.async_job and self.pagination_mode in {"page", "offset"} and reported_more is False) or
            (self.pagination_mode == "cursor" and bool(self.pagination.get("next_cursor_path")) and
             _lookup(result.payload, self.pagination["next_cursor_path"], missing_cursor) is not missing_cursor))
        metadata["synthetic_identity_count"] = synthetic_identity_count
        metadata["invalid_record_count"] = len(result.records) - len(raw_records)
        if field_candidates:
            # 诊断：哪些字段在样本行里完全对不上 key（典型：字段 ID 与行 key 不一致
            # 且字段定义里没有 alias/name 可回退）。不再静默返回全空值。
            unmapped = [field_id for field_id in field_candidates if field_id not in mapped_fields]
            metadata["field_binding"] = {
                **self._binding_diagnostics.get(str(request.resource_id), {}),
                "mapped_field_count": len(mapped_fields),
                "field_count": len(field_candidates),
                "unmapped_field_ids": unmapped[:20],
            }
        return ReadPage(
            records=envelopes,
            candidate_cursor=dict(last.source_cursor) if last else {},
            has_more=has_more,
            next_page_token=next_token,
            metadata=metadata,
        )

    async def _read_binding_context(
        self, resource_id: str
    ) -> tuple[dict[str, list[str]], dict[str, str]]:
        """返回 (字段 ID → 行 key 候选, 字段 ID → 显式 source_key)。

        只要配置了 schema 操作就构建候选（含 alias/name 自动回退）；没有 schema
        操作时行 key 本身就是列名，不需要映射，也避免 fetch_schema → read_page 递归。
        """

        if not self.schema:
            return {}, {}
        resource_key = str(resource_id)
        if resource_key not in self._field_candidates:
            await self.fetch_schema(resource_key)
        return (
            self._field_candidates.get(resource_key, {}),
            self._field_bindings.get(resource_key, {}),
        )

    @staticmethod
    def _row_value(
        row: Mapping[str, Any],
        configured_field: str,
        field_candidates: Mapping[str, list[str]],
    ) -> Any:
        field = str(configured_field)
        candidates = list(field_candidates.get(field) or [])
        if field not in candidates:
            candidates.append(field)
        for candidate in candidates:
            if candidate in row:
                return row[candidate]
        return None

    @staticmethod
    def _record_id_fallback(
        row: Mapping[str, Any],
        field_candidates: Mapping[str, list[str]],
    ) -> str:
        """行记录 ID 回退：显式 id_field 在行里不存在时取常见稳定系统 ID 字段。"""

        for candidate in ("_id", "id", "rowId", "rowid", "uuid"):
            value = row.get(candidate)
            if value not in (None, ""):
                return str(value)
            for alias in field_candidates.get(candidate) or []:
                value = row.get(alias)
                if value not in (None, ""):
                    return str(value)
        return ""

    async def _read_async_job(self, request: ReadRequest) -> HttpResult:
        """Run an explicitly declared read-only submit/poll operation."""

        job = self.async_job
        if job.get("read_only_submit") is not True:
            raise ValueError("异步 API 任务必须明确声明 read_only_submit=true")
        submit = _mapping(job.get("submit"))
        poll = _mapping(job.get("poll"))
        submit_method = str(submit.get("method") or "POST").upper()
        poll_method = str(poll.get("method") or "GET").upper()
        if submit_method not in {"GET", "POST"} or poll_method != "GET":
            raise ValueError("异步 API 任务只支持只读 GET 或声明为只读的 POST 提交与 GET 轮询")
        submit_path = str(submit.get("path") or "").strip()
        poll_path = str(poll.get("path") or "").strip()
        if not submit_path or not poll_path:
            raise ValueError("异步 API 任务缺少 submit.path 或 poll.path")
        values = {"resource_id": request.resource_id, "page_size": request.page_size}
        submit_result = await self._request(
            HttpRequestDefinition(
                method=submit_method,
                path=submit_path,
                headers=_mapping(submit.get("headers")),
                query=_mapping(submit.get("query")),
                json_body=_mapping(submit.get("body")),
                record_path=None,
            ),
            variables=values,
        )
        job_id = _lookup(submit_result.payload, job.get("job_id_path") or "job_id")
        if job_id in (None, ""):
            raise ValueError("异步 API 提交响应缺少任务 ID")
        status_path = str(job.get("status_path") or "status")
        result_path = str(job.get("result_path") or "data.items")
        success_statuses = {str(item).lower() for item in (job.get("success_statuses") or ["completed", "success"])}
        failure_statuses = {str(item).lower() for item in (job.get("failure_statuses") or ["failed", "error"])}
        max_attempts = max(1, min(int(job.get("max_attempts") or 30), 300))
        interval = max(0.0, min(float(job.get("poll_interval_seconds") or 1), 60.0))
        for attempt in range(max_attempts):
            if attempt:
                await asyncio.sleep(interval)
            poll_result = await self._request(
                HttpRequestDefinition(
                    method=poll_method,
                    path=poll_path,
                    headers=_mapping(poll.get("headers")),
                    query=_mapping(poll.get("query")),
                    record_path=None,
                ),
                variables={**values, "job_id": str(job_id)},
            )
            status = str(_lookup(poll_result.payload, status_path) or "").lower()
            if status in failure_statuses:
                raise ValueError(f"异步 API 任务失败: {status}")
            if status in success_statuses:
                records = _lookup(poll_result.payload, result_path, [])
                if not isinstance(records, list):
                    raise ValueError("异步 API 结果路径没有返回记录数组")
                return HttpResult(records=records, payload=poll_result.payload, status_code=poll_result.status_code)
        raise ValueError("异步 API 任务轮询超过最大次数")

    async def _request(
        self,
        definition: HttpRequestDefinition,
        *,
        variables: Optional[Mapping[str, Any]] = None,
    ):
        """Apply only declarative standard auth before the bounded HTTP call."""

        values = dict(variables or {})
        auth_type = str(self.auth.get("type") or "none").strip().lower()
        headers = dict(definition.headers or {})
        query = dict(definition.query or {})
        if auth_type == "basic":
            username = str(self.auth.get("username") or "")
            password = str(self.auth.get("password") or "")
            if not username or not password:
                raise ValueError("Basic Auth 缺少用户名或密码")
            encoded = base64.b64encode(f"{username}:{password}".encode()).decode()
            headers["Authorization"] = f"Basic {encoded}"
        elif auth_type == "oauth2_client_credentials":
            token = await self._oauth_client_credentials()
            headers["Authorization"] = f"Bearer {token}"
        elif auth_type in {"hmac", "signature"}:
            if str(self.auth.get("mode") or "hmac").strip().lower() == "static":
                # 静态预计算签名（AppKey + Sign 静态请求头）：签名在调用方
                # 预计算后作为静态 Header 原样携带（已在编译时注入到
                # definition.headers），运行时不计算，直接透传。
                pass
            else:
                headers, query = self._signature_auth(definition, headers, query, values)
        elif auth_type == "oauth2_authorization_code" and self.auth.get("token"):
            headers["Authorization"] = f"Bearer {self.auth['token']}"
        elif auth_type not in {"", "none", "bearer", "api_key"}:
            raise ValueError(f"API 认证方式不受支持: {auth_type}")
        if auth_type == "bearer" and self.auth.get("token"):
            headers["Authorization"] = f"Bearer {self.auth['token']}"
        if auth_type == "api_key":
            location = str(self.auth.get("location") or "header").strip().lower()
            value = str(self.auth.get("value") or self.auth.get("api_key") or "")
            if not value:
                raise ValueError("API Key 认证缺少密钥值")
            if location == "query":
                param_name = str(self.auth.get("param") or self.auth.get("param_name") or "api_key")
                query[param_name] = value
            else:
                header_name = str(self.auth.get("header") or self.auth.get("header_name") or "X-API-Key")
                headers[header_name] = value
        return await self.runtime.request(
            HttpRequestDefinition(
                method=definition.method,
                path=render_runtime_templates(definition.path, values),
                headers=render_runtime_templates(headers, values),
                query=render_runtime_templates(query, values),
                json_body=render_runtime_templates(definition.json_body, values),
                form_body=render_runtime_templates(definition.form_body, values),
                record_path=definition.record_path,
            ),
            variables=values,
        )

    async def _oauth_client_credentials(self) -> str:
        now = time.time()
        if self._oauth_token and self._oauth_expires_at > now + 30:
            return self._oauth_token
        token_path = str(self.auth.get("token_path") or "").strip()
        client_id = str(self.auth.get("client_id") or "")
        client_secret = str(self.auth.get("client_secret") or "")
        if not token_path or not client_id or not client_secret:
            raise ValueError("OAuth2 Client Credentials 缺少 token_path、client_id 或 client_secret")
        body = {
            "grant_type": "client_credentials",
        }
        scope = str(self.auth.get("scope") or "").strip()
        if scope:
            body["scope"] = scope
        headers = {"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"}
        auth_style = str(self.auth.get("client_auth") or "body").strip().lower()
        if auth_style == "basic":
            encoded = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
            headers["Authorization"] = f"Basic {encoded}"
        else:
            body.update({"client_id": client_id, "client_secret": client_secret})
        response = await self.runtime.request(
            HttpRequestDefinition(
                method="POST",
                path=token_path,
                headers=headers,
                form_body=body,
                record_path=None,
            )
        )
        token_path_field = str(self.auth.get("token_path_field") or "access_token")
        token = _lookup(response.payload, token_path_field)
        if token in (None, ""):
            raise ValueError("OAuth2 Token 响应缺少 access_token")
        expires_field = str(self.auth.get("expires_in_field") or "expires_in")
        try:
            expires_in = max(60, int(_lookup(response.payload, expires_field, 300)))
        except (TypeError, ValueError):
            expires_in = 300
        self._oauth_token = str(token)
        self._oauth_expires_at = now + expires_in
        return self._oauth_token

    def _signature_auth(
        self,
        definition: HttpRequestDefinition,
        headers: dict[str, Any],
        query: dict[str, Any],
        variables: Mapping[str, Any],
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Apply a declarative HMAC/digest signature to headers and/or query."""
        mode = str(self.auth.get("mode") or "hmac").strip().lower()
        algorithm = str(self.auth.get("algorithm") or "sha256").strip().lower()
        secret = str(self.auth.get("secret") or "")
        canonical_template = str(
            self.auth.get("canonical") or "{method}\n{path}\n{query}\n{timestamp}\n{body}"
        )
        output = _mapping(self.auth.get("output"))
        timestamp_cfg = _mapping(self.auth.get("timestamp"))
        nonce_cfg = _mapping(self.auth.get("nonce"))

        # 旧 hmac 字段兼容：signature_header/timestamp_header → output/timestamp
        if not output and self.auth.get("signature_header"):
            output = {"location": "header", "name": str(self.auth.get("signature_header")), "encoding": "hex"}
        if not output:
            output = {"location": "header", "name": "X-Signature", "encoding": "hex"}
        if not timestamp_cfg and self.auth.get("timestamp_header"):
            timestamp_cfg = {"location": "header", "name": str(self.auth.get("timestamp_header")), "format": "unix_seconds"}

        timestamp = _signature_timestamp(timestamp_cfg.get("format", "unix_seconds")) if timestamp_cfg else ""
        nonce = _signature_nonce(nonce_cfg.get("format", "uuid")) if nonce_cfg else ""

        path = str(render_runtime_templates(definition.path, variables))
        rendered_query = render_runtime_templates(dict(query), variables)
        body = render_runtime_templates(definition.json_body, variables)

        # {header:X} 占位符要能看到全局请求头（self.headers）+ 本次请求头
        canonical = render_signature_canonical(
            canonical_template,
            method=str(definition.method or "").upper(),
            path=path,
            query=rendered_query if isinstance(rendered_query, Mapping) else {},
            body=body,
            timestamp=timestamp,
            nonce=nonce,
            secret=secret,
            headers={**self.headers, **headers},
        )
        digest = compute_signature_digest(algorithm, mode, secret, canonical)
        signature = encode_signature(digest, output.get("encoding", "hex"))

        result_headers = dict(headers)
        result_query = dict(query)

        def place(config: Mapping[str, Any], value: str, default_name: str) -> None:
            if not config:
                return
            location = str(config.get("location") or "header").strip().lower()
            name = str(config.get("name") or default_name)
            if location == "query":
                result_query[name] = value
            else:
                result_headers[name] = value

        if timestamp_cfg:
            place(timestamp_cfg, timestamp, "X-Timestamp")
        if nonce_cfg:
            place(nonce_cfg, nonce, "X-Nonce")
        place(output, signature, "X-Signature")
        return result_headers, result_query

    def _request_definition(
        self,
        *,
        resource_id: str,
        page_size: int,
        page_number: int,
        offset: int,
        cursor: Any,
        lower_bound: Optional[str],
        upper_bound: Optional[str],
        view_id: str = "",
        preview_filters: tuple[Mapping[str, Any], ...] = (),
        preview_fields: tuple[str, ...] = (),
        preview_sort: tuple[Mapping[str, Any], ...] = (),
    ) -> HttpRequestDefinition:
        runtime_values = {
            "resource_id": resource_id,
            "page": page_number,
            "page_size": page_size,
            "offset": offset,
            "cursor": cursor,
            "lower_bound": lower_bound,
            "upper_bound": upper_bound,
        }
        query = render_runtime_templates(dict(self.query), runtime_values)
        body = render_runtime_templates(copy.deepcopy(self.body), runtime_values)
        if view_id:
            location, field = self._view_injection()
            target = query if location == "query" or self.method == "GET" else body
            if not str(target.get(field) or "").strip():
                target[field] = view_id
        values = query if self.method == "GET" else body
        page_param = str(self.pagination.get("page_param") or "page")
        page_size_param = str(self.pagination.get("page_size_param") or "page_size")
        offset_param = str(self.pagination.get("offset_param") or "offset")
        cursor_param = str(self.pagination.get("cursor_param") or "cursor")
        if self.pagination_mode == "page":
            if not self._template_declares(self.query if self.method == "GET" else self.body, "page"):
                values[page_param] = page_number
            if not self._template_declares(self.query if self.method == "GET" else self.body, "page_size"):
                values[page_size_param] = page_size
        elif self.pagination_mode == "offset":
            if not self._template_declares(self.query if self.method == "GET" else self.body, "offset"):
                values[offset_param] = offset
            if not self._template_declares(self.query if self.method == "GET" else self.body, "page_size"):
                values[str(self.pagination.get("page_size_param") or "limit")] = page_size
        elif self.pagination_mode == "cursor":
            template = self.query if self.method == "GET" else self.body
            if cursor not in (None, "") and not self._template_declares(template, "cursor"):
                values[cursor_param] = cursor
            if self.pagination.get("page_size_param") and not self._template_declares(template, "page_size"):
                values[page_size_param] = page_size
        preview = self.preview_query_spec(resource_id)
        fields = _mapping(preview.get('field_map'))
        operators = _mapping(preview.get('filter_op_map'))
        mapped_filters = [
            {**item, 'column': fields.get(item['column'], item['column']), 'op': operators.get(item['op'], item['op'])}
            for item in preview_filters
        ]
        mapped_sort = [{**item, 'column': fields.get(item['column'], item['column'])} for item in preview_sort]
        for param, value in (
            (preview.get('filter_param'), mapped_filters),
            (preview.get('projection_param'), [fields.get(field, field) for field in preview_fields]),
            (preview.get('sort_param'), mapped_sort),
        ):
            if param and value:
                values[str(param)] = json.dumps(value, ensure_ascii=False, default=str) if self.method == "GET" else list(value)
        if lower_bound not in (None, ""):
            parameter = self.incremental.get("lower_bound_param")
            if parameter:
                values[str(parameter)] = lower_bound
        if upper_bound not in (None, ""):
            parameter = self.incremental.get("upper_bound_param")
            if parameter:
                values[str(parameter)] = upper_bound
        if "record_path" in self.config:
            # Preserve an explicit empty path for APIs whose response is the
            # record array itself. Older configs without the key use common
            # envelope candidates for compatibility.
            record_path = self.record_path
        else:
            record_path = (
                "data.items",
                "data.records",
                "items",
                "records",
                "data",
            )
        return HttpRequestDefinition(
            method=self.method,
            path=render_runtime_templates(self.resource_path, runtime_values),
            query=query,
            json_body=body,
            record_path=record_path,
        )

    @staticmethod
    def _template_declares(value: Any, variable: str) -> bool:
        marker = "{{" + str(variable) + "}}"
        if isinstance(value, Mapping):
            return any(GenericRestProvider._template_declares(item, variable) for item in value.values())
        if isinstance(value, list):
            return any(GenericRestProvider._template_declares(item, variable) for item in value)
        return marker in str(value).replace(" ", "") if isinstance(value, str) else False

    def _pagination_values(self, request: ReadRequest) -> tuple[int, int, Any]:
        token = request.page_token if isinstance(request.page_token, Mapping) else {}
        return (
            max(1, int(token.get("page") or 1)),
            max(0, int(token.get("offset") or 0)),
            token.get("cursor"),
        )

    def _within_window(self, updated_at: Optional[str], record_id: str, request: ReadRequest) -> bool:
        if not any((request.lower_bound, request.upper_bound, request.committed_cursor)):
            return True
        current = _parse_timestamp(updated_at, source_timezone=self.source_timezone)
        if current is None:
            return False
        lower = _parse_timestamp(request.lower_bound, source_timezone=self.source_timezone)
        upper = _parse_timestamp(request.upper_bound, source_timezone=self.source_timezone)
        if lower is not None and current < lower:
            return False
        if upper is not None and current > upper:
            return False
        committed = request.committed_cursor if isinstance(request.committed_cursor, Mapping) else {}
        committed_at = _parse_timestamp(committed.get("updated_at"), source_timezone=self.source_timezone)
        if committed_at is not None and lower is not None and committed_at == lower:
            return (current, record_id) > (committed_at, str(committed.get("record_id") or ""))
        return True


__all__ = ["GenericRestProvider"]
