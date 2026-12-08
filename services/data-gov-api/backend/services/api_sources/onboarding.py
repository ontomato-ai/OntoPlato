"""项目级 API 接入草稿、受控探测与正式登记。"""
from __future__ import annotations

import copy
import json
import io
import re
import shlex
from typing import Any, Mapping
from urllib.parse import urlencode, urlsplit, urlunsplit

import yaml
import httpx
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from .definitions import compile_provider_runtime_config
from .definitions import (
    definition_snapshot,
    infer_secret_fields,
    normalize_capabilities,
    normalize_form_schema,
    normalize_provider_key,
    normalize_runtime_spec,
)
from .identity import API_SOURCE_TYPE
from .security import OutboundSecurityPolicy, resolve_host_addresses
from app.models import DataSource, TableSchema
from app.models.api_source_sync import (
    ApiProviderDefinition,
    ApiSourceOnboardingDraft,
    ApiSourceResourceBinding,
)
from app.time_utils import utc_now
from services.datasource_secret_service import DataSourceSecretService
from services.datasource_secrets import split_secret_config


ONBOARDING_STATUSES = frozenset({
    "draft",
    "probing",
    "ready_for_review",
    "committed",
    "cancelled",
})
ONBOARDING_TTL = timedelta(hours=24)
_SENSITIVE_KEY = re.compile(
    r"(?:api[_-]?key|apikey|authorization|client[_-]?secret|credential|password|secret|signature|sign|token|private[_-]?key)",
    re.IGNORECASE,
)
_TEMPLATE = re.compile(r"\{\{\s*[A-Za-z_][A-Za-z0-9_.]*\s*\}\}")
_SENSITIVE_TEXT = re.compile(
    r"(?i)(\b(?:authorization|token|api[_-]?key|appkey|sign(?:ature)?|password|secret)\b\s*[:=]\s*(?:bearer\s+|basic\s+)?)([^\s,;\"'`<>]+)"
)


def _is_sensitive_key(value: Any) -> bool:
    return bool(_SENSITIVE_KEY.search(str(value or "")))


def _redact_text(value: str) -> str:
    return _SENSITIVE_TEXT.sub(r"\1{{redacted_secret}}", value)


def _redact(value: Any, *, key: Any = None) -> Any:
    if _is_sensitive_key(key):
        if isinstance(value, str) and _TEMPLATE.fullmatch(value.strip()):
            return value
        return "{{redacted_secret}}"
    if isinstance(value, str) and str(key or "").lower() in {"content", "document_content", "text"}:
        return _redact_text(value)
    if isinstance(value, Mapping):
        return {
            str(child_key): _redact(child_value, key=child_key)
            for child_key, child_value in value.items()
        }
    if isinstance(value, list):
        return [_redact(item, key=key) for item in value]
    if isinstance(value, tuple):
        return [_redact(item, key=key) for item in value]
    return value


def normalize_onboarding_draft(value: Mapping[str, Any] | None) -> dict[str, Any]:
    """Normalize a draft without allowing inline credentials to survive."""

    raw = dict(value or {})
    project_id = raw.get("project_id")
    try:
        project_id = int(project_id)
    except (TypeError, ValueError) as exc:
        raise ValueError("API 接入草稿必须绑定项目") from exc
    if project_id <= 0:
        raise ValueError("API 接入草稿必须绑定项目")
    label = str(raw.get("label") or "").strip()
    if not label:
        raise ValueError("API 接入草稿必须包含名称")
    if len(label) > 200:
        raise ValueError("API 接入草稿名称不能超过 200 个字符")
    status = str(raw.get("status") or "draft").strip().lower()
    if status not in ONBOARDING_STATUSES:
        raise ValueError(f"API 接入草稿状态不受支持: {status}")
    candidate_spec = raw.get("candidate_spec")
    if candidate_spec is None:
        candidate_spec = {}
    if not isinstance(candidate_spec, Mapping):
        raise ValueError("API 接入草稿 candidate_spec 必须是 JSON 对象")
    try:
        if len(json.dumps(candidate_spec, ensure_ascii=False)) > 1_000_000:
            raise ValueError("API 接入候选配置不能超过 1 MB")
        if len(json.dumps(raw.get("source_materials") or {}, ensure_ascii=False)) > 2_000_000:
            raise ValueError("API 接口文档材料不能超过 2 MB")
    except TypeError as exc:
        raise ValueError("API 接入草稿必须是可序列化 JSON") from exc
    normalized = {
        **raw,
        "project_id": project_id,
        "label": label,
        "status": status,
        "candidate_spec": _redact(candidate_spec),
        "source_materials": _redact(raw.get("source_materials") or {}),
        "evidence": _redact(raw.get("evidence") or {}),
        "probe_summary": _redact(raw.get("probe_summary") or {}),
    }
    for secret_key in ("credential_values", "password", "token", "secret", "api_key"):
        normalized.pop(secret_key, None)
    return normalized


def extract_api_document_text(value: str | bytes, *, source_name: str = "") -> str:
    """Decode text, PDF, or DOCX contract material into bounded plain text."""

    if isinstance(value, str):
        return value
    raw = bytes(value or b"")
    suffix = str(source_name or "").lower().rsplit(".", 1)[-1] if "." in str(source_name or "") else ""
    if suffix == "pdf" or raw.startswith(b"%PDF"):
        try:
            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(raw))
            return "\n".join(str(page.extract_text() or "") for page in reader.pages[:100])
        except Exception as exc:
            raise ValueError("PDF 接口文档无法提取文本") from exc
    if suffix == "docx" or raw[:2] == b"PK":
        try:
            from docx import Document

            document = Document(io.BytesIO(raw))
            # 用 python-docx 而非手写 zipfile+ElementTree：前者正确解析段落/超链接/
            # 制表符/换行，且不会把修订痕迹或 field code 的 XML 标签带进正文。
            # 段落与表格都要提取——接口文档常把「端点/参数/认证」写在表格里，
            # 只抽段落会丢掉表格内容；表格按 TSV 行渲染，保留行列关联供后续
            # 行级解析（_parse_text_material）与模型识别端点。
            lines: list[str] = []
            for paragraph in document.paragraphs:
                text = str(paragraph.text or "").strip()
                if text:
                    lines.append(text)
            for table in document.tables:
                for row in table.rows:
                    cells = [
                        str(cell.text or "").replace("\n", " ").strip()
                        for cell in row.cells
                    ]
                    if any(cells):
                        lines.append("| " + " | ".join(cells) + " |")
            text = "\n".join(lines)
            if not text.strip():
                return " ".join(
                    str(paragraph.text or "").strip()
                    for paragraph in document.paragraphs
                    if str(paragraph.text or "").strip()
                )
            return text
        except Exception as exc:
            raise ValueError("Word 接口文档无法提取文本") from exc
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("gb18030", errors="replace")


def _load_contract_material(value: str | bytes | Mapping[str, Any], *, source_name: str = "") -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    text = extract_api_document_text(value, source_name=source_name)
    if not text.strip():
        raise ValueError("接口文档内容不能为空")
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        try:
            parsed = yaml.safe_load(text)
        except yaml.YAMLError as exc:
            raise ValueError("接口文档不是有效的 JSON 或 YAML") from exc
    if not isinstance(parsed, Mapping):
        raise ValueError("接口文档根节点必须是 JSON/YAML 对象")
    return dict(parsed)


def _safe_url_path(value: Any) -> tuple[str, str]:
    raw = str(value or "").strip()
    parsed = urlsplit(raw)
    if parsed.scheme and parsed.netloc:
        return f"{parsed.scheme}://{parsed.netloc}", parsed.path or "/"
    if raw.startswith("/"):
        return "", raw.split("?", 1)[0] or "/"
    return "", raw


