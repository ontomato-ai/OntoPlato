"""Declarative REST/JSON API source adapter for the data-sync plane."""
from __future__ import annotations

import hashlib
import base64
import hmac
import json
import re
from itertools import chain as chain_pages
from datetime import UTC, datetime
import time
from typing import Any, Iterator, Mapping
from urllib.parse import urljoin, urlsplit, urlunsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx

from app.config import settings
from app.sources.providers.rest_pages import OrderedPages, PageContractError, ProviderReadError, fingerprint, pages
from app.sources.http_security import read_bounded_response

_MIN_DATETIME = datetime(1970, 1, 1, tzinfo=UTC)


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


def _canonical_param_name(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value or "").strip().lower())


def _matching_param_key(values: Mapping[str, Any], configured: Any, fallbacks: tuple[str, ...]) -> str:
    """Resolve an API parameter regardless of snake/camel-case convention.

    Provider forms commonly define ``pageSize`` while older pagination configs
    store ``page_size``.  Treating those as different keys injects a second,
    unused parameter and can make the reader believe the page is incomplete
    after the first response.
    """
    configured_text = str(configured or "").strip()
    if configured_text and configured_text in values:
        return configured_text
    target = _canonical_param_name(configured_text)
    for key in values:
        if target and _canonical_param_name(key) == target:
            return str(key)
    for fallback in fallbacks:
        if fallback in values:
            return fallback
    return configured_text or fallbacks[0]


def _set_pagination_param(
    values: dict[str, Any],
    configured: Any,
    fallbacks: tuple[str, ...],
    value: Any,
) -> None:
    values[_matching_param_key(values, configured, fallbacks)] = value


def _lookup(payload: Any, path: Any, default: Any = None) -> Any:
    if path in (None, ""):
        return payload
    paths = path if isinstance(path, (tuple, list)) else (path,)
    for candidate in paths:
        current = payload
        found = True
        for part in str(candidate or "").split("."):
            if not part:
                continue
            if isinstance(current, Mapping) and part in current:
                current = current[part]
            elif isinstance(current, list) and part.isdigit() and int(part) < len(current):
                current = current[int(part)]
            else:
                found = False
                break
        if found:
            return current
    return default


def _timezone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(str(name or "Asia/Shanghai"))
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"invalid generic REST source timezone: {name}") from exc


def _parse_timestamp(value: Any, *, source_timezone: str) -> datetime | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        parsed = value
    else:
        text = str(value).strip()
        try:
            parsed = datetime.fromisoformat(
                text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
            )
        except ValueError:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=_timezone(source_timezone))
    return parsed.astimezone(UTC)


def _utc_timestamp(value: Any, *, source_timezone: str) -> str | None:
    parsed = _parse_timestamp(value, source_timezone=source_timezone)
    if parsed is None:
        return None
    rendered = parsed.isoformat(timespec="microseconds").replace("+00:00", "Z")
    if "." in rendered:
        prefix, suffix = rendered.split("Z", 1)
        rendered = f"{prefix.rstrip('0').rstrip('.')}Z{suffix}"
    return rendered


def _pinned_url(base_url: str, resource_path: str, resolved_address: str) -> str:
    original = urljoin(str(base_url).rstrip("/") + "/", str(resource_path).lstrip("/"))
    parsed = urlsplit(original)
    rendered_address = f"[{resolved_address}]" if ":" in resolved_address else resolved_address
    netloc = rendered_address if parsed.port is None else f"{rendered_address}:{parsed.port}"
    return urlunsplit((parsed.scheme, netloc, parsed.path, parsed.query, parsed.fragment))


