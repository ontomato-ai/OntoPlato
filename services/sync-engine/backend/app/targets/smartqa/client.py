"""SmartQA target protocol client.

The data-sync service owns the remote SmartQA protocol.  The main application
only chooses a target and persists the publication result; it must not carry
login, schema, or permission endpoint details.
"""

from __future__ import annotations

import asyncio
import base64
import json
import secrets
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

import httpx

from ..http import http_endpoint_candidates
from ..secrets import normalize_runtime_auth_config


SMARTQA_BUSINESS_ACCESS_MODES = {"auto", "direct", "frontend_proxy"}
SMARTQA_DEFAULT_PROXY_BASES = ("/data-agent", "/api/data-query")
# 连接探针候选路径（按版本能力排序）：
# - `/bussinessterm/getall`：问数旧版本（≤ dataagent）的业务术语列表，新版本已移除；
# - `/admin/getSchema`：新老版本都存在，且就是同步本身使用的 schema 接口。
#   注意：4.0 的 getSchema 内部会 `INSERT INTO json_rule ... ON CONFLICT DO UPDATE`
#   （超管这类无域账号会因此回 `success:false`），它不是纯 SQL 读，但不改业务数据。
SMARTQA_SCHEMA_PROBE_PATHS = ("/api/admin/getSchema", "/admin/getSchema", "/api/admin/schema", "/admin/schema")


DATAAGENT_PUBLIC_KEY_PEM = """-----BEGIN PUBLIC KEY-----
MIGfMA0GCSqGSIb3DQEBAQUAA4GNADCBiQKBgQCsOA/mrmUxn+DSC3mDclnCTQQX
qbbsXJcopSXYjHR4U9BW14/CaKLkezS+AdNLPrtF135Jn4zVhSCzRcVYNruutqzp
PZEdgGB4vJw16+LsOjGSG0Np7CLZg1YRP2vfCKYEtyrY5/jfts7DRbPf5FJljhO3
w79xxo0dd0Sb1n1fEwIDAQAB
-----END PUBLIC KEY-----"""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def rsa_encrypt_dataagent(plaintext: str) -> str:
    try:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import padding
    except Exception as exc:
        raise RuntimeError("缺少 cryptography 依赖，无法执行问数系统账号密码登录") from exc
    public_key = serialization.load_pem_public_key(DATAAGENT_PUBLIC_KEY_PEM.encode())
    ciphertext = public_key.encrypt(str(plaintext).encode("utf-8"), padding.PKCS1v15())
    return base64.b64encode(ciphertext).decode()


def rsa_encrypt_with_key(plaintext: str, public_key: str) -> str:
    """用目标实例当前公布的公钥加密；支持 Base64 DER（/api/auth/publicKey 返回值）或 PEM。"""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import padding

    key = str(public_key or "").strip()
    if not key:
        return rsa_encrypt_dataagent(plaintext)
    if key.startswith("-----"):
        loaded = serialization.load_pem_public_key(key.encode())
    else:
        loaded = serialization.load_der_public_key(base64.b64decode(key))
    ciphertext = loaded.encrypt(str(plaintext).encode("utf-8"), padding.PKCS1v15())
    return base64.b64encode(ciphertext).decode()


async def fetch_login_public_key(client: httpx.AsyncClient, base_url: str) -> tuple[str, str]:
    """Return the instance key and its optional short-lived login challenge."""
    for path in ("/api/auth/publicKey", "/api/sso/publicKey", "/sso/publicKey"):
        try:
            response = await client.get(smartqa_join_url(base_url, path), params={"purpose": "login"})
        except Exception:
            continue
        if response.status_code >= 400:
            continue
        try:
            payload = response.json()
        except Exception:
            continue
        data = payload.get("data") if isinstance(payload, dict) else None
        key = data.get("publicKey") if isinstance(data, dict) else data
        if isinstance(key, str) and len(key) > 100:
            challenge = data.get("challenge") if isinstance(data, dict) else None
            return key.strip(), challenge if isinstance(challenge, str) else ""
    return "", ""


def _challenge_login_body(public_key: str, credentials: dict[str, str]) -> dict[str, Any]:
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    if public_key.startswith("-----BEGIN"):
        rsa_key = serialization.load_pem_public_key(public_key.encode("ascii"))
    else:
        rsa_key = serialization.load_der_public_key(base64.b64decode(public_key))
    key = AESGCM.generate_key(bit_length=256)
    iv = secrets.token_bytes(12)
    wrapped = rsa_key.encrypt(key, padding.OAEP(
        mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None,
    ))
    contents = AESGCM(key).encrypt(iv, json.dumps(credentials, ensure_ascii=False).encode("utf-8"), None)
    return {"envelope": {name: base64.b64encode(value).decode("ascii")
                         for name, value in (("wrappedKey", wrapped), ("iv", iv), ("contents", contents))}}


def smartqa_join_url(base: str, path: str) -> str:
    return f"{base.rstrip('/')}/{str(path or '').lstrip('/')}"


def smartqa_endpoint_base(endpoint: str) -> str:
    parsed = urlparse((endpoint or "").rstrip("/"))
    if not parsed.scheme or not parsed.hostname:
        raise ValueError("问数系统目标 endpoint 格式不正确")
    netloc = parsed.hostname
    if parsed.port:
        netloc = f"{netloc}:{parsed.port}"
    return f"{parsed.scheme}://{netloc}"


def smartqa_url_candidates(
    endpoint: str,
    auth: dict[str, Any],
    config_keys: tuple[str, ...],
    default_paths: tuple[str, ...],
) -> list[str]:
    base = smartqa_endpoint_base(endpoint)
    candidates: list[str] = []
    for key in config_keys:
        value = str(auth.get(key) or "").strip()
        if not value:
            continue
        if value.startswith(("http://", "https://")):
            candidates.append(value)
        else:
            candidates.append(smartqa_join_url(base, value))
    api_bases = [
        str(auth.get(key) or "").strip()
        for key in (
            "api_base",
            "apiBase",
            "base_path",
            "basePath",
            "proxy_base",
            "proxyBase",
            "bff_base",
            "bffBase",
        )
        if str(auth.get(key) or "").strip()
    ]
    for api_base in api_bases:
        for path in default_paths:
            api_path = str(path or "").lstrip("/")
            if api_path.startswith("api/"):
                api_path = api_path[4:]
            candidates.append(smartqa_join_url(smartqa_join_url(base, api_base), api_path))
    for path in default_paths:
        candidates.append(smartqa_join_url(base, path))
    seen: set[str] = set()
    return [url for url in candidates if not (url in seen or seen.add(url))]


def smartqa_strip_api_prefix(path: str) -> str:
    api_path = str(path or "").lstrip("/")
    if api_path.startswith("api/"):
        api_path = api_path[4:]
    return f"/{api_path.lstrip('/')}"


def is_smartqa_frontend_proxy_path(value: str) -> bool:
    path = urlparse(str(value or "")).path.rstrip("/")
    return path == "/data-agent" or path.startswith("/data-agent/") or path == "/api/data-query" or path.startswith("/api/data-query/")


def smartqa_business_access_mode(auth: dict[str, Any] | None) -> str:
    auth = auth or {}
    raw_mode = str(auth.get("business_access_mode") or "").strip().lower()
    if not raw_mode:
        # Direct calls to this low-level helper keep the previous strict contract.
        # Runtime target loading explicitly injects ``auto`` for new target configs.
        raw_mode = "direct"
    if raw_mode not in SMARTQA_BUSINESS_ACCESS_MODES:
        raise ValueError("问数系统业务访问方式无效")
    return raw_mode


def normalize_smartqa_proxy_base(value: Any) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    parsed = urlparse(raw)
    if parsed.scheme or parsed.netloc or parsed.query or parsed.fragment:
        raise ValueError("问数前端代理前缀必须是以 / 开头的相对路径")
    normalized = f"/{parsed.path.strip('/')}" if parsed.path.strip("/") else ""
    if not normalized:
        raise ValueError("问数前端代理前缀不能为空")
    return normalized