def _parse_postman_collection(document: Mapping[str, Any], *, source_name: str) -> dict[str, Any]:
    variables = {
        str(item.get("key")): str(item.get("value") or "")
        for item in document.get("variable") or []
        if isinstance(item, Mapping) and item.get("key")
    }
    base_urls: list[str] = []
    operations: list[dict[str, Any]] = []

    def walk(items: Any) -> None:
        if not isinstance(items, list):
            return
        for item in items:
            if not isinstance(item, Mapping):
                continue
            request = item.get("request")
            if isinstance(request, Mapping):
                method = str(request.get("method") or "GET").upper()
                url_value = request.get("url")
                if isinstance(url_value, Mapping):
                    raw_url = url_value.get("raw") or ""
                    if not raw_url and url_value.get("host"):
                        host = url_value.get("host")
                        host = host if isinstance(host, list) else [host]
                        path = url_value.get("path") or []
                        path = path if isinstance(path, list) else [path]
                        raw_url = "https://" + ".".join(map(str, host)) + "/" + "/".join(map(str, path))
                else:
                    raw_url = str(url_value or "")
                for key, value in variables.items():
                    raw_url = raw_url.replace("{{" + key + "}}", value)
                base_url, path = _safe_url_path(raw_url)
                if base_url:
                    base_urls.append(base_url)
                headers = [
                    str(header.get("key"))
                    for header in (request.get("header") or [])
                    if isinstance(header, Mapping) and header.get("key")
                ]
                operations.append({
                    "method": method,
                    "path": path,
                    "operation_id": str(item.get("name") or "").strip(),
                    "headers": sorted(set(headers)),
                    "read_only_candidate": method in {"GET", "HEAD"},
                })
            walk(item.get("item"))

    walk(document.get("item"))
    return {
        "format": "postman",
        "source_name": str(source_name or "").strip(),
        "base_urls": list(dict.fromkeys(base_urls)),
        "auth_schemes": [],
        "operations": operations[:200],
        "operation_count": len(operations),
    }


def _parse_curl_command(command: str) -> dict[str, Any] | None:
    try:
        tokens = shlex.split(command, posix=True)
    except ValueError:
        return None
    if not tokens or tokens[0].lower() not in {"curl", "curl.exe"}:
        return None
    method = "GET"
    headers: list[str] = []
    url = ""
    index = 1
    while index < len(tokens):
        token = tokens[index]
        if token in {"-X", "--request"} and index + 1 < len(tokens):
            method = str(tokens[index + 1]).upper()
            index += 2
            continue
        if token in {"-H", "--header"} and index + 1 < len(tokens):
            header = str(tokens[index + 1])
            headers.append(header.split(":", 1)[0].strip())
            index += 2
            continue
        if token in {"-u", "--user", "--user-agent"} and index + 1 < len(tokens):
            if token != "--user-agent":
                headers.append("Authorization")
            index += 2
            continue
        if token in {"-d", "--data", "--data-raw", "--data-binary", "--json"}:
            if method == "GET":
                method = "POST"
            index += 2
            continue
        if token == "--get":
            method = "GET"
            index += 1
            continue
        if not token.startswith("-") and not url:
            url = token
        index += 1
    if not url:
        return None
    base_url, path = _safe_url_path(url)
    return {
        "method": method,
        "path": path,
        "operation_id": "curl_request",
        "headers": sorted(set(item for item in headers if item)),
        "read_only_candidate": method in {"GET", "HEAD"},
        "base_url": base_url,
    }


def _parse_text_material(text: str, *, source_name: str) -> dict[str, Any]:
    commands = []
    commands.extend(re.findall(r"(?im)^\s*(curl(?:\.exe)?\s+.+)$", text))
    operations = [item for item in (_parse_curl_command(command) for command in commands) if item]
    if not operations:
        for match in re.finditer(r"(?im)^\s*(GET|POST|PUT|PATCH|DELETE|HEAD)\s+([^\s`]+)", text):
            method, path = match.groups()
            operations.append({
                "method": method.upper(),
                "path": path,
                "operation_id": "document_endpoint",
                "headers": [],
                "read_only_candidate": method.upper() in {"GET", "HEAD"},
            })
    urls = re.findall(r"https://[^\s\"'<>]+", text)
    base_urls = []
    for url in urls:
        base_url, _ = _safe_url_path(url)
        if base_url:
            base_urls.append(base_url)
    headers = sorted(set(
        match.group(1)
        for match in re.finditer(r"(?im)^\s*([A-Za-z0-9-]+)\s*:\s*(?:Bearer|Basic|\{\{|<|\*{2,})", text)
    ))
    for operation in operations:
        if operation.get("headers"):
            headers.extend(operation["headers"])
    return {
        "format": "text",
        "source_name": str(source_name or "").strip(),
        "base_urls": list(dict.fromkeys(base_urls + [item.get("base_url") for item in operations if item.get("base_url")])),
        "auth_schemes": [{"name": name, "type": "api_key" if "key" in name.lower() else "http"} for name in sorted(set(headers))],
        "operations": [
            {key: value for key, value in item.items() if key != "base_url"}
            for item in operations[:200]
        ],
        "operation_count": len(operations),
        "evidence": {"text_excerpt": _redact_text(text[:4000])},
    }


def parse_api_contract_material(
    value: str | bytes | Mapping[str, Any],
    *,
    source_name: str = "",
) -> dict[str, Any]:
    """Extract bounded API evidence from an OpenAPI/Swagger document."""

    source_suffix = str(source_name or "").lower()
    if isinstance(value, str) and re.search(r"(?im)^\s*curl(?:\.exe)?\s+", value):
        return _parse_text_material(value, source_name=source_name) | {"format": "curl"}
    try:
        document = _load_contract_material(value, source_name=source_name)
    except ValueError:
        text = extract_api_document_text(value, source_name=source_name)
        return _parse_text_material(text, source_name=source_name)
    if not (document.get("openapi") or document.get("swagger")):
        if isinstance(document.get("info"), Mapping) and isinstance(document.get("item"), list):
            return _parse_postman_collection(document, source_name=source_name)
        text = extract_api_document_text(value, source_name=source_name)
        return _parse_text_material(text, source_name=source_name)
    servers = document.get("servers")
    base_urls: list[str] = []
    if isinstance(servers, list):
        for server in servers:
            if isinstance(server, Mapping) and str(server.get("url") or "").strip():
                base_urls.append(str(server["url"]).strip())
    if not base_urls and document.get("host"):
        scheme = str((document.get("schemes") or ["https"])[0] or "https")
        base_urls = [f"{scheme}://{document['host']}{document.get('basePath') or ''}"]
    schemes = document.get("components", {}).get("securitySchemes", {})
    if not isinstance(schemes, Mapping):
        schemes = document.get("securityDefinitions", {})
    auth_schemes: list[dict[str, Any]] = []
    for name, raw in schemes.items() if isinstance(schemes, Mapping) else []:
        if not isinstance(raw, Mapping):
            continue
        auth_schemes.append({
            key: raw[key]
            for key in ("name", "type", "scheme", "in", "flows")
            if key in raw
        } | {"name": str(name)})
    operations: list[dict[str, Any]] = []
    paths = document.get("paths")
    if isinstance(paths, Mapping):
        for path, path_item in paths.items():
            if not isinstance(path_item, Mapping):
                continue
            for method, operation in path_item.items():
                method_upper = str(method or "").upper()
                if method_upper not in {"GET", "HEAD"} or not isinstance(operation, Mapping):
                    continue
                operations.append({
                    "method": method_upper,
                    "path": str(path),
                    "operation_id": str(operation.get("operationId") or "").strip(),
                    "read_only_candidate": True,
                })
    operations.sort(key=lambda item: (item["path"], item["method"], item["operation_id"]))
    return {
        "format": "openapi",
        "source_name": str(source_name or "").strip(),
        "version": str(document.get("openapi") or document.get("swagger") or ""),
        "base_urls": list(dict.fromkeys(base_urls)),
        "auth_schemes": auth_schemes,
        "operations": operations[:200],
        "operation_count": len(operations),
    }