class GenericRestSourceAdapter:
    """Execute one provider-neutral REST collection from a short-lived grant."""

    def __init__(self) -> None:
        self.candidate_cursor: dict[str, Any] = {}
        self.scan_digest = ""
        self._secret_values: tuple[str, ...] = ()
        self._oauth_token = ""
        self._oauth_expires_at = 0.0

    def iter_rows(
        self,
        *,
        grant: Any,
        after_row_index: int,
        batch_size: int,
        read_context: Mapping[str, Any],
        transport: httpx.BaseTransport | None,
    ) -> Iterator[dict[str, Any]]:
        self.candidate_cursor = {}
        self.scan_digest = ""
        config = dict(getattr(grant, "provider_config", {}) or {})
        resource_path = str(config.get("resource_path") or config.get("path") or "").strip()
        if not resource_path:
            raise ValueError("generic REST API resource_path is required")
        method = str(config.get("method") or "GET").upper()
        if method not in {"GET", "POST", "PUT", "PATCH"}:
            raise ValueError("generic REST API method is not supported")
        if "record_path" in config:
            # An explicit empty path means the response itself is the record
            # list.  Only older grants without the key use compatibility
            # candidates for common envelope shapes.
            record_path = config.get("record_path")
        else:
            record_path = config.get("records_path") or (
                "data.items",
                "data.records",
                "items",
                "records",
                "data",
            )
        id_field = str(config.get("id_field") or "id")
        # 字段 ID → 行数据 key 候选（平台签发 grant 时带上）：API 的字段定义 ID
        # 与行数据 key 可能不一致（明道云 alias=biz_mtg_name），同步侧按同一规则
        # 把行 key 绑回字段 ID，保证发布读到的值与平台采样/映射一致。
        field_bindings = {
            str(field_id): [str(item) for item in candidates if str(item)]
            for field_id, candidates in dict(getattr(grant, "field_bindings", {}) or {}).items()
            if isinstance(candidates, (list, tuple))
        }
        updated_at_field = str(
            config.get("updated_at_field") or config.get("cursor_field") or ""
        )
        source_timezone = str(
            config.get("source_timezone")
            or getattr(grant, "source_timezone", None)
            or "Asia/Shanghai"
        )
        _timezone(source_timezone)
        pagination = _mapping(config.get("pagination"))
        if not pagination:
            pagination = _mapping(config.get("pagination_json"))
        pagination_mode = str(
            pagination.get("mode") or config.get("pagination_mode") or "none"
        ).strip().lower()
        if pagination_mode not in {"none", "page", "offset", "cursor"}:
            raise ValueError("generic REST API pagination mode is not supported")
        context = dict(read_context or {})
        incremental = (
            str(context.get("read_mode") or "").strip().lower() == "incremental"
            or bool(context.get("incremental"))
        )
        if incremental:
            if not updated_at_field:
                raise ValueError("incremental generic REST API source requires updated_at_field")
            if not str(context.get("upper_bound") or "").strip():
                raise ValueError("incremental API source scan requires a fixed upper bound")
        query = _mapping(config.get("query") or config.get("query_json"))
        body = _mapping(config.get("body") or config.get("body_json"))
        parameter_container = query if str(method or "").upper() == "GET" else body
        # Explicit templates can bind numbers in nested bodies and provider-specific parameters.
        bindings = set(re.findall(r"\{\{\s*(page|page_size|offset|cursor)\s*\}\}",
                                  json.dumps(parameter_container)))
        page_size_key = _matching_param_key(
            parameter_container,
            pagination.get("page_size_param"),
            ("page_size", "pageSize", "limit"),
        )
        configured_page_size = parameter_container.get(page_size_key)
        try:
            configured_page_size = int(configured_page_size)
        except (TypeError, ValueError):
            configured_page_size = 0
        page_size = max(1, min(configured_page_size or int(batch_size or 1), 1000))
        incremental_config = _mapping(
            config.get("incremental") or config.get("incremental_json")
        )
        configured_headers = _mapping(config.get("headers") or config.get("headers_json"))
        grant_headers = {
            str(key): value
            for key, value in dict(getattr(grant, "headers", {}) or {}).items()
            if str(key).lower() != "host"
        }
        headers = {**configured_headers, **grant_headers}
        auth = _mapping(config.get("auth"))
        self._secret_values = tuple(
            sorted({str(value) for value in [*headers.values(), *auth.values()] if value}, key=len, reverse=True)
        )
        request_headers = {**headers, "Host": grant.host_header}
        verification = _mapping(config.get("scan_pagination"))
        order = _mapping(verification.get("order"))
        saved = context.get("stage_position") or {}
        offer_order = bool(order and order["parameter"] not in parameter_container)
        if saved.get("ordered") is False:
            order = {}
        native_mode = "none" if config.get("async_job") else pagination_mode
        alternative_cursor = verification.get("cursor_alternative")
        choices = [(native_mode, order)]
        if offer_order and not saved:
            choices.append((native_mode, {}))
        if isinstance(alternative_cursor, dict):
            if pagination.get("total_path"):
                choices.append(("cursor", {}))
            else:
                choices.insert(0, ("cursor", {}))
        if saved:
            mode = saved.get("mode", native_mode)
            if mode != native_mode and not (mode == "cursor" and isinstance(alternative_cursor, dict)):
                raise ValueError("API 分页方式与断点不一致，请建立新的同步批次")
            choices = [(mode, order)]
        mode, order = choices[0]
        scope = fingerprint([getattr(grant, "resource_id", ""), grant.base_url, resource_path,
                             method, query, body, pagination, id_field, updated_at_field, field_bindings,
                             context.get("lower_bound"), context.get("upper_bound"), context.get("committed_cursor"),
                             context.get("read_mode"), context.get("row_scope"), verification, source_timezone])
        if context.get("stage_positions") and after_row_index >= 0 and not saved and order:
            raise ValueError("此旧版 API 断点缺少排序校验信息。请重新派发，以免按新顺序跳过来源记录。")
        if saved and (saved.get("scope") != scope or saved.get("index") != after_row_index):
            raise ValueError("API 来源或读取窗口与暂存断点不一致，请建立新的同步批次")
        # Verified ordered collections can seek to the last committed record and revalidate it.
        # Other collections replay and check the staged prefix before emitting another row.
        seek = saved if saved and saved.get("end_identity") is not None and not incremental and order and mode in {"page", "offset"} else None
        index = after_row_index if seek else 0
        chain = bytes(32)
        candidate = {}
        best = None
        position_checked = not saved
        ordered = OrderedPages() if incremental else None
        identity_runs = None
        progress = getattr(self, "page_progress", None)

        def output(row, stamp, index, position, page, end_identity):
            nonlocal chain, best, candidate, position_checked
            row_hash = fingerprint(row)
            if seek and index == after_row_index:
                if row_hash != saved["anchor"]:
                    raise ValueError("API 暂存断点的记录已移动或改变，请重新读取该范围")
                chain = bytes.fromhex(saved["digest"])
                candidate = dict(saved["watermark"])
                best = (_parse_timestamp(candidate.get("updated_at"), source_timezone=source_timezone) or _MIN_DATETIME,
                        candidate.get("record_id", ""))
                position_checked = True
                return None
            chain = hashlib.sha256(chain + bytes.fromhex(row_hash)).digest()
            rank = (_parse_timestamp(stamp.get("updated_at"), source_timezone=source_timezone) or _MIN_DATETIME,
                    stamp["record_id"])
            if best is None or (not updated_at_field or rank >= best):
                best, candidate = rank, stamp
            if index <= after_row_index:
                if saved and index == after_row_index:
                    if chain.hex() != saved["digest"]:
                        raise ValueError("API 已暂存的来源记录发生变化，无法从原断点继续")
                    position_checked = True
                return None
            item = {"row_index": index, "data": row, "source_cursor": stamp}
            if context.get("stage_positions"):
                key = {"scope": scope, "mode": mode, "ordered": bool(order), "index": index, "position": position, "digest": chain.hex(),
                       "watermark": candidate, "anchor": row_hash}
                if page:
                    key.update(size=page.size, total=page.total, end_identity=end_identity)
                item["row_key"] = "api-position:" + json.dumps(key, ensure_ascii=False, separators=(",", ":"))
            return item

        try:
            with httpx.Client(
                transport=transport,
                timeout=httpx.Timeout(
                    connect=float(config.get("connect_timeout") or settings.API_SOURCE_CONNECT_TIMEOUT_SECONDS),
                    read=float(config.get("read_timeout") or settings.API_SOURCE_READ_TIMEOUT_SECONDS),
                    write=float(config.get("read_timeout") or settings.API_SOURCE_READ_TIMEOUT_SECONDS),
                    pool=float(config.get("connect_timeout") or settings.API_SOURCE_CONNECT_TIMEOUT_SECONDS),
                ),
                follow_redirects=False,
                trust_env=False,
                headers=request_headers,
            ) as client:
                def fetch(page_number, offset, page_size, cursor):
                    runtime_values = {
                        "resource_id": str(getattr(grant, "resource_id", "")),
                        "page": page_number,
                        "page_size": page_size,
                        "offset": offset,
                        "cursor": cursor,
                        "lower_bound": context.get("lower_bound"),
                        "upper_bound": context.get("upper_bound"),
                    }
                    request_query = self._render_templates(dict(query), runtime_values)
                    request_body = self._render_templates(json.loads(json.dumps(body)), runtime_values)
                    rendered_path = self._render_templates(resource_path, runtime_values)
                    url = _pinned_url(grant.base_url, str(rendered_path), grant.resolved_address)
                    values = request_query if method == "GET" else request_body
                    if order:
                        values.setdefault(order["parameter"], order["value"])
                    if mode == "cursor" and native_mode != mode:
                        ordinal = alternative_cursor.get("ordinal_parameter")
                        if ordinal:
                            values.pop(ordinal, None)
                    if mode == "page" and "page" not in bindings:
                        _set_pagination_param(values, pagination.get("page_param"), ("page", "pageIndex"), page_number)
                    if mode == "offset" and "offset" not in bindings:
                        values[str(pagination.get("offset_param") or "offset")] = offset
                    if mode == "cursor" and "cursor" not in bindings and cursor is not None and cursor != "":
                        values[str(pagination.get("cursor_param") or "cursor")] = cursor
                    if "page_size" not in bindings and (mode in {"page", "offset"}
                            or mode == "cursor" and pagination.get("page_size_param")):
                        defaults = ("limit", "page_size", "pageSize") if mode == "offset" else ("page_size", "pageSize", "limit")
                        _set_pagination_param(values, pagination.get("page_size_param"), defaults, page_size)
                    if context.get("lower_bound") not in (None, ""):
                        parameter = incremental_config.get("lower_bound_param")
                        if parameter:
                            values[str(parameter)] = context["lower_bound"]
                    if context.get("upper_bound") not in (None, ""):
                        parameter = incremental_config.get("upper_bound_param")
                        if parameter:
                            values[str(parameter)] = context["upper_bound"]
                    dynamic_headers = self._auth_headers(
                        client,
                        auth=auth,
                        base_headers=request_headers,
                        grant=grant,
                        method=method,
                        url=url,
                        query=request_query,
                        body=request_body,
                    )
                    job = _mapping(config.get("async_job"))
                    if job:
                        return self._request_async_job(client, async_job=job, auth=auth, base_headers=request_headers,
                                                       grant=grant, resource_id=str(getattr(grant, "resource_id", "")),
                                                       sni_hostname=grant.sni_hostname)
                    return self._request_page(client, url, method=method, query=request_query, body=request_body,
                                              headers=dynamic_headers, sni_hostname=grant.sni_hostname)

                # A committed batch keeps its negotiated strategy. Alternatives are verified
                # only before emitting the first row, with the same resource, filters and window.
                for attempt, (mode, order) in enumerate(choices):
                    if attempt and progress:
                        progress(0, None, 1, "验证来源游标" if mode == "cursor" else "验证来源分页")
                    stream = pages(fetch, mode=mode, size=page_size, lookup=_lookup, record_path=record_path,
                                   pagination=pagination, identity=id_field, order=order,
                                   verify=verification.get("version") == 1,
                                   limit=max(1, settings.API_SOURCE_MAX_PAGES_PER_SCAN), resume=seek, progress=progress)
                    try:
                        first_page = next(stream)
                        break
                    except (PageContractError, ProviderReadError):
                        if attempt == len(choices) - 1:
                            raise
                if not incremental and not order and config.get("id_field") and verification and mode != "none":
                    identity_runs = OrderedPages()
                for page, end_identity in chain_pages((first_page,), stream):
                    changes = []
                    page_ids = []
                    for offset_in_page, raw_row in enumerate(page.rows):
                        position = page.start + offset_in_page
                        row = dict(raw_row)
                        if field_bindings:
                            used_row_keys: set[str] = set()
                            for field_id, candidates in field_bindings.items():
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
                                row[field_id] = row[matched_key]
                                used_row_keys.add(matched_key)
                        identity_value = row.get(id_field)
                        record_id = "" if identity_value is None else str(identity_value).strip()
                        if not record_id:
                            # 明道云等 API 的稳定记录 ID 是 `_id`，配置的 id_field 可能
                            # 只存在于字段定义里（不是行 key）；回退到常见系统 ID 字段，
                            # 避免增量游标退化成 row-N。
                            for candidate in ("_id", "id", "rowId", "rowid", "uuid"):
                                value = row.get(candidate)
                                if value not in (None, ""):
                                    record_id = str(value).strip()
                                    break
                        if identity_runs is not None and record_id:
                            page_ids.append((record_id,))
                        if incremental and not record_id:
                            raise ValueError("incremental generic REST API row is missing a stable record id")
                        record_id = record_id or f"row-{position}"
                        raw_updated = row.get(updated_at_field) if updated_at_field else None
                        stamp = {"updated_at": _utc_timestamp(raw_updated, source_timezone=source_timezone),
                                 "record_id": record_id}
                        if incremental:
                            current = _parse_timestamp(raw_updated, source_timezone=source_timezone)
                            if current is None:
                                raise ValueError(f"incremental generic REST API row is missing a valid {updated_at_field}")
                            if self._within_window(current=current, record_id=record_id, context=context,
                                                   source_timezone=source_timezone):
                                changes.append((current.isoformat(), record_id, position, row, stamp))
                        else:
                            item = output(row, stamp, index, position, page, end_identity)
                            index += 1
                            if item is not None:
                                if context.get("stage_positions") and offset_in_page + 1 == len(page.rows):
                                    item["page_end"] = True
                                yield item
                    if ordered is not None:
                        ordered.add(changes)
                    if identity_runs is not None:
                        identity_runs.add(page_ids)

            if ordered is not None:
                if progress:
                    progress(page.start + len(page.rows), page.total, page.number, "按更新时间和记录标识归并增量页")
                for _, _, position, row, stamp in ordered:
                    item = output(row, stamp, index, position, None, None)
                    index += 1
                    if item is not None:
                        yield item
            if identity_runs is not None:
                previous_key = None
                for (key,) in identity_runs:
                    if key == previous_key:
                        raise ValueError("API 全量扫描包含重复的记录标识，分页可能重叠。本次未提交同步游标。")
                    previous_key = key
            if not position_checked:
                raise ValueError("API 来源在已暂存断点之前结束，无法确认完整性")
            if not candidate and context.get("upper_bound"):
                candidate = {"updated_at": str(context["upper_bound"]), "record_id": ""}
            self.candidate_cursor = self._non_retreating_cursor(
                candidate, context.get("committed_cursor"), source_timezone=source_timezone)
            self.scan_digest = chain.hex() if index else hashlib.sha256(b"").hexdigest()
        finally:
            if identity_runs is not None:
                identity_runs.close()
            if ordered is not None:
                ordered.close()

    def _request_page(
        self,
        client: httpx.Client,
        url: str,
        *,
        method: str,
        query: Mapping[str, Any],
        body: Mapping[str, Any],
        headers: Mapping[str, Any] | None = None,
        form_body: Mapping[str, Any] | None = None,
        sni_hostname: str,
    ) -> Any:
        max_attempts = max(1, int(settings.API_SOURCE_MAX_RETRIES))
        for attempt in range(1, max_attempts + 1):
            try:
                with client.stream(
                    method,
                    url,
                    params=dict(query),
                    json=dict(body) if method != "GET" and form_body is None else None,
                    data=dict(form_body) if form_body is not None else None,
                    headers=dict(headers or {}),
                    extensions={"sni_hostname": sni_hostname},
                ) as response:
                    raw_content = read_bounded_response(response)
                    # iter_bytes() 已由 httpx 自动解压 gzip/deflate；重建 Response 时
                    # 必须去掉 Content-Encoding（否则 .json() 会再次解压，报
                    # "Error -3 while decompressing data: incorrect header check"）。
                    clean_headers = {
                        key: value
                        for key, value in response.headers.items()
                        if str(key).strip().lower() not in {"content-encoding", "content-length"}
                    }
                    response = httpx.Response(
                        response.status_code,
                        headers=clean_headers,
                        content=raw_content,
                        request=response.request,
                    )
                if response.is_redirect:
                    raise ValueError("API source redirects are not allowed")
                if response.status_code in {429, 500, 502, 503, 504} and attempt < max_attempts:
                    self._backoff(attempt)
                    continue
                try:
                    payload = response.json()
                except (ValueError, json.JSONDecodeError) as exc:
                    raise ValueError("generic REST API response is not valid JSON") from exc
                response.raise_for_status()
                if isinstance(payload, Mapping) and payload.get("success") is False:
                    message = payload.get("message") or payload.get("error_msg") or payload.get("error") or "来源返回失败"
                    code = payload.get("error_code", payload.get("code"))
                    raise ProviderReadError(self._redact_error(f"{message}（{code}）" if code is not None else message))
                return payload
            except httpx.HTTPStatusError as exc:
                status_code = getattr(exc.response, "status_code", None)
                if status_code in {429, 500, 502, 503, 504} and attempt < max_attempts:
                    self._backoff(attempt)
                    continue
                if status_code in {400, 416, 422}:
                    reason = payload.get("error_msg") or payload.get("message") if isinstance(payload, Mapping) else None
                    detail = reason[:250] if isinstance(reason, str) and reason else "来源拒绝了读取参数"
                    raise ProviderReadError(self._redact_error(f"HTTP {status_code}：{detail}")) from exc
                raise ValueError(self._redact_error(exc)) from exc
            except httpx.HTTPError as exc:
                if attempt < max_attempts:
                    self._backoff(attempt)
                    continue
                raise ValueError(self._redact_error(exc)) from exc
        raise ValueError("API source request exhausted retries")

    def _auth_headers(
        self,
        client: httpx.Client,
        *,
        auth: Mapping[str, Any],
        base_headers: Mapping[str, Any],
        grant: Any,
        method: str,
        url: str,
        query: Mapping[str, Any],
        body: Mapping[str, Any],
    ) -> dict[str, Any]:
        headers = dict(base_headers or {})
        auth_type = str(auth.get("type") or "none").strip().lower()
        if auth_type == "basic":
            username = str(auth.get("username") or "")
            password = str(auth.get("password") or "")
            if not username or not password:
                raise ValueError("Basic Auth 缺少用户名或密码")
            headers["Authorization"] = "Basic " + base64.b64encode(f"{username}:{password}".encode()).decode()
        elif auth_type == "bearer" and auth.get("token"):
            token = str(auth.get("token"))
            headers["Authorization"] = token if token.lower().startswith("bearer ") else f"Bearer {token}"
        elif auth_type == "api_key":
            name = str(auth.get("header") or auth.get("header_name") or "X-API-Key")
            value = str(auth.get("value") or auth.get("api_key") or "")
            if not value:
                raise ValueError("API Key 认证缺少密钥值")
            headers[name] = value
        elif auth_type == "oauth2_client_credentials":
            token = self._oauth_client_token(client, auth=auth, grant=grant, base_headers=base_headers)
            headers["Authorization"] = f"Bearer {token}"
        elif auth_type == "hmac":
            algorithm = str(auth.get("algorithm") or "sha256").lower()
            digest = {"sha1": hashlib.sha1, "sha256": hashlib.sha256, "sha512": hashlib.sha512}.get(algorithm)
            secret = str(auth.get("secret") or "")
            if digest is None or not secret:
                raise ValueError("HMAC 认证配置无效")
            timestamp = str(int(time.time()))
            parsed = urlsplit(url)
            query_text = "&".join(f"{key}={query[key]}" for key in sorted(query) if query[key] not in (None, ""))
            body_text = json.dumps(dict(body or {}), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            canonical = f"{method.upper()}\n{parsed.path}\n{query_text}\n{timestamp}\n{body_text}"
            headers[str(auth.get("timestamp_header") or "X-Timestamp")] = timestamp
            headers[str(auth.get("signature_header") or "X-Signature")] = hmac.new(secret.encode(), canonical.encode(), digest).hexdigest()
        elif auth_type == "signature":
            # 2026-10-20 真机（项目 599 / 明道云 HAP）：控制面 provider 用
            # ``auth.type=signature, mode=static``，签名/Appkey 已由连接参数模板
            # 渲染进请求头（HAP-Sign / HAP-Appkey）。同步侧只需沿用这些静态头，
            # 不能因为没有"运行时签名计算"就报「认证方式不受支持」。
            mode = str(auth.get("mode") or "static").strip().lower()
            if mode not in {"static", ""}:
                raise ValueError(f"API 签名方式不受支持: signature/{mode}（当前仅支持 static 静态签名头）")
        elif auth_type not in {"", "none"}:
            raise ValueError(f"API 认证方式不受支持: {auth_type}")
        return headers

    def _oauth_client_token(
        self,
        client: httpx.Client,
        *,
        auth: Mapping[str, Any],
        grant: Any,
        base_headers: Mapping[str, Any],
    ) -> str:
        now = time.time()
        if self._oauth_token and self._oauth_expires_at > now + 30:
            return self._oauth_token
        token_path = str(auth.get("token_path") or "").strip()
        client_id = str(auth.get("client_id") or "")
        client_secret = str(auth.get("client_secret") or "")
        if not token_path or not client_id or not client_secret:
            raise ValueError("OAuth2 Client Credentials 配置无效")
        url = _pinned_url(grant.base_url, token_path, grant.resolved_address)
        form_body = {"grant_type": "client_credentials", "client_id": client_id, "client_secret": client_secret}
        if auth.get("scope"):
            form_body["scope"] = str(auth["scope"])
        payload = self._request_page(
            client,
            url,
            method="POST",
            query={},
            body={},
            form_body=form_body,
            headers={**dict(base_headers), "Content-Type": "application/x-www-form-urlencoded"},
            sni_hostname=grant.sni_hostname,
        )
        token = _lookup(payload, str(auth.get("token_path_field") or "access_token"))
        if token in (None, ""):
            raise ValueError("OAuth2 Token 响应缺少 access_token")
        try:
            expires_in = max(60, int(_lookup(payload, str(auth.get("expires_in_field") or "expires_in"), 300)))
        except (TypeError, ValueError):
            expires_in = 300
        self._oauth_token = str(token)
        self._oauth_expires_at = now + expires_in
        return self._oauth_token

    def _request_async_job(
        self,
        client: httpx.Client,
        *,
        async_job: Mapping[str, Any],
        auth: Mapping[str, Any],
        base_headers: Mapping[str, Any],
        grant: Any,
        resource_id: str,
        sni_hostname: str,
    ) -> Any:
        if async_job.get("read_only_submit") is not True:
            raise ValueError("异步 API 任务必须明确声明 read_only_submit=true")
        submit = _mapping(async_job.get("submit"))
        poll = _mapping(async_job.get("poll"))
        if str(poll.get("method") or "GET").upper() != "GET":
            raise ValueError("异步 API 轮询只允许 GET")
        submit_path = str(submit.get("path") or "").strip()
        poll_path = str(poll.get("path") or "").strip()
        if not submit_path or not poll_path:
            raise ValueError("异步 API 任务缺少 submit.path 或 poll.path")
        values = {"resource_id": resource_id}
        submit_url = _pinned_url(grant.base_url, self._render_templates(submit_path, values), grant.resolved_address)
        submit_body = self._render_templates(json.loads(json.dumps(_mapping(submit.get("body")))), values)
        submit_headers = self._auth_headers(
            client, auth=auth, base_headers=base_headers, grant=grant,
            method=str(submit.get("method") or "POST").upper(), url=submit_url,
            query=_mapping(submit.get("query")), body=submit_body,
        )
        payload = self._request_page(
            client, submit_url,
            method=str(submit.get("method") or "POST").upper(),
            query=_mapping(submit.get("query")), body=submit_body,
            headers=submit_headers, sni_hostname=sni_hostname,
        )
        job_id = _lookup(payload, async_job.get("job_id_path") or "job_id")
        if job_id in (None, ""):
            raise ValueError("异步 API 提交响应缺少任务 ID")
        success_statuses = {str(item).lower() for item in async_job.get("success_statuses") or ["completed", "success"]}
        failure_statuses = {str(item).lower() for item in async_job.get("failure_statuses") or ["failed", "error"]}
        for attempt in range(max(1, min(int(async_job.get("max_attempts") or 30), 300))):
            if attempt:
                time.sleep(max(0.0, min(float(async_job.get("poll_interval_seconds") or 1), 60.0)))
            poll_url = _pinned_url(grant.base_url, self._render_templates(poll_path, {**values, "job_id": str(job_id)}), grant.resolved_address)
            poll_headers = self._auth_headers(
                client, auth=auth, base_headers=base_headers, grant=grant,
                method="GET", url=poll_url, query=_mapping(poll.get("query")), body={},
            )
            poll_payload = self._request_page(
                client, poll_url, method="GET", query=_mapping(poll.get("query")), body={},
                headers=poll_headers, sni_hostname=sni_hostname,
            )
            status = str(_lookup(poll_payload, async_job.get("status_path") or "status") or "").lower()
            if status in failure_statuses:
                raise ValueError(f"异步 API 任务失败: {status}")
            if status in success_statuses:
                return poll_payload
        raise ValueError("异步 API 任务轮询超过最大次数")

    @staticmethod
    def _backoff(attempt: int) -> None:
        delay = max(0.0, float(settings.API_SOURCE_RETRY_BACKOFF_SECONDS)) * (2 ** (attempt - 1))
        if delay:
            time.sleep(delay)

    @staticmethod
    def _render_templates(value: Any, values: Mapping[str, Any]) -> Any:
        pattern = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_.]*)\s*\}\}")
        if isinstance(value, Mapping):
            return {
                str(key): GenericRestSourceAdapter._render_templates(item, values)
                for key, item in value.items()
            }
        if isinstance(value, list):
            return [GenericRestSourceAdapter._render_templates(item, values) for item in value]
        if not isinstance(value, str):
            return value
        matches = list(pattern.finditer(value))
        if len(matches) == 1 and matches[0].span() == (0, len(value)):
            key = matches[0].group(1)
            return value if key not in values else values[key]
        rendered = value
        for match in reversed(matches):
            key = match.group(1)
            if key in values and values[key] is not None:
                rendered = rendered[:match.start()] + str(values[key]) + rendered[match.end():]
        return rendered

    def _redact_error(self, value: Any) -> str:
        rendered = str(value)
        for secret in self._secret_values:
            rendered = rendered.replace(secret, "***")
        return rendered

    @staticmethod
    def _within_window(
        *,
        current: datetime | None,
        record_id: str,
        context: Mapping[str, Any],
        source_timezone: str,
    ) -> bool:
        if not context:
            return True
        if current is None:
            return not any(
                context.get(key)
                for key in ("lower_bound", "upper_bound", "committed_cursor")
            )
        lower = _parse_timestamp(context.get("lower_bound"), source_timezone=source_timezone)
        upper = _parse_timestamp(context.get("upper_bound"), source_timezone=source_timezone)
        if lower is not None and current < lower:
            return False
        if upper is not None and current > upper:
            return False
        committed = context.get("committed_cursor")
        if isinstance(committed, Mapping):
            committed_at = _parse_timestamp(
                committed.get("updated_at"), source_timezone=source_timezone
            )
            if committed_at is not None and (current, record_id) <= (
                committed_at,
                str(committed.get("record_id") or ""),
            ):
                return False
        return True

    @staticmethod
    def _non_retreating_cursor(
        candidate: Mapping[str, Any],
        committed: Any,
        *,
        source_timezone: str,
    ) -> dict[str, Any]:
        result = dict(candidate or {})
        if not isinstance(committed, Mapping):
            return result
        candidate_at = _parse_timestamp(result.get("updated_at"), source_timezone=source_timezone)
        committed_at = _parse_timestamp(committed.get("updated_at"), source_timezone=source_timezone)
        if committed_at is None:
            return result
        candidate_pair = (candidate_at, str(result.get("record_id") or "")) if candidate_at else None
        committed_pair = (committed_at, str(committed.get("record_id") or ""))
        if candidate_pair is None or candidate_pair < committed_pair:
            result["updated_at"] = _utc_timestamp(
                committed.get("updated_at"), source_timezone=source_timezone
            ) or str(committed.get("updated_at") or "")
            result["record_id"] = committed_pair[1]
        return result


__all__ = ["GenericRestSourceAdapter"]