def smartqa_runtime_auth(
    config: dict[str, Any] | None,
    auth_config: dict[str, Any] | None,
) -> dict[str, Any]:
    runtime_config = normalize_runtime_auth_config(config or {})
    runtime_auth = {
        **runtime_config,
        **normalize_runtime_auth_config(auth_config or {}),
    }
    runtime_auth["business_access_mode"] = str(runtime_config.get("business_access_mode") or "auto").strip().lower()
    runtime_auth["backend_url"] = str(runtime_config.get("backend_url") or "").strip()
    runtime_auth["resolved_business_access_mode"] = str(runtime_config.get("resolved_business_access_mode") or "").strip().lower()
    runtime_auth["business_proxy_base"] = str(runtime_config.get("business_proxy_base") or "").strip()
    return runtime_auth


def smartqa_business_roots(endpoint: str, auth: dict[str, Any] | None = None) -> list[dict[str, str]]:
    auth = auth or {}
    mode = smartqa_business_access_mode(auth)
    frontend_base = smartqa_endpoint_base(endpoint)
    backend_url = str(auth.get("backend_url") or "").strip().rstrip("/")
    direct_roots: list[dict[str, str]] = []
    if backend_url:
        if is_smartqa_frontend_proxy_path(backend_url):
            raise ValueError("问数后端地址不能使用前端代理路径，请填写业务后端地址")
        direct_roots.append({
            "access_mode": "direct",
            "base_url": smartqa_endpoint_base(backend_url),
            "proxy_base": "",
        })

    configured_proxy = normalize_smartqa_proxy_base(auth.get("business_proxy_base")) if auth.get("business_proxy_base") else ""
    proxy_bases = list(dict.fromkeys([configured_proxy, *SMARTQA_DEFAULT_PROXY_BASES]))
    proxy_roots = [
        {
            "access_mode": "frontend_proxy",
            "base_url": smartqa_join_url(frontend_base, proxy_base),
            "proxy_base": proxy_base,
        }
        for proxy_base in proxy_bases
        if proxy_base
    ]

    if mode == "direct":
        if not direct_roots:
            raise ValueError("问数系统目标缺少业务后端地址，请在目标配置中填写问数后端地址")
        return direct_roots
    if mode == "frontend_proxy":
        return proxy_roots

    resolved_mode = str(auth.get("resolved_business_access_mode") or "").strip().lower()
    if resolved_mode == "frontend_proxy":
        return [*proxy_roots, *direct_roots]
    return [*direct_roots, *proxy_roots]


def resolve_smartqa_push_host(endpoint: str, auth: dict[str, Any] | None = None) -> str:
    roots = smartqa_business_roots(endpoint, auth)
    if not roots:
        raise ValueError("问数系统没有可用的业务访问地址")
    return roots[0]["base_url"]


def smartqa_business_resolution(
    endpoint: str,
    auth: dict[str, Any] | None,
    resolved_url: str,
) -> dict[str, str]:
    normalized_url = str(resolved_url or "").rstrip("/")
    for root in smartqa_business_roots(endpoint, auth):
        base_url = root["base_url"].rstrip("/")
        if normalized_url == base_url or normalized_url.startswith(f"{base_url}/"):
            return dict(root)
    raise ValueError(f"无法识别问数系统业务通道：{resolved_url}")


def smartqa_business_url_candidates(
    endpoint: str,
    auth: dict[str, Any],
    config_keys: tuple[str, ...],
    default_paths: tuple[str, ...],
) -> list[str]:
    candidates: list[str] = []
    frontend_base = smartqa_endpoint_base(endpoint)
    for root in smartqa_business_roots(endpoint, auth):
        business_base = root["base_url"]
        for key in config_keys:
            value = str(auth.get(key) or "").strip()
            if not value:
                continue
            if value.startswith(("http://", "https://")):
                normalized_value = value.rstrip("/")
                if normalized_value == business_base or normalized_value.startswith(f"{business_base.rstrip('/')}/"):
                    candidates.append(value)
                continue
            if is_smartqa_frontend_proxy_path(value):
                if root["access_mode"] == "frontend_proxy":
                    absolute_value = smartqa_join_url(frontend_base, value)
                    if absolute_value == business_base or absolute_value.startswith(f"{business_base.rstrip('/')}/"):
                        candidates.append(absolute_value)
                continue
            candidates.append(smartqa_join_url(business_base, value))

        api_bases = [
            str(auth.get(key) or "").strip()
            for key in ("api_base", "apiBase", "base_path", "basePath")
            if str(auth.get(key) or "").strip()
            and not is_smartqa_frontend_proxy_path(str(auth.get(key) or ""))
        ]
        for api_base in api_bases:
            for path in default_paths:
                candidates.append(smartqa_join_url(smartqa_join_url(business_base, api_base), smartqa_strip_api_prefix(path)))

        for path in default_paths:
            normalized_path = smartqa_strip_api_prefix(path)
            if root["access_mode"] == "frontend_proxy":
                business_paths = (normalized_path,)
            else:
                prefer_normalized_backend_path = business_base != frontend_base
                business_paths = (normalized_path, path) if prefer_normalized_backend_path else (path, normalized_path)
            for business_path in business_paths:
                candidates.append(smartqa_join_url(business_base, business_path))
    seen: set[str] = set()
    return [url for url in candidates if not (url in seen or seen.add(url))]


def prefer_smartqa_endpoint_error(errors: list[str]) -> str:
    if not errors:
        return ""
    plain_http_noise = "plain HTTP request was sent to HTTPS port"
    for error in errors:
        if error.startswith("https://") and plain_http_noise not in error:
            return error
    return errors[-1]


def smartqa_request_headers(tk: str, user: dict[str, Any] | None = None) -> dict[str, str]:
    headers = {
        "Content-Type": "application/json",
        "X-Requested-With": "XMLHttpRequest",
        "tk": str(tk or ""),
    }
    if isinstance(user, dict):
        domain_id = user.get("domainId") or user.get("domain_id")
        if domain_id not in (None, ""):
            headers["x-domain-id"] = str(domain_id)
        user_id = (
            user.get("userId")
            or user.get("user_id")
            or user.get("id")
            or user.get("loginCode")
            or user.get("userName")
        )
        if user_id not in (None, ""):
            headers["x-user-id"] = str(user_id)
        user_name = user.get("userName") or user.get("loginCode")
        if user_name not in (None, ""):
            headers["x-user-name"] = str(user_name)
    return headers


def explicit_smartqa_domain_id(auth: dict[str, Any] | None) -> str:
    """目标配置里显式指定的问数业务域 ID。"""

    auth = auth or {}
    for key in ("domain_id", "domainId", "smartqa_domain_id"):
        value = auth.get(key)
        if value not in (None, ""):
            return str(value).strip()
    return ""


def smartqa_login_domain_candidates(payload: dict[str, Any]) -> list[dict[str, str]]:
    """解析 ``doLogin`` 的 ``requiresDomainSelection`` 响应，返回 ``[{id, name}]``。

    新版本（Ontomato 4.0）登录若不带 ``domainId``，只校验账号密码并回可选域清单
    （``success=true`` + ``requiresDomainSelection=true``，**没有 tk**）；旧版本直接签发 tk。
    """

    data = payload.get("data") if isinstance(payload, dict) and isinstance(payload.get("data"), dict) else {}
    raw = data.get("domains")
    rows: list[dict[str, str]] = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        domain_id = item.get("id") if item.get("id") is not None else item.get("domainId")
        normalized = "" if domain_id is None else str(domain_id).strip()
        if not normalized:
            continue
        rows.append({
            "id": normalized,
            "name": str(item.get("name") or item.get("domainName") or "").strip(),
        })
    return rows