async def fetch_api_contract_url(
    url: str,
    *,
    allowed_hosts: set[str] | None = None,
    address_resolver: Any | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    max_response_bytes: int = 5 * 1024 * 1024,
) -> dict[str, Any]:
    """Fetch a contract document through the same outbound security boundary."""

    parsed = urlsplit(str(url or ""))
    host = str(parsed.hostname or "").lower().rstrip(".")
    if parsed.scheme.lower() != "https" or not host:
        raise ValueError("接口文档地址必须使用 HTTPS")
    configured = {
        str(item).strip().lower().rstrip(".")
        for item in (allowed_hosts or set())
        if str(item or "").strip()
    }
    if not configured:
        from app.config import settings

        configured = {
            item.strip().lower().rstrip(".")
            for item in str(getattr(settings, "API_SOURCE_ALLOWED_HOSTS", "") or "").split(",")
            if item.strip()
        }
    if not configured:
        # The document host is the user-provided scope. Exact-host allowlisting
        # still goes through DNS/global-address validation; private hosts remain
        # rejected unless the platform explicitly allows them.
        configured = {host}
    policy = OutboundSecurityPolicy(
        allowed_hosts=configured,
        address_resolver=address_resolver or resolve_host_addresses,
    )
    # 同 host 的 HTTPS 重定向（如补尾斜杠）逐跳重新过安全校验后跟随；跨域/降级一律拒绝。
    current_url = str(url)
    response = None
    for _ in range(4):
        prepared = policy.prepare_request(current_url)
        async with httpx.AsyncClient(
            transport=transport,
            timeout=30,
            follow_redirects=False,
            trust_env=False,
        ) as client:
            response = await client.get(
                prepared.url,
                headers={"Host": prepared.host_header},
                extensions={"sni_hostname": prepared.sni_hostname},
            )
        if not response.is_redirect:
            break
        location = str(response.headers.get("location") or "").strip()
        if not location:
            raise ValueError("接口文档地址重定向缺少目标")
        redirect_parsed = urlsplit(location)
        if not redirect_parsed.scheme:
            location = urlunsplit((parsed.scheme, parsed.netloc, location, "", ""))
            redirect_parsed = urlsplit(location)
        if str(redirect_parsed.hostname or "").lower().rstrip(".") != host:
            raise ValueError("接口文档地址不允许跨域重定向")
        current_url = location
    else:
        raise ValueError("接口文档地址重定向次数过多")
    if response is None or response.status_code >= 400:
        raise ValueError(f"接口文档读取失败: HTTP {response.status_code if response is not None else '无响应'}")
    if len(response.content) > max_response_bytes:
        raise ValueError("接口文档超过大小限制")
    return parse_api_contract_material(response.content, source_name=parsed.path or "contract")


async def start_oauth_authorization(
    db: AsyncSession,
    row: ApiSourceOnboardingDraft,
    *,
    authorize_url: str,
    token_url: str,
    client_id: str,
    scope: str = "",
    redirect_uri: str,
    code_challenge: str | None = None,
    code_challenge_method: str = "S256",
    code_verifier: str | None = None,
) -> dict[str, Any]:
    """Create a one-time state and return a browser authorization URL."""

    for label, value in (("authorize_url", authorize_url), ("token_url", token_url), ("redirect_uri", redirect_uri)):
        parsed = urlsplit(str(value or ""))
        if parsed.scheme.lower() != "https" or not parsed.hostname:
            raise ValueError(f"OAuth {label} 必须使用 HTTPS")
    if not str(client_id or "").strip():
        raise ValueError("OAuth client_id 不能为空")
    state = f"oauth_{uuid4().hex}"
    row.oauth_state = state
    row.oauth_config = {
        "authorize_url": str(authorize_url).strip(),
        "token_url": str(token_url).strip(),
        "client_id": str(client_id).strip(),
        "scope": str(scope or "").strip(),
        "redirect_uri": str(redirect_uri).strip(),
        **({
            "code_challenge": str(code_challenge).strip(),
            "code_challenge_method": code_challenge_method,
            **({"code_verifier": str(code_verifier).strip()} if code_verifier else {}),
        } if code_challenge else {}),
    }
    row.status = "probing"
    await db.flush()
    query = {
        "response_type": "code",
        "client_id": str(client_id).strip(),
        "redirect_uri": str(redirect_uri).strip(),
        "state": state,
    }
    if str(scope or "").strip():
        query["scope"] = str(scope).strip()
    if code_challenge:
        query.update({"code_challenge": str(code_challenge).strip(), "code_challenge_method": code_challenge_method})
    parsed = urlsplit(str(authorize_url).strip())
    authorization_url = urlunsplit((parsed.scheme, parsed.netloc, parsed.path, urlencode(query), parsed.fragment))
    return {"authorization_url": authorization_url, "state": state, "draft_id": row.draft_id}


async def complete_oauth_authorization(
    db: AsyncSession,
    *,
    state: str,
    code: str,
    transport: httpx.AsyncBaseTransport | None = None,
    address_resolver: Any | None = None,
    created_by: int,
) -> dict[str, Any]:
    if not str(code or "").strip():
        raise ValueError("OAuth callback 缺少授权 code")
    row = await db.scalar(select(ApiSourceOnboardingDraft).where(ApiSourceOnboardingDraft.oauth_state == str(state)).with_for_update())
    if row is None:
        raise LookupError("OAuth state 不存在或已失效")
    oauth = dict(row.oauth_config or {})
    token_url = str(oauth.get("token_url") or "").strip()
    parsed = urlsplit(token_url)
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        raise ValueError("OAuth token_url 必须使用 HTTPS")
    credentials = await resolve_onboarding_credentials(db, row)
    client_secret = str(credentials.get("client_secret") or "").strip()
    if not client_secret:
        raise ValueError("OAuth 授权缺少 client_secret")
    policy = OutboundSecurityPolicy(
        allowed_hosts={str(parsed.hostname).lower().rstrip(".")},
        address_resolver=address_resolver or resolve_host_addresses,
    )
    prepared = policy.prepare_request(token_url)
    form = {
        "grant_type": "authorization_code",
        "code": str(code),
        "client_id": str(oauth.get("client_id") or ""),
        "client_secret": client_secret,
        "redirect_uri": str(oauth.get("redirect_uri") or ""),
    }
    if oauth.get("code_verifier"):
        form["code_verifier"] = str(oauth["code_verifier"])
    async with httpx.AsyncClient(transport=transport, timeout=30, follow_redirects=False, trust_env=False) as client:
        response = await client.post(
            prepared.url,
            headers={"Host": prepared.host_header, "Content-Type": "application/x-www-form-urlencoded"},
            data=form,
            extensions={"sni_hostname": prepared.sni_hostname},
        )
    if response.is_redirect or response.status_code >= 400:
        raise ValueError(f"OAuth token exchange failed: HTTP {response.status_code}")
    payload = response.json()
    access_token = payload.get("access_token") if isinstance(payload, Mapping) else None
    if not access_token:
        raise ValueError("OAuth token response missing access_token")
    values = {"access_token": str(access_token)}
    if isinstance(payload, Mapping) and payload.get("refresh_token"):
        values["refresh_token"] = str(payload["refresh_token"])
    await save_onboarding_credentials(
        db,
        row,
        values=values,
        created_by=int(created_by or getattr(row, "owner_user_id", 0) or 0),
    )
    candidate = dict(row.candidate_spec or {})
    form_schema = dict(candidate.get("form_schema") or {"fields": []})
    fields = [dict(item) for item in form_schema.get("fields") or [] if isinstance(item, Mapping)]
    if not any(str(item.get("key")) == "access_token" for item in fields):
        fields.append({"key": "access_token", "label": "OAuth Access Token", "control": "password", "secret": True, "write_only": True, "required": True, "binding": "auth.token"})
    form_schema["fields"] = fields
    runtime_spec = dict(candidate.get("runtime_spec") or {})
    runtime_spec["auth"] = {"type": "bearer", "token": "{{access_token}}"}
    candidate["form_schema"] = form_schema
    candidate["runtime_spec"] = runtime_spec
    row.candidate_spec = _redact(candidate)
    row.oauth_state = None
    row.oauth_config = {}
    row.status = "ready_for_review"
    await db.flush()
    return {"draft_id": row.draft_id, "status": row.status, "has_credentials": True}


