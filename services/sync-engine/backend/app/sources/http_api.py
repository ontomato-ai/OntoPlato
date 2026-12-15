"""Bounded HTTP API source reader using short-lived access grants."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
import ipaddress
import json
import socket
from typing import Any, Iterator, Mapping
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx

from app.config import settings
from app.sources.api_provider import ApiSourceProviderAdapter, api_source_provider_adapters
from app.sources import providers as _builtin_api_source_providers  # noqa: F401
from app.sources.http_security import raise_for_bounded_response, read_bounded_response


_RFC1918_NETWORKS = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
)
_ULA_NETWORK = ipaddress.ip_network("fc00::/7")


def _normalize_address(value: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    address = ipaddress.ip_address(value)
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        return address.ipv4_mapped
    return address


def _is_approved_private_address(
    address: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> bool:
    if isinstance(address, ipaddress.IPv4Address):
        return any(address in network for network in _RFC1918_NETWORKS)
    return address in _ULA_NETWORK


@dataclass(frozen=True)
class SourceAccessGrant:
    connector_key: str
    provider_key: str
    provider_version: str
    runtime_kind: str
    resource_id: str
    expires_at: datetime
    base_url: str
    headers: Mapping[str, str]
    resolved_address: str
    host_header: str
    sni_hostname: str
    source_timezone: str = "Asia/Shanghai"
    provider_config: Mapping[str, Any] = field(default_factory=dict)
    #: 字段 ID → 行数据 key 候选（平台侧 schema 绑定结果）。API 的字段定义 ID 与
    #: 行数据 key 不一致时（明道云 alias=biz_mtg_name），同步侧必须按同一规则把
    #: 行 key 绑回字段 ID，否则发布取不到字段值。
    field_bindings: Mapping[str, Any] = field(default_factory=dict)

    @staticmethod
    def _host_is_allowed(hostname: str) -> bool:
        host = str(hostname or "").strip().lower().rstrip(".")
        allowed = {
            item.strip().lower().rstrip(".")
            for item in str(settings.API_SOURCE_ALLOWED_HOSTS or "").split(",")
            if item.strip()
        }
        if not allowed:
            return False
        return host in allowed or any(host.endswith(f".{suffix}") for suffix in allowed if suffix.startswith("."))

    @staticmethod
    def _private_host_is_allowed(hostname: str) -> bool:
        host = str(hostname or "").strip().lower().rstrip(".")
        allowed = {
            item.strip().lower().rstrip(".")
            for item in str(settings.API_SOURCE_PRIVATE_HOSTS or "").split(",")
            if item.strip()
        }
        return host in allowed

    @staticmethod
    def _resolve_allowed_address(hostname: str) -> str:
        host = str(hostname or "").strip().lower().rstrip(".")
        try:
            addresses = {_normalize_address(host)}
        except ValueError:
            try:
                addresses = {
                    _normalize_address(item[4][0])
                    for item in socket.getaddrinfo(host, None)
                }
            except (OSError, ValueError) as exc:
                raise ValueError("source access grant hostname cannot be resolved") from exc
        if not addresses:
            raise ValueError("source access grant hostname cannot be resolved")
        for address in addresses:
            if (
                address.is_loopback
                or address.is_link_local
                or (
                    isinstance(address, ipaddress.IPv6Address)
                    and address.is_site_local
                )
                or address.is_reserved
                or address.is_unspecified
                or address.is_multicast
            ):
                raise ValueError("source access grant points to a private or local address")
            if address.is_global:
                continue
            if (
                _is_approved_private_address(address)
                and SourceAccessGrant._private_host_is_allowed(host)
            ):
                continue
            raise ValueError("source access grant points to a private or local address")
        return str(min(addresses, key=lambda address: (address.version != 4, int(address))))

    @classmethod
    def from_payload(
        cls,
        payload: Mapping[str, Any],
        *,
        expected_connector: str,
        expected_resource: str,
        expected_provider: str | None = None,
        expected_provider_version: str | None = None,
        allowed_hosts: set[str] | None = None,
    ) -> "SourceAccessGrant":
        connector_key = str(payload.get("connector_key") or "").strip().lower()
        resource_id = str(payload.get("resource_id") or "").strip()
        expected_connector_key = str(expected_connector or "").strip().lower()
        expected_provider_key = str(expected_provider or "").strip().lower()
        legacy_expected_connector = (
            expected_connector_key not in {"", "http_api"}
            and expected_provider_key == expected_connector_key
        )
        connector_matches = connector_key == expected_connector_key or (
            legacy_expected_connector and connector_key == "http_api"
        )
        if not connector_matches:
            raise ValueError("source access grant connector does not match the publication plan")
        provider_key = str(payload.get("provider_key") or "").strip().lower()
        provider_version = str(payload.get("provider_version") or "").strip()
        runtime_kind = str(payload.get("runtime_kind") or "").strip().lower()
        # Legacy grants used the concrete provider as connector_key.  They are
        # accepted only when the caller expects that legacy identity; all
        # generic HTTP grants must carry an explicit provider identity.
        if connector_key == "http_api" and not provider_key:
            raise ValueError("source access grant provider identity is required")
        if connector_key != "http_api" and not provider_key:
            provider_key = connector_key
            provider_version = provider_version or str(payload.get("connector_version") or "").strip()
        if expected_provider and provider_key != str(expected_provider).strip().lower():
            raise ValueError("source access grant provider does not match the publication plan")
        if expected_provider_version and provider_version != str(expected_provider_version).strip():
            raise ValueError("source access grant provider version does not match the publication plan")
        if not runtime_kind:
            raise ValueError("source access grant runtime kind is required")
        if resource_id != str(expected_resource).strip():
            raise ValueError("source access grant resource does not match the publication plan")
        try:
            expires_at = datetime.fromisoformat(str(payload.get("expires_at") or "").replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("source access grant expiry is invalid") from exc
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        if expires_at <= datetime.now(UTC):
            raise ValueError("source access grant has expired")
        base_url = str(payload.get("base_url") or "").rstrip("/")
        parsed = urlsplit(base_url)
        hostname = parsed.hostname
        scheme = str(parsed.scheme or "").lower()
        # 与**控制面**同口径：明文 HTTP 只在显式开发开关下允许，默认仍要求 HTTPS。
        # 真机缺陷（2026-10-10，批次 5344）：这里原先无条件要求 https，而平台侧受
        # `API_SOURCE_ALLOW_INSECURE_HTTP` 控制 ⇒ 明文 HTTP API 源可以接入/建模/发布，
        # 却在同步期 100% 失败（"source access grant requires an HTTPS base URL"），
        # 属"声明得比执行宽"的断链。开关未打开时行为与原先完全一致（仍然拒绝 http）。
        allow_insecure_http = bool(
            getattr(settings, "API_SOURCE_ALLOW_INSECURE_HTTP", False)
        )
        allowed_schemes = {"https"} | ({"http"} if allow_insecure_http else set())
        if not hostname or scheme not in allowed_schemes:
            raise ValueError("source access grant requires an HTTPS base URL")
        if parsed.username is not None or parsed.password is not None:
            raise ValueError("source access grant URL credentials are not allowed")
        configured_hosts = (
            {
                str(item).strip().lower().rstrip(".")
                for item in allowed_hosts
                if str(item or "").strip()
            }
            if allowed_hosts is not None
            else None
        )
        if configured_hosts is not None:
            host_allowed = hostname.lower().rstrip(".") in configured_hosts
        else:
            host_allowed = cls._host_is_allowed(hostname)
        if not host_allowed:
            raise ValueError(
                f"API 源访问域名 {hostname} 未加入部署白名单 "
                "API_SOURCE_ALLOWED_HOSTS，请联系管理员添加后重试"
            )
        resolved_address = cls._resolve_allowed_address(hostname)
        rendered_host = f"[{hostname}]" if ":" in hostname else hostname
        default_port = 443 if scheme == "https" else 80
        host_header = (
            rendered_host
            if parsed.port is None or parsed.port == default_port
            else f"{rendered_host}:{parsed.port}"
        )
        source_timezone = str(payload.get("source_timezone") or "Asia/Shanghai")
        try:
            ZoneInfo(source_timezone)
        except ZoneInfoNotFoundError as exc:
            raise ValueError("source access grant timezone is invalid") from exc
        return cls(
            connector_key=connector_key,
            provider_key=provider_key,
            provider_version=provider_version,
            runtime_kind=runtime_kind,
            resource_id=resource_id,
            expires_at=expires_at,
            base_url=base_url,
            headers={str(key): str(value) for key, value in dict(payload.get("headers") or {}).items()},
            resolved_address=resolved_address,
            host_header=host_header,
            sni_hostname=hostname.lower().rstrip("."),
            source_timezone=source_timezone,
            provider_config=(
                dict(payload.get("provider_config"))
                if isinstance(payload.get("provider_config"), Mapping)
                else {}
            ),
            field_bindings=(
                {
                    str(field_id): [str(item) for item in candidates if str(item)]
                    for field_id, candidates in dict(payload.get("field_bindings") or {}).items()
                    if isinstance(candidates, (list, tuple))
                }
                if isinstance(payload.get("field_bindings"), Mapping)
                else {}
            ),
        )


def _row_scope_keeps(row: Mapping[str, Any], scope: Any) -> bool:
    """执行冻结行范围；未知条件抛错，不能扩大读取范围。"""
    if not scope:
        return True
    if not isinstance(scope, Mapping):
        raise ValueError("API row_scope must be an object")
    if scope.get("enabled") is False:
        return True
    mode = str(scope.get("match_mode") or "any")
    if mode not in {"any", "all"}:
        raise ValueError("API row_scope match_mode is invalid")
    hits = []
    for item in scope.get("exclusions") or []:
        if not isinstance(item, Mapping) or not item.get("column"):
            raise ValueError("API row_scope exclusion is invalid")
        op, value = str(item.get("op") or ""), item.get("value")
        raw = row.get(str(item["column"]))
        text, expected = str(raw or ""), str(value or "")
        if op == "eq":
            hit = text == expected
        elif op == "ne":
            hit = text != expected
        elif op in {"in", "not_in"}:
            if not isinstance(value, list) or not value:
                raise ValueError("API row_scope list value is invalid")
            hit = text in {str(v) for v in value}
            if op == "not_in":
                hit = not hit
        elif op in {"contains", "starts_with"}:
            hit = isinstance(value, str) and bool(value) and (value in text if op == "contains" else text.startswith(value))
        elif op in {"is_null", "not_null"}:
            hit = raw is None or not text.strip()
            if op == "not_null":
                hit = not hit
        elif op in {"gt", "gte", "lt", "lte", "between"}:
            try:
                number = Decimal(str(raw))
                if op == "between":
                    if not isinstance(value, list) or len(value) != 2:
                        raise ValueError("API row_scope between value is invalid")
                    hit = Decimal(str(value[0])) <= number <= Decimal(str(value[1]))
                else:
                    target = Decimal(str(value))
                    hit = {"gt": number > target, "gte": number >= target, "lt": number < target, "lte": number <= target}[op]
            except (InvalidOperation, TypeError):
                hit = False
        else:
            raise ValueError(f"API row_scope operator is unsupported: {op}")
        hits.append(hit)
    return not (all(hits) if mode == "all" else any(hits)) if hits else True


class HttpApiSourceReader:
    def __init__(
        self,
        *,
        grant: SourceAccessGrant | None = None,
        access_ref: Mapping[str, Any] | None = None,
        grant_broker_url: str = "",
        service_token: str = "",
        transport: httpx.BaseTransport | None = None,
        read_context: Mapping[str, Any] | None = None,
        provider_adapter: ApiSourceProviderAdapter | None = None,
    ) -> None:
        self.grant = grant
        self.access_ref = dict(access_ref or {})
        self.grant_broker_url = str(grant_broker_url or "").rstrip("/")
        self.service_token = str(service_token or "")
        self.transport = transport
        self.read_context = dict(read_context or {})
        self.provider_adapter = provider_adapter
        self.page_observer = None
        self.candidate_cursor: dict[str, Any] = {}
        self.scan_digest: str = ""

    def configure_stage(self, last_key, page_observer):
        self.read_context["stage_positions"] = True
        self.read_context.pop("stage_position", None)
        if last_key and last_key.startswith("api-position:"):
            self.read_context["stage_position"] = json.loads(last_key[len("api-position:"):])
        self.page_observer = page_observer

    def _grant(self) -> SourceAccessGrant:
        if self.grant is not None:
            return self.grant
        connector_key = str(self.access_ref.get("connector_key") or "")
        provider_key = str(self.access_ref.get("provider_key") or "")
        provider_version = str(self.access_ref.get("provider_version") or "")
        resource_id = str(self.access_ref.get("remote_resource_id") or "")
        if not self.grant_broker_url or not self.service_token:
            raise ValueError("source access broker URL and service token are required")
        with httpx.Client(
            transport=self.transport,
            timeout=httpx.Timeout(
                connect=float(settings.API_SOURCE_CONNECT_TIMEOUT_SECONDS),
                read=float(settings.API_SOURCE_READ_TIMEOUT_SECONDS),
                write=float(settings.API_SOURCE_READ_TIMEOUT_SECONDS),
                pool=float(settings.API_SOURCE_CONNECT_TIMEOUT_SECONDS),
            ),
            follow_redirects=False,
            trust_env=False,
        ) as client:
            response = client.post(
                self.grant_broker_url,
                headers={"X-Data-Sync-Token": self.service_token},
                json=self.access_ref,
            )
            if response.status_code >= 400:
                try:
                    body = response.json()
                except ValueError:
                    body = None
                detail = (
                    body.get("detail") or body.get("message")
                    if isinstance(body, dict) else None
                ) or response.text or "未返回原因"
                raise ValueError(
                    f"主服务拒绝签发 API 源访问授权（HTTP {response.status_code}）："
                    f"{str(detail)[:800]}"
                )
            raise_for_bounded_response(response)
            payload = response.json()
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, dict):
            raise ValueError("source access broker returned an invalid grant")
        self.grant = SourceAccessGrant.from_payload(
            data,
            expected_connector=connector_key,
            expected_resource=resource_id,
            expected_provider=(
                provider_key
                or (connector_key.strip().lower() if connector_key.strip().lower() != "http_api" else "")
                or None
            ),
            # Provider 版本由主服务当前 binding 返回；冻结发布计划里的旧版本
            # 不应阻断同步。Provider key 与资源 ID 仍做精确校验。
            expected_provider_version=None,
        )
        return self.grant

    def iter_rows(
        self,
        *,
        project_id: int,
        datasource_id: int,
        table_name: str,
        storage: str = "api_source",
        after_row_index: int = -1,
        batch_size: int = 1_000,
        include_deleted: bool = False,
    ) -> Iterator[dict[str, Any]]:
        for key, actual in (("project_id", project_id), ("datasource_id", datasource_id)):
            expected = self.access_ref.get(key)
            if expected is not None and int(expected) != int(actual):
                raise ValueError(f"source scan {key} does not match the access binding")
        grant = self._grant()
        if str(table_name) != grant.resource_id:
            raise ValueError("source scan resource does not match the access grant")
        if grant.expires_at <= datetime.now(UTC):
            raise ValueError("source access grant has expired")
        adapter = self.provider_adapter or api_source_provider_adapters.create(grant.runtime_kind)
        if self.page_observer and grant.runtime_kind == "declarative_rest_json":
            adapter.page_progress = self.page_observer
        self.candidate_cursor = {}
        self.scan_digest = ""
        last_cursor = {}
        for item in adapter.iter_rows(
            grant=grant,
            after_row_index=after_row_index,
            batch_size=batch_size,
            read_context=self.read_context,
            transport=self.transport,
        ):
            if not _row_scope_keeps(item["data"], self.read_context.get("row_scope")):
                continue
            if isinstance(item.get("source_cursor"), Mapping):
                last_cursor = dict(item["source_cursor"])
            yield {
                "row_index": int(item["row_index"]),
                "data": dict(item["data"]),
                **{key: item[key] for key in ("row_key", "page_end") if key in item},
            }
        adapter_cursor = getattr(adapter, "candidate_cursor", None)
        self.candidate_cursor = dict(adapter_cursor) if isinstance(adapter_cursor, Mapping) and adapter_cursor else last_cursor
        self.scan_digest = str(getattr(adapter, "scan_digest", "") or "").strip()


__all__ = ["HttpApiSourceReader", "SourceAccessGrant"]