def select_smartqa_login_domain(
    domains: list[dict[str, str]],
    auth: dict[str, Any] | None,
) -> tuple[str, list[dict[str, str]]]:
    """在"需要选域"时挑一个域：先按配置的域名匹配，再退到唯一域。

    多域且无法判定时**绝不猜**：把数据同步进错误的业务域比直接报错更糟。
    """

    wanted = str((auth or {}).get("domain_name") or (auth or {}).get("domainName") or "").strip()
    if wanted:
        for row in domains:
            if row.get("name") == wanted:
                return row["id"], domains
    if len(domains) == 1:
        return domains[0]["id"], domains
    return "", domains


def smartqa_domain_selection_error(domains: list[dict[str, str]]) -> str:
    visible = "、".join(
        f"{row.get('name') or '未命名'}({row.get('id')})" for row in domains[:8]
    ) or "无"
    return (
        "问数系统要求先选择业务域（requiresDomainSelection）："
        f"该账号可选业务域 {visible}；请在目标配置中填写业务域 ID（domain_id）后重试"
    )


def _session_with_domain_id(session: dict[str, Any], domain_id: str) -> dict[str, Any]:
    """把本次登录实际使用的域 ID 写进 session.user，供后续业务请求带 x-domain-id。"""

    normalized = str(domain_id or "").strip()
    if not normalized:
        return session
    user = session.get("user") if isinstance(session.get("user"), dict) else {}
    return {**session, "user": {**user, "domainId": normalized}}


def _session_from_login_response(
    response: httpx.Response,
    payload: dict[str, Any],
) -> dict[str, Any]:
    data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
    token = (
        response.cookies.get("tk")
        or data.get("tk")
        or data.get("token")
        or payload.get("tk")
        or payload.get("token")
    )
    user = data.get("user") or payload.get("user") or {}
    return {"tk": str(token or ""), "user": user if isinstance(user, dict) else {}}


async def _smartqa_login_attempt(
    client: httpx.AsyncClient,
    url: str,
    *,
    username: str,
    password: str,
    domain_id: str = "",
) -> dict[str, Any]:
    """一次 ``POST {服务地址}/api/auth/doLogin``（RSA loginCode/password + 可选 domainId）。

    老版本（dataagent）不带 ``domainId`` 也签发 tk，且忽略传入的 ``domainId``；
    新版本（Ontomato 4.0）必须带 ``domainId`` 才有 tk，否则回可选域清单。
    所以只在确实拿到域 ID 时才提交该字段。
    """

    normalized_domain = str(domain_id or "").strip()
    for attempt in range(2):
        login_key, challenge = await fetch_login_public_key(client, smartqa_endpoint_base(url))
        body: dict[str, Any] = {"loginCode": str(username), "password": str(password)}
        if normalized_domain:
            body["domainId"] = normalized_domain
        if challenge:
            body = _challenge_login_body(login_key, {**body, "challenge": challenge})
        else:
            encrypt = (lambda value: rsa_encrypt_with_key(value, login_key)) if login_key else rsa_encrypt_dataagent
            body.update(loginCode=encrypt(body["loginCode"]), password=encrypt(body["password"]))
        response = await client.post(
            url,
            json=body,
            headers={
                "Content-Type": "application/json",
                "X-Requested-With": "XMLHttpRequest",
            },
        )
        if attempt or not response.is_success or "AUTH_KEY_EXPIRED" not in response.text:
            break
        try:
            expired = response.json()
        except ValueError:
            break
        if not isinstance(expired, dict) or expired.get("success") is not False or expired.get("data") != "AUTH_KEY_EXPIRED":
            break
    if response.status_code in {301, 302, 303, 307, 308}:
        return {
            "session": None,
            "requires_domain_selection": False,
            "domains": [],
            "server_message": "",
            "error": f"问数系统登录被重定向到 {response.headers.get('location') or response.url}",
        }
    if response.status_code >= 500:
        response.raise_for_status()
    try:
        payload = response.json()
    except Exception:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    session = _session_from_login_response(response, payload)
    data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
    requires_domain_selection = (
        data.get("requiresDomainSelection") is True
        or payload.get("requiresDomainSelection") is True
    )
    # HTTP 200 + success:false（问数的失败惯例）必须当失败；只认"有 tk 且未要求选域"。
    if (
        session["tk"]
        and payload.get("success") is not False
        and not requires_domain_selection
        and (response.status_code < 400 or payload.get("success") is True)
    ):
        return {
            "session": session,
            "requires_domain_selection": False,
            "domains": [],
            "server_message": "",
            "error": "",
        }
    return {
        "session": None,
        "requires_domain_selection": requires_domain_selection,
        "domains": smartqa_login_domain_candidates(payload),
        # HTTP 2xx + message = 目标系统明确拒绝了这次登录（例如"用户名或密码错误"），
        # 这个原因比后面明文回退接口的噪声有用得多。
        "server_message": (
            str(payload.get("message") or "").strip() if response.status_code < 400 else ""
        ),
        "error": f"{url}: {payload.get('message') or payload or response.text[:200]}",
    }


# 问数系统（尤其客户 4.0 部署）偶发把连接掐掉/握手失败：这类错误值得重试，
# 且报错时必须把真实原因带出来，不能被后面明文回退接口的"缺少有效令牌"盖掉。
TRANSIENT_LOGIN_TOKENS = (
    "server disconnected",
    "connection reset",
    "remotedisconnected",
    "remoteprotocolerror",
    "connecterror",
    "timeout",
    "timed out",
    "temporarily",
    "i/o error",
)


def is_transient_smartqa_error(error: Exception | str) -> bool:
    if isinstance(error, httpx.TransportError):
        return True
    message = str(error or "").casefold()
    return any(token in message for token in TRANSIENT_LOGIN_TOKENS)


async def _smartqa_login_attempt_with_retries(
    client: httpx.AsyncClient,
    url: str,
    *,
    username: str,
    password: str,
    domain_id: str = "",
    retries: int = 2,
) -> tuple[dict[str, Any] | None, str]:
    """登录一次；只在**传输类**错误上重试（登录是幂等的只读动作）。"""

    error = ""
    for index in range(retries + 1):
        try:
            attempt = await _smartqa_login_attempt(
                client,
                url,
                username=username,
                password=password,
                domain_id=domain_id,
            )
            return attempt, ""
        except Exception as exc:  # noqa: BLE001
            error = f"{url}: {exc}"
            if index < retries and is_transient_smartqa_error(exc):
                await asyncio.sleep(0.8 * (index + 1))
                continue
            return None, error
    return None, error