def compile_onboarding_candidate(
    candidate: Mapping[str, Any],
    credential_values: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Compile a draft candidate into an in-memory generic REST runtime."""

    raw = dict(candidate or {})
    runtime_spec = raw.get("runtime_spec")
    if not isinstance(runtime_spec, Mapping):
        raise ValueError("API 接入候选缺少 runtime_spec")
    form_schema = raw.get("form_schema") or {"fields": []}
    snapshot = {
        "id": 0,
        "project_id": 0,
        "provider_key": str(raw.get("provider_key") or "api_onboarding").strip().lower(),
        "provider_version": str(raw.get("provider_version") or "draft"),
        "label": str(raw.get("label") or "API 接入草稿"),
        "protocol": "rest_json",
        "runtime_kind": "declarative_rest_json",
        "form_schema": dict(form_schema) if isinstance(form_schema, Mapping) else {"fields": []},
        "runtime_spec": dict(runtime_spec),
        "capabilities": list(raw.get("capabilities") or []),
    }
    return compile_provider_runtime_config({
        "provider_key": snapshot["provider_key"],
        "provider_version": snapshot["provider_version"],
        "provider_definition_snapshot": snapshot,
        "provider_config": dict(credential_values or {}),
    })


def onboarding_candidate_diagnostics(
    candidate: Mapping[str, Any], credential_values: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """返回可执行的配置诊断，只暴露字段名与位置，不返回凭据值。"""
    runtime = candidate.get("runtime_spec")
    runtime = runtime if isinstance(runtime, Mapping) else {}
    issues: list[dict[str, Any]] = []
    for key in ("base_url", "resource_path"):
        if not str(runtime.get(key) or "").strip():
            issues.append({"code": "missing_runtime_field", "path": f"candidate_spec.runtime_spec.{key}",
                           "message": f"缺少 {key}", "blocking": True})
    pagination = runtime.get("pagination") or {}
    mode = pagination.get("mode", "none") if isinstance(pagination, Mapping) else None
    if mode not in {"none", "page", "offset", "cursor"}:
        issues.append({"code": "invalid_pagination_mode", "path": "candidate_spec.runtime_spec.pagination.mode",
                       "received": mode, "allowed": ["none", "page", "offset", "cursor"],
                       "message": "页码分页使用 page；page_number 不受支持", "blocking": True})
    for key in ("table_name", "resource_variables"):
        if key in runtime:
            issues.append({"code": "unsupported_resource_parameter", "path": f"candidate_spec.runtime_spec.{key}",
                           "message": "资源身份用 resource_id，显示名用 resource_name，请求地址用 resource_path；自定义参数须在 form_schema.fields 声明 default 或提供连接参数",
                           "blocking": True})
    if not runtime.get("discovery") and not runtime.get("resource_id") and runtime.get("resource_path"):
        issues.append({"code": "resource_identity_uses_request_path", "path": "candidate_spec.runtime_spec.resource_id",
                       "message": "未声明 resource_id，技术表名将使用 resource_path；如需工作表ID作为表名，显式设置 resource_id 并在路径引用 {{resource_id}}，不要为改表名修改请求路径",
                       "blocking": False})
    for key in ("resource_path",):
        value = str(runtime.get(key) or "")
        if re.search(r"(?<!\{)\{[A-Za-z_][A-Za-z0-9_]*\}(?!\})", value):
            issues.append({"code": "invalid_template_syntax", "path": f"candidate_spec.runtime_spec.{key}",
                           "message": "运行时模板使用双花括号 {{resource_id}}；文档中的 {worksheet_id} 不会被替换",
                           "blocking": True})
    form = candidate.get("form_schema") or {}
    if not isinstance(form, Mapping) or (form and "fields" not in form):
        issues.append({"code": "invalid_form_schema", "path": "candidate_spec.form_schema.fields",
                       "message": "连接参数表单必须为 {fields:[{key,label,control,required,binding}]}，不能以参数名为顶层键",
                       "blocking": True})
        fields = []
    else:
        try:
            fields = normalize_form_schema(form).get("fields", []) if form.get("fields") else []
        except ValueError as exc:
            issues.append({"code": "invalid_form_schema", "path": "candidate_spec.form_schema.fields",
                           "message": str(exc), "blocking": True})
            fields = []
    if not fields:
        fields = infer_secret_fields(runtime)
    supplied = dict(credential_values or {})
    missing = []
    for field in fields:
        key = str(field.get("key") or "")
        if field.get("required") and supplied.get(key) in (None, "") and field.get("default") in (None, ""):
            missing.append({"key": key, "label": field.get("label"), "binding": field.get("binding"),
                            "secret": bool(field.get("secret") or field.get("write_only") or field.get("control") == "password")})
    declared_keys = {str(field.get("key") or "") for field in fields}
    referenced_keys = set(re.findall(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}", json.dumps(runtime)))
    runtime_keys = {"page", "page_size", "offset", "cursor", "lower_bound", "upper_bound"}
    if runtime.get("resource_id") or runtime.get("discovery"):
        runtime_keys.add("resource_id")
    undeclared = sorted(referenced_keys - declared_keys - runtime_keys - set(supplied))
    if undeclared:
        issues.append({"code": "undeclared_template_parameters", "path": "candidate_spec.form_schema.fields",
                       "missing_keys": undeclared,
                       "message": "模板参数未声明；工作表身份使用 runtime_spec.resource_id 与 {{resource_id}}，其他参数须在 form_schema.fields 声明并给出 default 或连接参数",
                       "blocking": True})
    if missing:
        issues.append({"code": "missing_connection_parameters", "path": "credential_values",
                       "message": "已保存凭据不代表参数键与当前表单一致；按 key 补充连接参数，勿因缺参数改换认证协议",
                       "missing_fields": missing, "available_keys": sorted(supplied), "blocking": True})
    return {"issues": issues, "valid": not any(item["blocking"] for item in issues),
            "resource_identity": {"resource_id": str(runtime.get("resource_id") or runtime.get("resource_name") or runtime.get("resource_path") or ""),
                                  "resource_name": str(runtime.get("resource_name") or runtime.get("resource_id") or runtime.get("resource_path") or ""),
                                  "resource_path": str(runtime.get("resource_path") or ""),
                                  "identity_source": "discovery" if runtime.get("discovery") else "explicit" if runtime.get("resource_id") else "request_path_fallback"}}


class OnboardingConfigurationError(ValueError):
    def __init__(self, diagnostics: dict[str, Any]):
        self.diagnostics = diagnostics
        super().__init__("API 接入配置未通过预检：" + "；".join(
            item["message"] for item in diagnostics["issues"] if item["blocking"]
        ))


def onboarding_draft_payload(row: ApiSourceOnboardingDraft) -> dict[str, Any]:
    return {
        "id": int(row.id),
        "draft_id": str(row.draft_id),
        "project_id": int(row.project_id),
        "owner_user_id": int(row.owner_user_id),
        "conversation_id": row.conversation_id,
        "status": str(row.status),
        "label": str(row.label),
        "candidate_spec": _redact(row.candidate_spec or {}),
        "source_materials": _redact(row.source_materials or {}),
        "evidence": _redact(row.evidence or {}),
        "probe_summary": _redact(row.probe_summary or {}),
        "has_credentials": bool(row.credential_ref),
        "provider_definition_id": row.provider_definition_id,
        "datasource_id": row.datasource_id,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "expires_at": row.expires_at.isoformat() if row.expires_at else None,
    }


async def require_onboarding_draft(
    db: AsyncSession,
    *,
    project_id: int,
    draft_id: str,
    owner_user_id: int | None = None,
    for_update: bool = False,
) -> ApiSourceOnboardingDraft:
    query = select(ApiSourceOnboardingDraft).where(
        ApiSourceOnboardingDraft.project_id == int(project_id),
        ApiSourceOnboardingDraft.draft_id == str(draft_id),
    )
    if owner_user_id is not None:
        query = query.where(ApiSourceOnboardingDraft.owner_user_id == int(owner_user_id))
    if for_update:
        query = query.with_for_update()
    row = await db.scalar(query.execution_options(populate_existing=True) if for_update else query)
    if row is None:
        raise LookupError("API 接入草稿不存在或不属于当前项目")
    if row.status != "committed" and row.expires_at and row.expires_at <= utc_now():
        if row.status not in {"committed", "cancelled"}:
            row.status = "cancelled"
        raise LookupError("API 接入草稿已过期，请重新开始配置")
    return row


async def create_onboarding_draft(
    db: AsyncSession,
    *,
    project_id: int,
    owner_user_id: int,
    label: str,
    candidate_spec: Mapping[str, Any] | None = None,
    source_materials: Mapping[str, Any] | None = None,
    evidence: Mapping[str, Any] | None = None,
    conversation_id: str | None = None,
) -> ApiSourceOnboardingDraft:
    normalized = normalize_onboarding_draft({
        "project_id": project_id,
        "label": label,
        "candidate_spec": dict(candidate_spec or {}),
        "source_materials": dict(source_materials or {}),
        "evidence": dict(evidence or {}),
        "conversation_id": conversation_id,
    })
    row = ApiSourceOnboardingDraft(
        draft_id=f"api_draft_{uuid4().hex}",
        project_id=int(project_id),
        owner_user_id=int(owner_user_id),
        conversation_id=str(conversation_id or "").strip() or None,
        status="draft",
        label=normalized["label"],
        candidate_spec=normalized["candidate_spec"],
        source_materials=normalized["source_materials"],
        evidence=normalized["evidence"],
        probe_summary={},
        expires_at=utc_now() + ONBOARDING_TTL,
    )
    db.add(row)
    await db.flush()
    # 继承同一项目里已配置的同一接口提供方：补齐 form_schema 与已保存的
    # 凭据。这样用户在同一 API 上重建/重新接入时，AI 直接拿存量密匙探测，
    # 不再反复追问「是否使用之前的密匙」。凭据按值复制成草稿自己的 secret，
    # 避免复用旧数据源的凭据行导致提交时被重新绑定。
    inherited = await _find_matching_provider(db, int(project_id), normalized["candidate_spec"])
    if inherited is not None:
        candidate = dict(normalized["candidate_spec"] or {})
        candidate = _inherit_provider_form(candidate, inherited)
        candidate["provider_key"] = str(inherited.provider_key)
        row.candidate_spec = candidate
        if inherited.credential_ref:
            copied_ref = await _copy_provider_credentials(
                db, int(project_id), str(inherited.credential_ref), int(owner_user_id)
            )
            if copied_ref:
                row.credential_ref = copied_ref
        await db.flush()
    return row


async def _find_matching_provider(
    db: AsyncSession,
    project_id: int,
    candidate_spec: Mapping[str, Any],
) -> ApiProviderDefinition | None:
    """仅在项目、提供方标识和基础地址一致时继承已有配置。"""
    candidate = dict(candidate_spec or {})
    provider_key = str(candidate.get("provider_key") or "").strip()
    runtime_spec = candidate.get("runtime_spec")
    base_url = str((runtime_spec or {}).get("base_url") or "").strip().rstrip("/") if isinstance(runtime_spec, Mapping) else ""
    if not provider_key or not base_url:
        return None

    def matches(row: ApiProviderDefinition) -> bool:
        row_base = str((row.runtime_spec or {}).get("base_url") or "").strip().rstrip("/")
        return bool(base_url and row_base == base_url and str(row.provider_key) == provider_key)

    rows = (await db.execute(select(ApiProviderDefinition).where(
        ApiProviderDefinition.project_id == int(project_id),
        ApiProviderDefinition.status == "active",
    ).order_by(ApiProviderDefinition.id.desc()))).scalars().all()
    matched = [row for row in rows if matches(row)]
    # 同项目内多个匹配时，优先「已存凭据」的提供方，才能真正复用密匙。
    with_secret = [row for row in matched if row.credential_ref]
    if with_secret:
        return with_secret[0]
    if matched:
        return matched[0]
    return None


def _inherit_provider_form(
    candidate_spec: dict[str, Any],
    provider: ApiProviderDefinition,
) -> dict[str, Any]:
    """Carry an existing provider's form_schema into a new draft candidate.

    Providers authored before the auto-inference fix may still hold an empty
    ``form_schema`` while their ``runtime_spec`` declares ``{{field}}``
    templates; in that case infer the fields the same way the snapshot does.
    """
    candidate = dict(candidate_spec or {})
    existing_form = dict(candidate.get("form_schema") or {})
    if not (existing_form.get("fields") or []):
        provider_form = copy.deepcopy(dict(provider.form_schema or {}))
        if not (provider_form.get("fields") or []):
            inferred = infer_secret_fields(dict(provider.runtime_spec or {}))
            if inferred:
                provider_form["fields"] = inferred
        if provider_form.get("fields"):
            candidate["form_schema"] = provider_form
    return candidate


async def _copy_provider_credentials(
    db: AsyncSession,
    project_id: int,
    source_ref: str,
    created_by: int,
) -> str | None:
    """Copy a provider's stored credential values into a fresh draft secret."""
    try:
        values = await DataSourceSecretService(db).resolve(
            project_id=int(project_id),
            secret_ref=str(source_ref),
        )
    except LookupError:
        return None
    if not values:
        return None
    return await DataSourceSecretService(db).store(
        project_id=int(project_id),
        connector_key="http_api_onboarding",
        values=values,
        created_by=int(created_by),
    )


async def update_onboarding_draft(
    db: AsyncSession,
    row: ApiSourceOnboardingDraft,
    *,
    label: str | None = None,
    candidate_spec: Mapping[str, Any] | None = None,
    source_materials: Mapping[str, Any] | None = None,
    evidence: Mapping[str, Any] | None = None,
    probe_summary: Mapping[str, Any] | None = None,
    status: str | None = None,
) -> ApiSourceOnboardingDraft:
    if row.status == "committed":
        raise ValueError("已提交的 API 接入草稿不可修改")
    if probe_summary is not None:
        raise ValueError("探测结果只能由受控探测写入")
    if status is not None:
        requested_status = str(status).strip().lower()
        current_status = str(row.status or "draft").strip().lower()
        if requested_status not in {"draft", "cancelled", current_status}:
            raise ValueError("API 接入草稿状态只能由探测或正式提交操作推进")
        if current_status == "committed" and requested_status != "committed":
            raise ValueError("已提交的 API 接入草稿不能回退")
    payload = normalize_onboarding_draft({
        "project_id": row.project_id,
        "label": label if label is not None else row.label,
        "candidate_spec": candidate_spec if candidate_spec is not None else row.candidate_spec,
        "source_materials": source_materials if source_materials is not None else row.source_materials,
        "evidence": evidence if evidence is not None else row.evidence,
        "probe_summary": probe_summary if probe_summary is not None else row.probe_summary,
        "status": status if status is not None else row.status,
    })
    # 与 create 保持一致：一旦候选补全了 provider_key/base_url，就继承同项目
    # 同 API 已保存的 form_schema 与凭据，避免 AI 在后续轮次再次追问密匙。
    inherited = await _find_matching_provider(db, int(row.project_id), payload["candidate_spec"])
    if inherited is not None:
        candidate = dict(payload["candidate_spec"] or {})
        candidate = _inherit_provider_form(candidate, inherited)
        candidate["provider_key"] = str(inherited.provider_key)
        payload["candidate_spec"] = candidate
        if inherited.credential_ref and not row.credential_ref:
            copied_ref = await _copy_provider_credentials(
                db, int(row.project_id), str(inherited.credential_ref), int(row.owner_user_id)
            )
            if copied_ref:
                row.credential_ref = copied_ref
    # 候选改变后旧探测不能再作为提交依据，必须以新配置重新探测。
    if candidate_spec is not None and payload["candidate_spec"] != (row.candidate_spec or {}):
        payload["probe_summary"] = {}
        if str(row.status or "") != "committed":
            payload["status"] = "draft"
    for key in ("label", "candidate_spec", "source_materials", "evidence", "probe_summary", "status"):
        setattr(row, key, payload[key])
    await db.flush()
    return row


async def save_onboarding_credentials(
    db: AsyncSession,
    row: ApiSourceOnboardingDraft,
    *,
    values: Mapping[str, Any],
    created_by: int,
) -> str:
    if row.status in {"committed", "cancelled"}:
        raise ValueError("当前草稿已结束，请新建草稿后配置认证")
    clean = {
        str(key).strip(): value
        for key, value in dict(values or {}).items()
        if str(key).strip() and value not in (None, "")
    }
    if not clean:
        raise ValueError("至少需要填写一个接口认证参数")
    secret_service = DataSourceSecretService(db)
    ref = await secret_service.store(
        project_id=int(row.project_id),
        connector_key="http_api_onboarding",
        values=clean,
        created_by=int(created_by),
        existing_ref=row.credential_ref,
    )
    row.credential_ref = ref
    row.probe_summary = {}
    row.status = "draft"
    await db.flush()
    return ref


async def resolve_onboarding_credentials(
    db: AsyncSession,
    row: ApiSourceOnboardingDraft,
) -> dict[str, Any]:
    if not row.credential_ref:
        return {}
    return await DataSourceSecretService(db).resolve(
        project_id=int(row.project_id),
        secret_ref=str(row.credential_ref),
    )


def _candidate_snapshot(candidate: Mapping[str, Any], *, label: str) -> dict[str, Any]:
    raw = dict(candidate or {})
    runtime_spec = raw.get("runtime_spec")
    runtime_spec = dict(runtime_spec) if isinstance(runtime_spec, Mapping) else {}
    form_schema_raw = raw.get("form_schema")
    form_schema = dict(form_schema_raw) if isinstance(form_schema_raw, Mapping) else {"fields": []}
    # 若候选里没写 form_schema（AI 漏写），从 runtime_spec 的 headers/query/auth
    # 中扫描 {{字段}} 模板引用，自动生成 secret 字段声明。这样 commit 后
    # Provider 定义有正确的 form_schema，编辑弹框就能显示认证参数；同一项目
    # 后续草稿也可以通过「继承已有提供方」复用凭据，不再反复问密匙。
    if not (form_schema.get("fields") or []):
        inferred = infer_secret_fields(runtime_spec)
        if inferred:
            form_schema["fields"] = inferred
    return {
        "id": 0,
        "project_id": 0,
        "provider_key": normalize_provider_key(raw.get("provider_key") or f"api_{uuid4().hex[:12]}"),
        "provider_version": str(raw.get("provider_version") or "1"),
        "label": label,
        "protocol": "rest_json",
        "runtime_kind": "declarative_rest_json",
        "form_schema": normalize_form_schema(form_schema),
        "runtime_spec": normalize_runtime_spec(runtime_spec),
        "capabilities": normalize_capabilities(raw.get("capabilities"), runtime_spec),
    }


class OnboardingResourceError(ValueError):
    def __init__(self, resource_id, resource_name, stage, cause):
        raw = str(cause)
        match = re.search(r"['\"]error_code['\"]\s*:\s*['\"]?(\d{1,12})", raw)
        code = getattr(cause, "business_code", None) or (int(match[1]) if match else None)
        denied = code == 10005 or "数据操作无权限" in raw or raw.startswith(("HTTP 401", "HTTP 403"))
        message = "上游接口拒绝读取，请核对该表和接口的授权" if denied else "无法取得该表的有效读取结果，请核对接口配置后重新探测"
        if stage == "view" and not denied:
            message = "无法确定该表的读取视图，请核对视图配置或明确选择视图"
        stage_label = {"view": "读取视图", "schema": "字段结构", "sample": "样本读取", "binding": "正式登记"}[stage]
        super().__init__(f"{resource_name} · {stage_label}：{message}")
        self.detail = {"resource_id": resource_id, "name": resource_name, "stage": stage,
                       "status": "blocked", "upstream_code": code, "message": message}


def _read_contract(snapshot, credentials, *, config=None):
    runtime = compile_provider_runtime_config({
        **(config or {}), "provider_definition_snapshot": snapshot, "provider_config": credentials,
    })
    return {key: value for key, value in runtime.items() if key not in {
        "provider_key", "provider_version", "provider_definition_id", "timeout", "connect_timeout", "read_timeout",
    }}


async def lock_api_source_intake(db, project_id: int) -> None:
    await db.execute(text("SELECT pg_advisory_xact_lock(735972, :project_id)"), {"project_id": project_id})


async def find_api_source_overlap(db, project_id, snapshot, credentials, resource_ids):
    from services.datasource_secret_service import hydrate_datasource_config

    expected = _read_contract(snapshot, credentials)
    bindings_by_source = {}
    bindings = (await db.scalars(select(ApiSourceResourceBinding).where(
        ApiSourceResourceBinding.project_id == project_id,
        ApiSourceResourceBinding.remote_resource_id.in_(resource_ids),
        ApiSourceResourceBinding.status == "ready",
    ))).all()
    for binding in bindings:
        bindings_by_source.setdefault(binding.datasource_id, []).append(binding)
    rows = (await db.scalars(select(DataSource).where(
        DataSource.project_id == project_id, DataSource.type == API_SOURCE_TYPE,
        DataSource.status == "connected",
    ).order_by(DataSource.id))).all()
    matches = []
    overlaps = []
    for source in rows:
        config = source.config or {}
        existing = config.get("provider_definition_snapshot") or {}
        runtime = existing.get("runtime_spec") or {}
        if not runtime:
            continue
        bindings = bindings_by_source.get(source.id, [])
        try:
            hydrated = await hydrate_datasource_config(db, project_id=project_id, connector_key=API_SOURCE_TYPE,
                                                       config=config, datasource_id=source.id)
            values = hydrated.get("provider_config") or {}
            existing_contract = _read_contract(existing, values, config=hydrated)
            exact = values == credentials and existing_contract == expected
        except (LookupError, ValueError):
            exact = False
        # 普通集合 ID 可以在不同服务实例上重复。只有同一实例的 ID 才需要确认重叠。
        candidate_host = urlsplit(str(expected.get("base_url") or "")).netloc.lower()
        existing_host = urlsplit(str(runtime.get("base_url") or "")).netloc.lower()
        for binding in bindings if exact or (candidate_host and candidate_host == existing_host) else []:
            overlaps.append({"datasource_id": source.id, "datasource_name": source.name,
                             "resource_id": binding.remote_resource_id, "binding_id": binding.id,
                             "same_read_contract": exact})
        if exact:
            matches.append((source, {binding.remote_resource_id for binding in bindings}))
    # 优先保留已登记的表。存在多个历史副本且不能无损复用时交给用户处理。
    matches.sort(key=lambda item: (-len(item[1]), item[0].id))
    if matches and any(ids - matches[0][1] for _, ids in matches[1:]):
        return None, set(), overlaps, True
    if matches:
        source, resource_ids = matches[0]
        return source, resource_ids, overlaps, False
    return None, set(), overlaps, False


async def probe_onboarding_draft(
    db: AsyncSession,
    row: ApiSourceOnboardingDraft,
    *,
    resource_id: str | None = None,
    resource_ids: list[str] | None = None,
    select_all: bool = False,
) -> dict[str, Any]:
    from services.connectors.http_api import HttpApiConnector

    if row.status in {"committed", "cancelled"}:
        raise ValueError("当前草稿已结束，请新建草稿后探测")
    credentials = await resolve_onboarding_credentials(db, row)
    if not credentials:
        # 草稿还没有凭据时，探测前先尝试继承同项目同 API 已保存的密匙。
        # 覆盖「老草稿在修复前已创建」的场景：即便 create/update 时没继承到，
        # 到探测这一步也能兜底补上，避免 AI 再次向用户追问密匙。
        inherited = await _find_matching_provider(db, int(row.project_id), row.candidate_spec or {})
        if inherited is not None and inherited.credential_ref:
            copied = await _copy_provider_credentials(
                db, int(row.project_id), str(inherited.credential_ref), int(row.owner_user_id)
            )
            if copied:
                row.credential_ref = copied
                credentials = await resolve_onboarding_credentials(db, row)
    diagnostics = onboarding_candidate_diagnostics(row.candidate_spec or {}, credentials)
    if not diagnostics["valid"]:
        raise OnboardingConfigurationError(diagnostics)
    snapshot = _candidate_snapshot(row.candidate_spec or {}, label=row.label)
    row.status = "probing"
    await db.flush()
    connector = HttpApiConnector({
        "provider_key": snapshot["provider_key"],
        "provider_version": snapshot["provider_version"],
        "provider_definition_snapshot": snapshot,
        "provider_config": credentials,
    })
    try:
        await connector.connect()
        resources = await connector.provider.discover_resources()
        selected = str(resource_id or "").strip()
        if selected and not any(str(item.resource_id) == selected for item in resources):
            raise ValueError("指定资源不在接口发现结果中")
        if not selected and len(resources) == 1:
            selected = str(resources[0].resource_id)
        # 用户确认接入的范围：select_all 表示全部资源，resource_id 表示单选，
        # 都没指定时若只有一个资源则自动单选。
        selected_resource_ids: list[str] = []
        explicit_ids = list(dict.fromkeys(str(value).strip() for value in (resource_ids or []) if str(value).strip()))
        if explicit_ids and (resource_id or select_all):
            raise ValueError("resource_ids、resource_id 和 select_all 只能选择一种")
        discovered_ids = {str(item.resource_id) for item in resources[:50]}
        if (explicit_ids and not set(explicit_ids) <= discovered_ids) or (selected and selected not in discovered_ids):
            raise ValueError("所选资源不在本次可提交的发现范围中")
        if select_all:
            if len(resources) > 50:
                raise ValueError("发现结果超过 50 张表，请明确选择本批需接入的表")
            selected_resource_ids = list(dict.fromkeys(str(item.resource_id) for item in resources))
        elif explicit_ids:
            selected_resource_ids = explicit_ids
        elif selected:
            selected_resource_ids = [selected]
        source, reused_ids, overlaps, ambiguous = await find_api_source_overlap(
            db, int(row.project_id), snapshot, credentials, selected_resource_ids or list(discovered_ids),
        )
        resource_checks = []
        schemas = []
        previews = {}
        field_binding: dict[str, Any] = {}
        probe_view = getattr(connector.provider, "probe_read_view", None)
        fixed_view = getattr(connector.provider, "fixed_view_id", lambda: "")()
        for resource in resources[:50]:
            rid = str(resource.resource_id)
            check = {"resource_id": rid, "name": resource.name, "status": "discovered",
                     "overlaps": [item for item in overlaps if item["resource_id"] == rid]}
            resource_checks.append(check)
            if rid not in selected_resource_ids:
                continue
            if fixed_view and len(selected_resource_ids) > 1:
                check.update(status="blocked", stage="view", message="多张表共用了固定视图。请按表解析视图，或只选择该视图所属的表。")
                continue
            stage = "view"
            try:
                if probe_view is not None and (view := await probe_view(rid)):
                    check["view"] = view
                stage = "schema"
                schema = await connector.provider.fetch_schema(rid)
                if schema is None:
                    raise ValueError("schema missing")
                stage = "sample"
                page = await connector.provider.preview(rid, 30)
            except (LookupError, ValueError, RuntimeError, httpx.HTTPError) as exc:
                check.update(OnboardingResourceError(rid, resource.name, stage, exc).detail)
                continue
            check["status"] = "reuse" if rid in reused_ids else "add"
            if schema is not None:
                schemas.append({
                    "resource_id": schema.resource_id,
                    "name": schema.name,
                    "identity_field": schema.identity_field,
                    "fields": [
                        {
                            "field_id": field.field_id,
                            "source_key": field.source_key or field.field_id,
                            "name": field.name,
                            "normalized_type": field.normalized_type,
                        }
                        for field in schema.fields[:200]
                    ],
                })
            if selected and rid == selected:
                previews[selected] = _redact(page.records[0].data if page.records else {})
                # 字段 ID 与行数据 key 的对齐诊断（明道云 alias 场景）：AI 依赖这里
                # 判断是否需要配置 runtime_spec.schema.source_key_field。
                binding = page.metadata.get("field_binding") if isinstance(page.metadata, Mapping) else None
                if isinstance(binding, Mapping):
                    field_binding[selected] = dict(binding)
        summary = {
            "connected": True,
            "resources": [{"resource_id": item.resource_id, "name": item.name, "resource_type": item.resource_type} for item in resources[:50]],
            "schemas": schemas,
            "resource_checks": resource_checks,
            "reuse_datasource_id": source.id if source else None,
            "reuse_datasource_name": source.name if source else None,
            "ambiguous_existing_sources": ambiguous,
            "selected_resource_id": selected,
            "selected_resource_ids": selected_resource_ids,
            "preview_sample": previews,
            "field_binding": field_binding,
            "configuration_diagnostics": diagnostics,
            "resource_count": len(resources),
            "resources_truncated": len(resources) > 50,
            "probed_at": datetime.now(UTC).isoformat(),
        }
        unmapped = {
            resource_id: info.get("unmapped_field_ids")
            for resource_id, info in field_binding.items()
            if info.get("unmapped_field_ids")
        }
        if unmapped:
            summary["field_binding_note"] = (
                "以下资源的字段在样本行里对不上行数据 key："
                + json.dumps(unmapped, ensure_ascii=False)
                + "。请配置 runtime_spec.schema.source_key_field（例如明道云的 alias），"
                "否则采样、字段映射与关系校验会取到空值。"
            )
        row.probe_summary = _redact(summary)
        row.status = "ready_for_review"
        await db.flush()
        return summary
    except Exception:
        row.status = "draft"
        row.probe_summary = {}
        await db.flush()
        raise
    finally:
        await connector.close()


async def commit_onboarding_draft(
    db: AsyncSession,
    row: ApiSourceOnboardingDraft,
    *,
    datasource_name: str,
    confirmed: bool,
    created_by: int,
    resource_ids: list[str] | None = None,
    select_all: bool = False,
    allow_separate_source: bool = False,
    probe_revision: str | None = None,
) -> dict[str, Any]:
    if not confirmed:
        raise ValueError("正式创建 API 数据源前需要用户确认")
    if row.status == "committed" and (receipt := (row.probe_summary or {}).get("commit_receipt")):
        if resource_ids is not None and set(resource_ids) != set(receipt["resource_ids"]):
            raise ValueError("该草稿已按其他资源范围提交，请创建新草稿")
        if select_all and set(receipt["resource_ids"]) != {
            item["resource_id"] for item in row.probe_summary.get("resources", [])
        }:
            raise ValueError("该草稿已按其他资源范围提交，请创建新草稿")
        return dict(receipt)
    if row.status != "ready_for_review":
        raise ValueError("API 接入草稿尚未通过探测校验")
    probe_summary = dict(row.probe_summary or {})
    if ("resource_checks" in probe_summary or probe_revision is not None) and (
        not probe_revision or probe_summary.get("probed_at") != probe_revision
    ):
        raise ValueError("探测结果已变化，请重新查看并确认")
    discovered = [str(item.get("resource_id") or "").strip() for item in probe_summary.get("resources") or [] if isinstance(item, Mapping)]
    discovered = list(dict.fromkeys(item for item in discovered if item))
    stored_scope = [str(item).strip() for item in probe_summary.get("selected_resource_ids") or [] if str(item).strip()]
    if not stored_scope and str(probe_summary.get("selected_resource_id") or "").strip():
        stored_scope = [str(probe_summary["selected_resource_id"]).strip()]
    explicit_scope = list(dict.fromkeys(str(item).strip() for item in (resource_ids or []) if str(item).strip()))
    if select_all:
        if explicit_scope and set(explicit_scope) != set(discovered):
            raise ValueError("select_all=true 与 resource_ids 范围冲突")
        explicit_scope = discovered
    unknown_explicit = sorted(set(explicit_scope) - set(discovered))
    if unknown_explicit:
        raise ValueError(f"提交资源不在最近一次探测结果中: {', '.join(unknown_explicit)}")
    if explicit_scope and stored_scope and set(explicit_scope) != set(stored_scope):
        raise ValueError("提交资源范围与最近一次探测确认范围冲突，请重新探测确认")
    scope = explicit_scope or stored_scope
    resources = probe_summary.get("resources") or []
    if not scope:
        if len(discovered) > 1:
            raise ValueError("缺少接入资源范围：用户确认后请明确传 resource_ids 或 select_all=true；confirmed=true 不能代替资源选择")
        if len(discovered) == 1:
            raise ValueError("缺少接入资源范围：请先通过探测明确选择该资源")
        raise ValueError("探测未发现可提交资源，不能创建空数据源")
    unknown = sorted(set(scope) - set(discovered))
    if unknown:
        raise ValueError(f"提交资源不在最近一次探测结果中: {', '.join(unknown)}")
    if len(scope) != len(set(scope)):
        raise ValueError("提交资源范围包含重复资源")
    credentials = await resolve_onboarding_credentials(db, row)
    snapshot = _candidate_snapshot(row.candidate_spec or {}, label=row.label)
    required_secret_fields = [
        field for field in (snapshot.get("form_schema", {}).get("fields") or [])
        if isinstance(field, Mapping) and field.get("secret") and field.get("required")
    ]
    if required_secret_fields and not credentials:
        raise ValueError("API 接入草稿缺少必填认证信息")
    checks = {item["resource_id"]: item for item in probe_summary.get("resource_checks", []) if isinstance(item, Mapping) and item.get("resource_id")}
    for resource_id in scope:
        check = checks.get(resource_id, {})
        if checks and check.get("status") not in {"reuse", "add"}:
            raise ValueError(f"{check.get('name') or resource_id}尚未通过逐表读取检查，请重新探测并确认范围。")
    # 不同入口共用项目事务锁，取得锁后再检查现有绑定。
    await lock_api_source_intake(db, int(row.project_id))
    datasource, reused_ids, overlaps, ambiguous = await find_api_source_overlap(
        db, int(row.project_id), snapshot, credentials, scope,
    )
    planned_source_id = probe_summary.get("reuse_datasource_id")
    if planned_source_id and (datasource is None or datasource.id != planned_source_id):
        raise ValueError("已有数据源的读取配置已变化，请重新探测后确认")
    if datasource is not None and planned_source_id != datasource.id and reused_ids != set(scope):
        raise ValueError("已发现可复用的数据源，请重新探测并确认补登范围")
    if ambiguous:
        raise ValueError("多个已有来源分别登记了所选表，请在接入前确认各表的使用范围")
    conflicts = [item for item in overlaps if item["resource_id"] not in reused_ids]
    if conflicts:
        reviewed = {
            (item["resource_id"], item["binding_id"])
            for check in checks.values() for item in check.get("overlaps", [])
        }
        if (not allow_separate_source or not probe_revision
                or any((item["resource_id"], item["binding_id"]) not in reviewed for item in conflicts)):
            names = "、".join(dict.fromkeys(item["datasource_name"] for item in conflicts))
            raise ValueError(f"所选表与「{names}」中已登记的资源重叠。请重新探测并确认是否按独立读取配置接入，或改用已有来源。")
    provider_key = snapshot["provider_key"]
    extending = datasource is not None
    if datasource is None:
        datasource, provider_definition_id = await _create_onboarding_datasource(db, row, snapshot, credentials, datasource_name, created_by, scope)
    else:
        provider_definition_id = (datasource.config or {}).get("provider_definition_id")
        provider_key = (datasource.config or {}).get("provider_key") or provider_key
    return await _finish_onboarding_commit(db, row, datasource, provider_definition_id, provider_key, scope, reused_ids, resources, extending)


async def _create_onboarding_datasource(db, row, snapshot, credentials, datasource_name, created_by, scope):
    provider_key = snapshot["provider_key"]
    existing_definition = await db.scalar(select(ApiProviderDefinition).where(
        ApiProviderDefinition.project_id == int(row.project_id),
        ApiProviderDefinition.provider_key == provider_key,
        ApiProviderDefinition.status == "active",
    ))
    if existing_definition is not None:
        # 独立连接保留自己的提供方定义和凭据，避免覆盖已有连接的默认认证。
        provider_key = normalize_provider_key(f"{provider_key[:80]}_{uuid4().hex[:12]}")
    definition = ApiProviderDefinition(
        project_id=int(row.project_id),
        provider_key=provider_key,
        provider_version="1",
        status="active",
        created_by=int(created_by),
        updated_by=int(created_by),
        label=row.label,
        protocol="rest_json",
        runtime_kind="declarative_rest_json",
        form_schema=snapshot["form_schema"],
        runtime_spec=snapshot["runtime_spec"],
        capabilities=snapshot["capabilities"],
    )
    db.add(definition)
    await db.flush()
    snapshot = definition_snapshot(definition)
    config = {
        "provider_definition_id": int(definition.id),
        "provider_definition_snapshot": snapshot,
        "provider_key": provider_key,
        "provider_version": str(definition.provider_version),
        "protocol": "rest_json",
        "provider_config": credentials,
        "resource_ids": list(scope),
    }
    public_config, secret_values = split_secret_config(API_SOURCE_TYPE, config)
    # A draft may have been discovered from a document before its auth form
    # was fully described.  Never let supplied credential values fall back
    # into public datasource JSON in that case; treat the secure input as
    # secret by default until an explicit field contract narrows it.
    if credentials and not secret_values:
        secret_values = dict(credentials)
        public_config["provider_config"] = {}
    datasource = DataSource(
        project_id=int(row.project_id),
        name=str(datasource_name or row.label).strip()[:200],
        type=API_SOURCE_TYPE,
        config={**public_config, "has_secret": bool(secret_values)},
        status="pending",
    )
    db.add(datasource)
    await db.flush()
    if secret_values:
        ref = await DataSourceSecretService(db).store(
            project_id=int(row.project_id),
            connector_key=API_SOURCE_TYPE,
            values=secret_values,
            datasource_id=int(datasource.id),
            created_by=int(created_by),
            existing_ref=row.credential_ref,
        )
        datasource.config = {**dict(datasource.config or {}), "secret_ref": ref, "has_secret": True}
        # 把凭据引用同时落到提供方定义上，后续同 API 的新草稿才能继承存量
        # 密匙，避免用户在别的会话里再次被追问「是否使用之前的密匙」。
        definition.credential_ref = ref
    return datasource, int(definition.id)


def extend_api_resource_scope(datasource, resource_ids):
    config = dict(datasource.config or {})
    configured = set(config.get("resource_ids") or [])
    if config.get("resource_id"):
        configured.add(config.pop("resource_id"))
    if configured:
        config["resource_ids"] = sorted(configured | set(resource_ids))
        datasource.config = config


async def _finish_onboarding_commit(db, row, datasource, provider_definition_id, provider_key, resource_ids, reused_ids, resources, extending):
    from services.api_source_control_service import ApiSourceControlService

    for resource_id in resource_ids:
        if resource_id in reused_ids:
            continue
        resource = next((item for item in resources if str(item.get("resource_id")) == resource_id), {})
        # 走 ApiSourceControlService.create_binding 物化资源结构：它用
        # connector.fetch_schema + preview_data 把 API 资源 Schema 落成
        # TableSchema 行、SchemaSnapshot，并把数据源 status 置为 connected。
        # 手写空壳 ApiSourceResourceBinding 会导致数据源树「0 张表」且
        # datasource 停在 pending（结构识别/资源选择/建模全部无据可依）。
        try:
            await ApiSourceControlService(db).create_binding(
                project_id=int(row.project_id), datasource_id=int(datasource.id),
                remote_resource_id=resource_id,
                resource_name=str(resource.get("name") or resource_id),
                onboarding_confirmed=True,
            )
        except (LookupError, ValueError, RuntimeError, httpx.HTTPError) as exc:
            if isinstance(exc, OnboardingResourceError):
                raise
            raise OnboardingResourceError(resource_id, str(resource.get("name") or resource_id), "binding", exc) from exc
        # create_binding 的任何失败直接上抛，由调用事务回滚。
        binding = await db.scalar(select(ApiSourceResourceBinding).where(
            ApiSourceResourceBinding.datasource_id == int(datasource.id),
            ApiSourceResourceBinding.remote_resource_id == resource_id,
        ))
        if binding is None:
            raise RuntimeError(f"资源 {resource_id} 绑定未持久化")
    if extending and set(resource_ids) - reused_ids:
        extend_api_resource_scope(datasource, resource_ids)
    row.status = "committed"
    row.provider_definition_id = provider_definition_id
    row.datasource_id = int(datasource.id)
    await db.flush()
    bindings = (await db.execute(select(ApiSourceResourceBinding).where(
        ApiSourceResourceBinding.datasource_id == int(datasource.id),
        ApiSourceResourceBinding.remote_resource_id.in_(resource_ids),
    ))).scalars().all()
    tables = (await db.execute(select(TableSchema).where(
        TableSchema.data_source_id == int(datasource.id),
        TableSchema.table_ref.in_(resource_ids),
    ))).scalars().all()
    if len(bindings) != len(resource_ids) or len(tables) != len(resource_ids):
        raise RuntimeError("资源绑定/表结构持久化数量与确认范围不一致，提交未完成")
    receipt = {
        "draft_id": row.draft_id,
        "provider_definition_id": provider_definition_id,
        "outcome": "reused" if reused_ids == set(resource_ids) else "extended" if extending else "created",
        "reused_resource_ids": [rid for rid in resource_ids if rid in reused_ids],
        "added_resource_ids": [rid for rid in resource_ids if rid not in reused_ids],
        "datasource_id": int(datasource.id),
        "provider_key": provider_key,
        "resource_id": resource_ids[0] if len(resource_ids) == 1 else None,
        "resource_ids": resource_ids,
        "binding_ids": [int(item.id) for item in bindings],
        "table_schema_ids": [int(item.id) for item in tables],
        "binding_count": len(bindings),
        "table_schema_count": len(tables),
        "datasource_status": str(datasource.status),
        "status": str(row.status),
    }
    row.probe_summary = {**dict(row.probe_summary or {}), "commit_receipt": receipt}
    await db.flush()
    return receipt


__all__ = [
    "ONBOARDING_STATUSES",
    "compile_onboarding_candidate",
    "commit_onboarding_draft",
    "create_onboarding_draft",
    "extract_api_document_text",
    "fetch_api_contract_url",
    "start_oauth_authorization",
    "complete_oauth_authorization",
    "normalize_onboarding_draft",
    "onboarding_draft_payload",
    "parse_api_contract_material",
    "probe_onboarding_draft",
    "require_onboarding_draft",
    "resolve_onboarding_credentials",
    "save_onboarding_credentials",
    "update_onboarding_draft",
]