async def get_smartqa_session(
    endpoint: str,
    auth: dict[str, Any],
    client: httpx.AsyncClient,
) -> dict[str, Any]:
    tk = auth.get("tk") or auth.get("token") or auth.get("cookie_tk")
    if tk:
        user: dict[str, Any] = {}
        domain_id = auth.get("domain_id") or auth.get("domainId")
        if domain_id not in (None, ""):
            user["domainId"] = str(domain_id)
        return {"tk": str(tk), "user": user}

    username = auth.get("username") or auth.get("user")
    password = auth.get("password") or auth.get("pwd")
    company = auth.get("company") or "wecise"
    if not username or not password:
        raise ValueError("问数系统发布目标缺少 tk/token，且没有可用于登录的用户名密码")

    last_error = ""
    domain_selection_error = ""
    credential_error = ""
    transport_error = ""
    configured_domain_id = explicit_smartqa_domain_id(auth)
    login_urls = smartqa_url_candidates(
        endpoint,
        auth,
        ("login_url", "loginUrl", "auth_url", "authUrl"),
        ("/v1/sso/doLogin", "/sso/doLogin", "/api/auth/doLogin"),
    )
    if auth.get("legacy_login_path"):
        login_urls.append(
            smartqa_join_url(smartqa_endpoint_base(endpoint), str(auth["legacy_login_path"]))
        )
    for login_url in login_urls:
        attempt, error = await _smartqa_login_attempt_with_retries(
            client,
            login_url,
            username=str(username),
            password=str(password),
            domain_id=configured_domain_id,
        )
        if attempt is None:
            last_error = error
            if not transport_error and is_transient_smartqa_error(error):
                transport_error = error
            continue
        if attempt["session"]:
            return _session_with_domain_id(attempt["session"], configured_domain_id)
        if attempt["requires_domain_selection"]:
            chosen_domain_id, domains = select_smartqa_login_domain(attempt["domains"], auth)
            if chosen_domain_id and chosen_domain_id != configured_domain_id:
                retry_attempt, retry_error = await _smartqa_login_attempt_with_retries(
                    client,
                    login_url,
                    username=str(username),
                    password=str(password),
                    domain_id=chosen_domain_id,
                )
                if retry_attempt is not None and retry_attempt["session"]:
                    return _session_with_domain_id(retry_attempt["session"], chosen_domain_id)
                last_error = retry_error or (retry_attempt or {}).get("error", "")
                continue
            last_error = smartqa_domain_selection_error(domains)
            domain_selection_error = last_error
            continue
        last_error = attempt["error"]
        if attempt.get("server_message") and not credential_error:
            credential_error = str(attempt["server_message"])

    api_login_urls = smartqa_url_candidates(
        endpoint,
        auth,
        ("api_login_url", "apiLoginUrl"),
        (str(auth.get("api_login_path") or "/api/login"),),
    )
    for api_login_url in api_login_urls:
        try:
            response = await client.post(
                api_login_url,
                json={"username": username, "password": password, "company": company},
                headers={"Content-Type": "application/json"},
            )
            if response.status_code in {301, 302, 303, 307, 308}:
                last_error = f"问数系统登录被重定向到 {response.headers.get('location') or response.url}"
                continue
            if response.status_code >= 500:
                response.raise_for_status()
            try:
                payload = response.json()
            except Exception:
                payload = {}
            session = _session_from_login_response(response, payload)
            if session["tk"] and (response.status_code < 400 or payload.get("success")):
                return session
            last_error = f"{api_login_url}: {payload.get('message') or payload or response.text[:200]}"
        except Exception as exc:
            last_error = f"{api_login_url}: {exc}"
    # 报错优先级：需要选域 > 账号密码被明确拒绝 > 传输类错误 > 明文回退接口的噪声。
    raise ValueError(
        domain_selection_error
        or (f"问数系统登录失败：{credential_error}" if credential_error else "")
        or (f"问数系统登录连接异常：{transport_error}" if transport_error else "")
        or last_error
        or "无法通过用户名密码获取问数系统 tk"
    )


async def list_smartqa_login_domains(
    endpoint: str,
    auth: dict[str, Any],
    client: httpx.AsyncClient,
) -> dict[str, Any]:
    """列出**该账号在这套问数系统上可选的业务域**（只读探询，绝不回传 tk）。

    问数按「用户名 + 域」区分成员：同一个用户名被加进多个域，这个账号就有多个域，
    同步前必须让人选定落到哪个域。取数口径（都不需要 superAdmin 权限）：

    1. 新版本（Ontomato 4.0）：不带 ``domainId`` 登录 → ``requiresDomainSelection`` + ``domains``；
    2. 老版本：登录直接签发 tk，账号只属于一个域（带在 ``user.domainId`` 上）；
    3. 超管这类**不属于任何域**的账号（新版本直接给 tk 且没有域）→ 退回 ``/domain/list``
       （该接口要求 superAdmin，正好是这类账号）。
    """

    username = auth.get("username") or auth.get("user")
    password = auth.get("password") or auth.get("pwd")
    if not username or not password:
        raise ValueError(
            "读取问数可选业务域需要登录账户与密码"
            "（编辑已保存目标时密码可留空，由服务端沿用已保存值；新增目标必须填写）"
        )

    tk = auth.get("tk") or auth.get("token") or auth.get("cookie_tk")
    if tk:
        rows = await _smartqa_domain_rows_with_token(endpoint, auth, client, str(tk))
        return {"items": rows, "source": "domain_list", "requires_domain_selection": False}

    last_error = ""
    login_urls = smartqa_url_candidates(
        endpoint,
        auth,
        ("login_url", "loginUrl", "auth_url", "authUrl"),
        ("/v1/sso/doLogin", "/sso/doLogin", "/api/auth/doLogin"),
    )
    for login_url in login_urls:
        try:
            attempt = await _smartqa_login_attempt(
                client,
                login_url,
                username=str(username),
                password=str(password),
            )
            if attempt["requires_domain_selection"]:
                return {
                    "items": attempt["domains"],
                    "source": "login_selection",
                    "requires_domain_selection": True,
                }
            session = attempt["session"]
            if not session:
                last_error = attempt["error"]
                continue
            user = session.get("user") if isinstance(session.get("user"), dict) else {}
            domain_id = str(user.get("domainId") or user.get("domain_id") or "").strip()
            if domain_id:
                return {
                    "items": [{
                        "id": domain_id,
                        "name": str(user.get("domainName") or user.get("domain_name") or "").strip(),
                    }],
                    "source": "login_user",
                    "requires_domain_selection": False,
                }
            rows = await _smartqa_domain_rows_with_token(endpoint, auth, client, session["tk"])
            return {
                "items": rows,
                "source": "domain_list",
                "requires_domain_selection": False,
            }
        except Exception as exc:
            last_error = f"{login_url}: {exc}"
    raise ValueError(last_error or "无法读取该账号在问数系统的可选业务域")


async def _smartqa_domain_rows_with_token(
    endpoint: str,
    auth: dict[str, Any],
    client: httpx.AsyncClient,
    tk: str,
) -> list[dict[str, str]]:
    """用已有 tk 调 ``/domain/list``（要求 superAdmin）并归一化成 ``[{id, name}]``。"""

    from .domains import normalize_domain_rows

    body, _url = await smartqa_post_json_via_candidates(
        endpoint,
        auth,
        client,
        tk,
        path="/domain/list",
        payload={},
    )
    return [
        {"id": row["id"], "name": row.get("name") or ""}
        for row in normalize_domain_rows(body)
        if row.get("id")
    ]


async def get_smartqa_token(
    endpoint: str,
    auth: dict[str, Any],
    client: httpx.AsyncClient,
) -> str:
    return (await get_smartqa_session(endpoint, auth, client))["tk"]


async def probe_smartqa_business_channel(
    endpoint: str,
    auth: dict[str, Any],
    client: httpx.AsyncClient,
    tk: str,
) -> tuple[dict[str, Any], str]:
    """用不改变业务数据的接口确认业务通道可用，返回 ``(响应体, 命中的业务地址)``。

    按版本能力依次试：

    1. ``/bussinessterm/getall``——老版本的业务术语列表；新版本（Ontomato 4.0）已移除该接口，代理回 HTTP 500；
    2. ``/admin/getSchema``——新老都在、且就是同步使用的 schema 接口；4.0 上必须有域上下文
       （超管这类无域账号会因内部 upsert 缺列而 ``success:false``）；
    3. ``/domain/list``——最后兜底，验证"已登录且业务通道可达"（超管账号本来就用它做域管理）。
    """

    errors: list[str] = []
    try:
        return await smartqa_post_json_via_candidates(
            endpoint,
            auth,
            client,
            tk,
            path="/bussinessterm/getall",
            payload={},
        )
    except Exception as exc:
        errors.append(str(exc))

    user = auth.get("_smartqa_login_user") if isinstance(auth.get("_smartqa_login_user"), dict) else {}
    urls = smartqa_business_url_candidates(
        endpoint,
        auth,
        ("get_schema_url", "getSchemaUrl", "schema_url", "schemaUrl"),
        SMARTQA_SCHEMA_PROBE_PATHS,
    )
    for url in urls:
        try:
            response = await client.get(
                str(httpx.URL(url).copy_add_param("tk", tk)),
                headers=smartqa_request_headers(tk, user),
            )
            if response.status_code == 404:
                errors.append(f"{url}: HTTP 404")
                continue
            try:
                body = response.json()
            except Exception as exc:
                raise ValueError(
                    f"{url}: 问数系统返回非 JSON 响应: HTTP {response.status_code} {response.text[:200]}"
                ) from exc
            if not smartqa_response_ok(response, body):
                raise ValueError(f"{url}: HTTP {response.status_code} {str(body)[:200]}")
            return body, url
        except Exception as exc:
            errors.append(str(exc))

    try:
        return await smartqa_post_json_via_candidates(
            endpoint,
            auth,
            client,
            tk,
            path="/domain/list",
            payload={},
        )
    except Exception as exc:
        errors.append(str(exc))
    raise ValueError("；".join(errors) or "问数系统业务接口不可用")


async def test_smartqa_target(
    endpoint: str,
    auth_config: dict[str, Any],
    config: dict[str, Any],
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[bool, str, dict[str, str] | None]:
    auth = smartqa_runtime_auth(config, auth_config)
    endpoint_candidates = http_endpoint_candidates(endpoint)
    if not endpoint_candidates:
        return False, "问数系统服务地址不能为空", None
    last_error = ""
    endpoint_errors: list[str] = []
    client_kwargs: dict[str, Any] = {
        "timeout": 20.0,
        "verify": False,
        "follow_redirects": False,
    }
    if transport is not None:
        client_kwargs["transport"] = transport
    async with httpx.AsyncClient(**client_kwargs) as client:
        for candidate_endpoint in endpoint_candidates:
            try:
                runtime_auth = dict(auth)
                session = await get_smartqa_session(candidate_endpoint, runtime_auth, client)
                if session.get("user"):
                    runtime_auth["_smartqa_login_user"] = session["user"]
                _body, resolved_url = await probe_smartqa_business_channel(
                    candidate_endpoint,
                    runtime_auth,
                    client,
                    session["tk"],
                )
                resolution = smartqa_business_resolution(candidate_endpoint, runtime_auth, resolved_url)
                return True, "问数系统业务通道连接成功", resolution
            except Exception as exc:
                last_error = f"{candidate_endpoint}: {exc}"
                endpoint_errors.append(last_error)
    return False, prefer_smartqa_endpoint_error(endpoint_errors) or last_error or "问数系统认证信息不足", None


def smartqa_response_ok(response: httpx.Response, payload: dict[str, Any]) -> bool:
    if response.status_code < 200 or response.status_code >= 300:
        return False
    if payload.get("success") is False:
        return False
    status = str(payload.get("status") or "").strip().lower()
    if status and status not in {"ok", "success", "completed"}:
        return False
    code = payload.get("code")
    return code is None or str(code) in {"0", "200"}


def normalize_smartqa_schema_response(payload: dict[str, Any]) -> dict[str, Any]:
    """归一化 getSchema/setSchema 回读响应为 ontomap。"""
    value: Any = payload.get("data", payload) if isinstance(payload, dict) else payload
    for _ in range(4):
        if isinstance(value, dict) and isinstance(value.get("jsonrule"), dict):
            value = value["jsonrule"]
            break
        if isinstance(value, dict) and ("classDefs" in value or "classList" in value or "relationshipDefs" in value):
            break
        if not isinstance(value, dict):
            break
        nested = next((value.get(key) for key in ("schema", "jsonRule", "json_rule", "result", "data") if value.get(key) is not None), None)
        if nested is None:
            break
        value = nested
    if not isinstance(value, dict) or not isinstance(value.get("classDefs"), list):
        raise ValueError("问数系统未返回有效 ontomap")
    return {
        "datasetDesc": value.get("datasetDesc") or value.get("dataset_desc") or "",
        "classList": list(value.get("classList") or []),
        "classDefs": list(value.get("classDefs") or []),
        "relationshipDefs": dict(value.get("relationshipDefs") or {}),
    }


def _jsonrule_text(value: Any) -> str:
    return str(value or "").strip()


def _jsonrule_type(value: Any) -> str:
    raw = _jsonrule_text(value).lower().split("(", 1)[0].strip()
    return {
        "string": "varchar",
        "char": "varchar",
        "text": "text",
        "integer": "int",
        "smallint": "int",
        "long": "bigint",
        "number": "double",
        "float": "double",
        "decimal": "double",
        "numeric": "double",
        "datetime": "timestamp",
        "bool": "boolean",
    }.get(raw, raw)


def _jsonrule_bool(value: Any, *, default: bool) -> bool:
    if value is None or value == "":
        return default
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return bool(value)


def _jsonrule_semantic_projection(jsonrule: dict[str, Any]) -> dict[str, dict[str, Any]]:
    class_list = {
        _jsonrule_text(item)
        for item in list(jsonrule.get("classList") or [])
        if _jsonrule_text(item)
    }
    objects: dict[str, Any] = {}
    attributes: dict[str, Any] = {}
    relationships: dict[str, Any] = {}

    for class_def in list(jsonrule.get("classDefs") or []):
        if not isinstance(class_def, dict):
            continue
        class_name = _jsonrule_text(class_def.get("name") or class_def.get("className"))
        if not class_name:
            continue
        objects[class_name] = {
            "show_name": _jsonrule_text(class_def.get("showName") or class_def.get("show_name")),
            "description": _jsonrule_text(class_def.get("desc") or class_def.get("description")),
        }
        for attr in list(class_def.get("attrs") or class_def.get("attributes") or []):
            if not isinstance(attr, dict):
                continue
            attr_name = _jsonrule_text(attr.get("name") or attr.get("fieldName"))
            if not attr_name:
                continue
            attributes[f"{class_name}.{attr_name}"] = {
                "type": _jsonrule_type(attr.get("type") or attr.get("dataType")),
                "show_name": _jsonrule_text(attr.get("showName") or attr.get("show_name")),
                "description": _jsonrule_text(attr.get("desc") or attr.get("description")),
                "business_key": _jsonrule_bool(attr.get("bizzKey"), default=False),
                "enabled": _jsonrule_bool(attr.get("enable"), default=True),
            }

    raw_relationships = jsonrule.get("relationshipDefs") or {}
    relationship_items = raw_relationships.items() if isinstance(raw_relationships, dict) else []
    for raw_key, definition in relationship_items:
        if not isinstance(definition, dict):
            continue
        relation_name = _jsonrule_text(definition.get("relationType") or raw_key)
        if not relation_name:
            continue
        projection = {
            "from_class": _jsonrule_text(definition.get("fromClass") or definition.get("from_class")),
            "to_class": _jsonrule_text(definition.get("toClass") or definition.get("to_class")),
            "description": _jsonrule_text(definition.get("desc") or definition.get("description")),
        }
        # 问数端回读时会为可选连接字段补空字符串，而本地 ontomap 通常不输出这两个键。
        # 空值不构成受治理语义差异；只有实际声明了连接字段时才参与回读比较，避免把
        # “缺省”和“空值”误判成整批关系结构不一致。
        from_field = _jsonrule_text(definition.get("fromField") or definition.get("from_field"))
        to_field = _jsonrule_text(definition.get("toField") or definition.get("to_field"))
        if from_field:
            projection["from_field"] = from_field
        if to_field:
            projection["to_field"] = to_field
        relationships[relation_name] = projection

    return {
        "class_list": class_list,
        "objects": objects,
        "attributes": attributes,
        "relationships": relationships,
    }


def verify_jsonrule_readback(
    expected_jsonrule: dict[str, Any],
    remote_jsonrule: dict[str, Any],
) -> dict[str, Any]:
    """比较发布 ontomap 与远端回读的受治理语义，不受数组顺序影响。"""
    expected = _jsonrule_semantic_projection(expected_jsonrule)
    remote = _jsonrule_semantic_projection(remote_jsonrule)
    differences: list[dict[str, str]] = []
    labels = {
        "objects": "对象",
        "attributes": "属性",
        "relationships": "关系",
    }
    for identity in sorted(expected["class_list"] - remote["class_list"]):
        differences.append({
            "group": "objects",
            "kind": "missing",
            "identity": identity,
            "message": f"对象清单缺少 {identity}",
        })
    for identity in sorted(remote["class_list"] - expected["class_list"]):
        differences.append({
            "group": "objects",
            "kind": "unexpected",
            "identity": identity,
            "message": f"对象清单出现未发布的 {identity}",
        })
    for group in ("objects", "attributes", "relationships"):
        expected_items = expected[group]
        remote_items = remote[group]
        for identity in sorted(expected_items.keys() - remote_items.keys()):
            differences.append({
                "group": group,
                "kind": "missing",
                "identity": identity,
                "message": f"缺少{labels[group]} {identity}",
            })
        for identity in sorted(remote_items.keys() - expected_items.keys()):
            differences.append({
                "group": group,
                "kind": "unexpected",
                "identity": identity,
                "message": f"出现未发布的{labels[group]} {identity}",
            })
        for identity in sorted(expected_items.keys() & remote_items.keys()):
            if expected_items[identity] != remote_items[identity]:
                differences.append({
                    "group": group,
                    "kind": "changed",
                    "identity": identity,
                    "message": f"{labels[group]} {identity} 的类型、名称、说明或结构与发布内容不一致",
                })
    return {
        "matched": not differences,
        "counts": {
            "objects": len(expected["objects"]),
            "attributes": len(expected["attributes"]),
            "relationships": len(expected["relationships"]),
        },
        "differences": differences,
    }


def _jsonrule_readback_error(report: dict[str, Any]) -> str:
    differences = list(report.get("differences") or [])
    visible = [str(item.get("message") or "").strip() for item in differences[:12]]
    suffix = f"；另有 {len(differences) - len(visible)} 项差异" if len(differences) > len(visible) else ""
    detail = "；".join(item for item in visible if item)
    return f"ontomap 回读校验失败：{detail}{suffix}。问数端未完整保存本次发布内容，请检查问数版本和接口日志后重试。"


async def fetch_jsonrule_with_token(
    endpoint: str,
    auth: dict[str, Any],
    client: httpx.AsyncClient,
    tk: str,
) -> dict[str, Any]:
    urls = smartqa_business_url_candidates(
        endpoint,
        auth,
        ("get_schema_url", "getSchemaUrl", "schema_url", "schemaUrl"),
        ("/api/admin/getSchema", "/admin/getSchema", "/api/admin/schema", "/admin/schema"),
    )
    last_error = ""
    user = auth.get("_smartqa_login_user") if isinstance(auth.get("_smartqa_login_user"), dict) else {}
    for url in urls:
        try:
            response = await client.get(
                str(httpx.URL(url).copy_add_param("tk", tk)),
                headers=smartqa_request_headers(tk, user),
            )
            if response.status_code in {405, 415}:
                response = await client.post(
                    str(httpx.URL(url).copy_add_param("tk", tk)),
                    json={},
                    headers=smartqa_request_headers(tk, user),
                )
            if response.status_code == 404:
                last_error = f"{url}: HTTP 404"
                continue
            body = response.json()
            if not smartqa_response_ok(response, body):
                raise ValueError(f"HTTP {response.status_code} {body}")
            return normalize_smartqa_schema_response(body)
        except Exception as exc:
            last_error = f"{url}: {exc}"
    raise ValueError(last_error or "问数系统 getSchema 接口不可用")


async def push_jsonrule_with_token(
    endpoint: str,
    auth: dict[str, Any],
    client: httpx.AsyncClient,
    tk: str,
    jsonrule: dict[str, Any],
) -> dict[str, Any]:
    last_error = ""
    push_urls = smartqa_business_url_candidates(
        endpoint,
        auth,
        ("set_schema_url", "setSchemaUrl", "push_url", "pushUrl"),
        ("/api/admin/setSchema", "/admin/setSchema"),
    )
    for push_url in push_urls:
        try:
            response = await client.post(
                str(httpx.URL(push_url).copy_add_param("tk", tk)),
                json=jsonrule,
                headers=smartqa_request_headers(
                    tk,
                    auth.get("_smartqa_login_user") if isinstance(auth.get("_smartqa_login_user"), dict) else {},
                ),
            )
            if response.status_code == 404:
                last_error = f"{push_url}: HTTP 404 {response.text[:200]}"
                continue
            try:
                payload = response.json()
            except Exception as exc:
                raise ValueError(f"问数系统返回非 JSON 响应: {response.text[:200]}") from exc
            if not smartqa_response_ok(response, payload):
                raise ValueError(f"问数系统 setSchema 返回失败: HTTP {response.status_code} {payload}")
            return payload
        except Exception as exc:
            last_error = f"{push_url}: {exc}"
    raise ValueError(last_error or "问数系统 setSchema 接口不可用")


def jsonrule_data_permission_fields(jsonrule: dict[str, Any]) -> list[dict[str, Any]]:
    classes: list[dict[str, Any]] = []
    for class_def in list(jsonrule.get("classDefs") or []):
        if not isinstance(class_def, dict):
            continue
        class_name = str(class_def.get("name") or class_def.get("className") or "").strip()
        if not class_name:
            continue
        fields = sorted({
            str(attr.get("name") or attr.get("fieldName") or "").strip()
            for attr in list(class_def.get("attrs") or class_def.get("attributes") or [])
            if isinstance(attr, dict) and str(attr.get("name") or attr.get("fieldName") or "").strip()
        })
        classes.append({"class_name": class_name, "fields": fields})
    return classes


def smartqa_permission_rows(payload: dict[str, Any]) -> list[dict[str, Any]]:
    value: Any = payload.get("data", payload)
    for _ in range(4):
        if isinstance(value, list):
            return [item for item in value if isinstance(item, dict)]
        if not isinstance(value, dict):
            return []
        nested = next(
            (value.get(key) for key in ("records", "list", "items", "rows", "data") if value.get(key) is not None),
            None,
        )
        if nested is None:
            return [value] if value.get("className") or value.get("class_name") else []
        value = nested
    return []


def smartqa_permission_map(row: dict[str, Any]) -> dict[str, Any]:
    permission = row.get("permission") or row.get("permissions") or {}
    if isinstance(permission, str):
        try:
            permission = json.loads(permission)
        except Exception:
            permission = {}
    if isinstance(permission, dict):
        return {str(key): value for key, value in permission.items() if str(key).strip()}
    if isinstance(permission, list):
        return {str(item): 1 for item in permission if str(item).strip()}
    return {}


def smartqa_permission_field_set(row: dict[str, Any]) -> set[str]:
    return {
        key
        for key, value in smartqa_permission_map(row).items()
        if value in {1, True, "1", "true"}
    }


def smartqa_row_id(row: dict[str, Any], *aliases: str) -> str:
    for key in ("id", *aliases):
        value = row.get(key)
        if value not in (None, ""):
            return str(value)
    return ""


def smartqa_post_id(row: dict[str, Any]) -> str:
    """Return the post ID, not a role-post relation ID."""

    for key in ("postId", "post_id", "id"):
        value = row.get(key)
        if value not in (None, ""):
            return str(value)
    return ""


def smartqa_collection_rows(payload: dict[str, Any]) -> list[dict[str, Any]]:
    return smartqa_permission_rows(payload)


async def smartqa_post_json_via_candidates(
    endpoint: str,
    auth: dict[str, Any],
    client: httpx.AsyncClient,
    tk: str,
    *,
    path: str,
    payload: dict[str, Any],
    config_keys: tuple[str, ...] = (),
    tolerate_not_found: bool = False,
) -> tuple[dict[str, Any], str]:
    urls = smartqa_business_url_candidates(endpoint, auth, config_keys, (path,))
    last_error = ""
    user = auth.get("_smartqa_login_user") if isinstance(auth.get("_smartqa_login_user"), dict) else {}
    for url in urls:
        try:
            response = await client.post(
                str(httpx.URL(url).copy_add_param("tk", tk)),
                json=payload,
                headers=smartqa_request_headers(tk, user),
            )
            if response.status_code == 404:
                last_error = f"{url}: HTTP 404"
                continue
            try:
                body = response.json()
            except Exception as exc:
                raise ValueError(f"{url}: 问数系统返回非 JSON 响应: HTTP {response.status_code} {response.text[:200]}") from exc
            if not smartqa_response_ok(response, body):
                raise ValueError(f"{url}: HTTP {response.status_code} {body}")
            return body, url
        except Exception as exc:
            last_error = str(exc)
    if tolerate_not_found:
        return {}, ""
    raise ValueError(last_error or f"问数系统接口不可用: {path}")


def explicit_data_permission_post_id(auth: dict[str, Any]) -> str:
    for key in (
        "data_permission_post_id",
        "dataPermissionPostId",
        "permission_post_id",
        "permissionPostId",
        "post_id",
        "postId",
    ):
        value = auth.get(key)
        if value not in (None, ""):
            return str(value)
    return ""


def explicit_data_permission_read_key(auth: dict[str, Any]) -> str:
    for key in (
        "data_permission_read_key",
        "dataPermissionReadKey",
        "permission_post_read_key",
        "permissionPostReadKey",
        "_smartqa_data_permission_read_key",
    ):
        value = str(auth.get(key) or "").strip()
        if value in {"id", "postId"}:
            return value
    return ""


def choose_data_permission_post_id(posts: list[dict[str, Any]]) -> str:
    candidates = smartqa_data_permission_post_ids(posts)
    return candidates[0] if candidates else ""


def smartqa_data_permission_post_ids(posts: list[dict[str, Any]]) -> list[str]:
    """Return ordered, de-duplicated data-permission post IDs.

    Older SmartQA versions expose posts through role-post relations, while
    newer versions may return both stale and current rows for the same role.
    Keep all candidates so the caller can validate them against the permission
    endpoint instead of trusting the first relation row.
    """

    typed = [
        post for post in posts
        if str(post.get("postType") or post.get("post_type") or "") == "2"
        and smartqa_post_id(post)
    ]
    name_tokens = ("data", "permission", "权限")
    named = [
        post for post in posts
        if smartqa_post_id(post)
        and any(token in str(post.get("postName") or post.get("post_name") or "").casefold() for token in name_tokens)
    ]
    ordered = [*typed, *named, *posts]
    result: list[str] = []
    seen: set[str] = set()
    for post in ordered:
        post_id = smartqa_post_id(post)
        if post_id and post_id not in seen:
            seen.add(post_id)
            result.append(post_id)
    return result


def _append_unique_post_ids(target: list[str], values: list[str]) -> None:
    seen = set(target)
    for value in values:
        if value and value not in seen:
            seen.add(value)
            target.append(value)


async def _resolve_smartqa_data_permission_post(
    endpoint: str,
    auth: dict[str, Any],
    client: httpx.AsyncClient,
    tk: str,
) -> tuple[str, dict[str, dict[str, Any]]]:
    """Resolve a usable post and return its already-read permissions.

    Role-post relations are retained for old deployments, but every candidate
    is verified through ``getAllDataPermissionByPostId``.  This is necessary
    for upgraded deployments where a legacy role and a current role can share
    the same name while exposing different post IDs.
    """

    candidates: list[str] = []
    explicit = explicit_data_permission_post_id(auth)
    if explicit:
        candidates.append(explicit)

    user = auth.get("_smartqa_login_user") if isinstance(auth.get("_smartqa_login_user"), dict) else {}
    user_roles = {
        str(role or "").strip().casefold()
        for role in (user.get("roles") or user.get("roleNames") or [])
        if str(role or "").strip()
    }
    if user_roles:
        try:
            roles_body, _url = await smartqa_post_json_via_candidates(
                endpoint,
                auth,
                client,
                tk,
                path="/role/getRoleInfoPage",
                payload={"pageNum": 1, "pageSize": 9999, "cdt": ""},
                tolerate_not_found=True,
            )
            roles = smartqa_collection_rows(roles_body)
            for role in roles:
                role_name = str(role.get("roleName") or role.get("role_name") or "").strip().casefold()
                if role_name not in user_roles:
                    continue
                role_id = smartqa_row_id(role, "roleId", "role_id")
                if not role_id:
                    continue
                posts_body, _url = await smartqa_post_json_via_candidates(
                    endpoint,
                    auth,
                    client,
                    tk,
                    path="/role/getRolePosts",
                    payload={"id": role_id},
                    tolerate_not_found=True,
                )
                _append_unique_post_ids(candidates, smartqa_data_permission_post_ids(smartqa_collection_rows(posts_body)))
        except Exception:
            pass

    # The explicit read-key setting remains authoritative for old deployments.
    # Newer deployments use ``id``; the low-level reader still falls back to
    # postId variants when a legacy endpoint requires them.
    if not explicit_data_permission_read_key(auth):
        auth["_smartqa_data_permission_read_key"] = "id"

    last_error = ""
    for post_id in candidates:
        try:
            existing = await smartqa_get_existing_data_permissions(endpoint, auth, client, tk, post_id)
            return post_id, existing
        except Exception as exc:
            last_error = str(exc)

    # Some old deployments do not expose role APIs, and newer deployments may
    # keep stale role relations after an upgrade.  Use the current post list as
    # a final source of candidates, then validate it the same way.
    try:
        posts_body, _url = await smartqa_post_json_via_candidates(
            endpoint,
            auth,
            client,
            tk,
            path="/post/getPostInfoPage",
            payload={"pageNum": 1, "pageSize": 9999, "cdt": ""},
            tolerate_not_found=True,
        )
        current_posts = smartqa_data_permission_post_ids(smartqa_collection_rows(posts_body))
        for post_id in current_posts:
            if post_id in candidates:
                continue
            try:
                existing = await smartqa_get_existing_data_permissions(endpoint, auth, client, tk, post_id)
                return post_id, existing
            except Exception as exc:
                last_error = str(exc)
    except Exception as exc:
        last_error = str(exc)

    detail = f"；最近一次校验失败: {last_error}" if last_error else ""
    raise ValueError(
        "问数系统数据权限岗位未配置，或候选岗位均不可用"
        f"{detail}；请在目标配置中设置 data_permission_post_id/post_id"
    )


async def resolve_smartqa_data_permission_post_id(
    endpoint: str,
    auth: dict[str, Any],
    client: httpx.AsyncClient,
    tk: str,
) -> str:
    post_id, _existing = await _resolve_smartqa_data_permission_post(endpoint, auth, client, tk)
    return post_id


def smartqa_data_permission_lookup_payloads(
    auth: dict[str, Any],
    url_path: str,
    post_id: str,
) -> list[dict[str, str]]:
    read_key = explicit_data_permission_read_key(auth)
    if read_key == "id":
        return [
            {"id": str(post_id)},
            {"id": str(post_id), "postId": str(post_id)},
            {"postId": str(post_id)},
        ]
    return [
        {"postId": str(post_id)},
        {"id": str(post_id)},
        {"id": str(post_id), "postId": str(post_id)},
    ]


async def smartqa_get_existing_data_permissions(
    endpoint: str,
    auth: dict[str, Any],
    client: httpx.AsyncClient,
    tk: str,
    post_id: str,
) -> dict[str, dict[str, Any]]:
    urls = smartqa_business_url_candidates(
        endpoint,
        auth,
        ("data_permission_list_url", "dataPermissionListUrl"),
        ("/sysop/getAllDataPermissionByPostId",),
    )
    urls = list(dict.fromkeys(urls))
    last_error = ""
    for url in urls:
        url_path = httpx.URL(url).path
        payloads = smartqa_data_permission_lookup_payloads(auth, url_path, post_id)
        for payload_body in payloads:
            try:
                response = await client.post(
                    str(httpx.URL(url).copy_add_param("tk", tk)),
                    json=payload_body,
                    headers=smartqa_request_headers(
                        tk,
                        auth.get("_smartqa_login_user") if isinstance(auth.get("_smartqa_login_user"), dict) else {},
                    ),
                )
                if response.status_code == 404:
                    last_error = f"{url}: HTTP 404"
                    break
                payload = response.json()
                if not smartqa_response_ok(response, payload):
                    last_error = f"{url}: HTTP {response.status_code} {payload}"
                    continue
                return {
                    str(row.get("className") or row.get("class_name") or "").strip(): row
                    for row in smartqa_permission_rows(payload)
                    if str(row.get("className") or row.get("class_name") or "").strip()
                }
            except Exception as exc:
                last_error = f"{url}: {exc}"
    raise ValueError(last_error or "无法读取问数系统现有数据权限")


async def grant_jsonrule_data_permissions(
    endpoint: str,
    auth: dict[str, Any],
    client: httpx.AsyncClient,
    tk: str,
    jsonrule: dict[str, Any],
    *,
    post_id: str | None = None,
) -> dict[str, Any]:
    post_id = str(post_id or "").strip()
    try:
        if post_id:
            existing = await smartqa_get_existing_data_permissions(endpoint, auth, client, tk, post_id)
        else:
            post_id, existing = await _resolve_smartqa_data_permission_post(endpoint, auth, client, tk)
    except ValueError as exc:
        # 融合平台已用平台策略管理数据权限，不再提供旧的岗位/权限接口（404）。
        # 这不是发布失败：语义结构已写入，权限授权跳过并如实回报。
        return {
            "status": "skipped",
            "reason": str(exc),
            "post_id": post_id,
            "class_count": len(jsonrule_data_permission_fields(jsonrule)),
            "counts": {"create": 0, "update": 0, "skip": 0, "fail": 0},
            "items": [],
            "generated_at": _now_iso(),
        }
    desired_classes = jsonrule_data_permission_fields(jsonrule)
    save_urls = smartqa_business_url_candidates(
        endpoint,
        auth,
        ("data_permission_save_url", "dataPermissionSaveUrl"),
        ("/sysop/saveOrUpdateDataPermission",),
    )
    save_urls = list(dict.fromkeys(save_urls))
    items: list[dict[str, Any]] = []
    counts = {"create": 0, "update": 0, "skip": 0, "fail": 0}
    for class_item in desired_classes:
        class_name = class_item["class_name"]
        desired_fields = set(class_item["fields"])
        current_row = existing.get(class_name)
        current_permission = smartqa_permission_map(current_row or {})
        current_fields = smartqa_permission_field_set(current_row or {})
        if desired_fields <= current_fields:
            counts["skip"] += 1
            items.append({"class_name": class_name, "status": "skipped", "field_count": len(desired_fields), "granted_fields": sorted(current_fields)})
            continue
        action = "update" if current_row else "create"
        merged_permission = dict(current_permission)
        merged_permission.update({field: 1 for field in desired_fields})
        granted_fields = sorted({key for key, value in merged_permission.items() if value in {1, True, "1", "true"}})
        grant_payload = {
            "postId": str(post_id),
            "dataType": 2,
            "className": class_name,
            "permission": json.dumps(merged_permission, ensure_ascii=False, separators=(",", ":")),
        }
        if current_row:
            permission_id = current_row.get("id") or current_row.get("permissionId") or current_row.get("permission_id")
            if permission_id not in (None, ""):
                grant_payload["id"] = str(permission_id)
        last_error = ""
        succeeded = False
        for url in save_urls:
            try:
                response = await client.post(
                    str(httpx.URL(url).copy_add_param("tk", tk)),
                    json=grant_payload,
                    headers=smartqa_request_headers(
                        tk,
                        auth.get("_smartqa_login_user") if isinstance(auth.get("_smartqa_login_user"), dict) else {},
                    ),
                )
                if response.status_code == 404:
                    last_error = f"{url}: HTTP 404"
                    continue
                response_payload = response.json()
                if not smartqa_response_ok(response, response_payload):
                    raise ValueError(f"HTTP {response.status_code} {response_payload}")
                succeeded = True
                break
            except Exception as exc:
                last_error = f"{url}: {exc}"
        if succeeded:
            counts[action] += 1
            items.append({"class_name": class_name, "status": "created" if action == "create" else "updated", "field_count": len(desired_fields), "granted_fields": granted_fields})
        else:
            counts["fail"] += 1
            items.append({"class_name": class_name, "status": "failed", "field_count": len(desired_fields), "granted_fields": granted_fields, "error": last_error or "数据权限保存失败"})
    return {
        "status": "completed_with_failures" if counts["fail"] else "completed",
        "post_id": str(post_id),
        "class_count": len(desired_classes),
        "counts": counts,
        "items": items,
        "generated_at": _now_iso(),
    }


async def execute_smartqa_jsonrule_sync(
    target: dict[str, Any],
    jsonrule: dict[str, Any],
    *,
    grant_permissions: bool,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    endpoint_candidates = http_endpoint_candidates(str(target.get("endpoint") or ""))
    if not endpoint_candidates:
        raise ValueError("问数系统发布目标缺少 endpoint")
    auth = smartqa_runtime_auth(target.get("config"), target.get("auth_config"))
    client_kwargs: dict[str, Any] = {
        "timeout": 60.0,
        "verify": False,
        "follow_redirects": False,
    }
    if transport is not None:
        client_kwargs["transport"] = transport
    endpoint_errors: list[str] = []
    async with httpx.AsyncClient(**client_kwargs) as client:
        for endpoint in endpoint_candidates:
            try:
                runtime_auth = dict(auth)
                session = await get_smartqa_session(endpoint, runtime_auth, client)
                tk = session["tk"]
                if session.get("user"):
                    runtime_auth["_smartqa_login_user"] = session["user"]
                schema_response = await push_jsonrule_with_token(endpoint, runtime_auth, client, tk, jsonrule)
                remote_jsonrule = await fetch_jsonrule_with_token(endpoint, runtime_auth, client, tk)
                readback_report = verify_jsonrule_readback(jsonrule, remote_jsonrule)
                if not readback_report["matched"]:
                    raise ValueError(_jsonrule_readback_error(readback_report))
                report = None
                if grant_permissions:
                    report = await grant_jsonrule_data_permissions(endpoint, runtime_auth, client, tk, jsonrule)
                return {
                    "schema_response": schema_response,
                    "remote_jsonrule": remote_jsonrule,
                    "readback_report": readback_report,
                    "data_permission_report": report,
                    "endpoint": endpoint,
                }
            except Exception as exc:
                endpoint_errors.append(f"{endpoint}: {exc}")
    raise ValueError(prefer_smartqa_endpoint_error(endpoint_errors) or "问数系统连接失败")


async def sync_jsonrule_to_smartqa(
    target: dict[str, Any],
    jsonrule: dict[str, Any],
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    return await execute_smartqa_jsonrule_sync(target, jsonrule, grant_permissions=True, transport=transport)


__all__ = [
    "SMARTQA_BUSINESS_ACCESS_MODES",
    "SMARTQA_DEFAULT_PROXY_BASES",
    "SMARTQA_SCHEMA_PROBE_PATHS",
    "execute_smartqa_jsonrule_sync",
    "explicit_smartqa_domain_id",
    "get_smartqa_token",
    "fetch_jsonrule_with_token",
    "grant_jsonrule_data_permissions",
    "jsonrule_data_permission_fields",
    "list_smartqa_login_domains",
    "prefer_smartqa_endpoint_error",
    "probe_smartqa_business_channel",
    "push_jsonrule_with_token",
    "resolve_smartqa_push_host",
    "normalize_smartqa_proxy_base",
    "select_smartqa_login_domain",
    "smartqa_business_access_mode",
    "smartqa_business_resolution",
    "smartqa_business_roots",
    "smartqa_business_url_candidates",
    "smartqa_domain_selection_error",
    "smartqa_endpoint_base",
    "smartqa_join_url",
    "smartqa_login_domain_candidates",
    "smartqa_permission_field_set",
    "smartqa_permission_map",
    "smartqa_permission_rows",
    "smartqa_response_ok",
    "normalize_smartqa_schema_response",
    "verify_jsonrule_readback",
    "smartqa_runtime_auth",
    "smartqa_url_candidates",
    "sync_jsonrule_to_smartqa",
    "test_smartqa_target",
]
