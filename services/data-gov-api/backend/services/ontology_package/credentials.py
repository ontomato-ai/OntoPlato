"""迁移包内的凭据处理。

用户 2026-09-29 拍板：**允许明文导出**（导出需二次确认 + 包加密）。因此本模块提供两种
模式，且都必须**如实、可核对**：

- ``plaintext``：凭据随包带出（含从 ``datasource_secrets`` 解密回填的值），导入即可用。
- ``redacted``：凭据替换为占位符，包内保留字段路径清单，导入侧据此提示重填。

为什么不用现成的 ``redact_datasource_config``：实测 ``connector_secret_fields('mysql')``
返回空集，该函数会把 mysql/postgresql 明文密码原样带出；而库里 15 个数据源的 ``config``
确实存着明文密码。包格式不能建立在「脱敏函数认不全密钥字段」的地基上，所以这里用
**保守的自有策略**（显式词表 ∪ 后缀规则 ∪ 连接器声明），宁可多脱敏也不漏。

字段用 **JSON 路径**记录（如 ``/provider_config/app_key``），这样嵌套在 ``provider_config``、
自定义 ``headers`` 里的凭据也能被正确处理——不是只认顶层键。
"""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, MutableMapping, Sequence

from services.ontology_package.contract import (
    CREDENTIAL_PLACEHOLDER,
    CREDENTIALS_PLAINTEXT,
    CREDENTIALS_REDACTED,
)

#: 明确的凭据键名（小写比较）。宁可保守：多脱敏一个不影响可用性，漏一个就是凭据泄露。
CREDENTIAL_KEY_NAMES = frozenset(
    {
        "password",
        "authorization",
        "proxy-authorization",
        "x-api-key",
        "cookie",
        "set-cookie",
        "passwd",
        "pwd",
        "pass",
        "user_password",
        "db_password",
        "secret",
        "secret_key",
        "secretkey",
        "client_secret",
        "app_secret",
        "consumer_secret",
        "token",
        "access_token",
        "refresh_token",
        "id_token",
        "auth_token",
        "bearer",
        "bearer_token",
        "oauth_token",
        "oauth_token_secret",
        "sas_token",
        "api_key",
        "apikey",
        "x_api_key",
        "app_key",
        "appkey",
        "access_key",
        "accesskey",
        "access_key_id",
        "access_key_secret",
        "private_key",
        "privatekey",
        "sign",  # 明道等 API 的共享签名凭据，不能在脱敏包中明文泄露。
        "sign_key",
        "signing_key",
        "signature_key",
        "subscription_key",
        "encryption_key",
        "session_key",
        "credential",
        "credentials",
        "connection_string",
        "dsn",
    }
)

#: 明确的凭据后缀。**故意不包含裸 ``_key``**：本仓库有大量合法 ``*_key``
#: （``entity_key``/``attr_key``/``mapping_key``/``primary_key``/``object_key``…），
#: 用裸后缀会把它们全部误判成凭据。
CREDENTIAL_KEY_SUFFIXES = (
    "_password",
    "_passwd",
    "_pwd",
    "_secret",
    "_token",
    "_credential",
    "_credentials",
    "_apikey",
    "_api_key",
    "_private_key",
    "_access_key",
    "_accesskey",
    "_access_key_secret",
)

#: 整条配置级别的敏感键（不属于某个字段，而是整体描述凭据位置）。
CREDENTIAL_CONTAINER_KEYS = frozenset({"secret_ref", "has_secret"})


def is_credential_key(key: str) -> bool:
    """判断一个 JSON 键名是否属于凭据字段。"""
    normalized = str(key or "").strip().lower()
    if not normalized:
        return False
    if normalized in CREDENTIAL_KEY_NAMES:
        return True
    return any(normalized.endswith(suffix) for suffix in CREDENTIAL_KEY_SUFFIXES)


def _join_path(parent: str, key: str) -> str:
    """拼 JSON 路径（``/`` 分隔，键内的 ``/`` 做转义，保证可逆）。"""
    safe = str(key).replace("~", "~0").replace("/", "~1")
    return f"{parent}/{safe}" if parent else f"/{safe}"


class CredentialSafetyError(ValueError):
    """凭据处理无法证明安全时中止；消息不得包含配置值或外部异常。"""


def _split_path(path: str) -> List[str] | None:
    if not isinstance(path, str) or not path.startswith("/"):
        return None
    if re.search(r"~(?![01])", path):
        return None
    return [part.replace("~1", "/").replace("~0", "~") for part in path[1:].split("/")]


_MISSING = object()


def _child(node: Any, part: str) -> Any:
    if isinstance(node, Mapping):
        return node.get(part, _MISSING)
    if isinstance(node, list) and re.fullmatch(r"0|[1-9][0-9]*", part):
        # 先比位数，避免恶意超长索引触发 int 转换异常。
        if len(part) <= len(str(len(node))):
            index = int(part)
            if index < len(node):
                return node[index]
    return _MISSING


def _lookup(payload: Any, path: str) -> Any:
    if path == "":
        return payload
    parts = _split_path(path)
    if parts is None:
        return _MISSING
    node = payload
    for part in parts:
        node = _child(node, part)
        if node is _MISSING:
            break
    return node


def get_by_path(payload: Any, path: str) -> Any:
    """读取 RFC6901 路径；缺失/非法路径返回 None，空路径指向根。"""
    value = _lookup(payload, path)
    return None if value is _MISSING else value


def set_by_path(payload: Any, path: str, value: Any) -> bool:
    """只替换已存在的位置，不新建键、不追加数组、不改变根对象。"""
    parts = _split_path(path)
    if not parts:
        return False
    node = payload
    for part in parts[:-1]:
        node = _child(node, part)
        if node is _MISSING:
            return False
    last = parts[-1]
    if _child(node, last) is _MISSING:
        return False
    if isinstance(node, MutableMapping):
        node[last] = value
        return True
    if isinstance(node, list):
        node[int(last)] = value
        return True
    return False


def drop_by_path(payload: Any, path: str) -> bool:
    """清除凭据位置；数组保留槽位，避免后续路径索引发生位移。"""
    parts = _split_path(path)
    if not parts:
        return False
    node = payload
    for part in parts[:-1]:
        node = _child(node, part)
        if node is _MISSING:
            return False
    last = parts[-1]
    if _child(node, last) is _MISSING:
        return False
    if isinstance(node, MutableMapping):
        del node[last]
        return True
    if isinstance(node, list):
        node[int(last)] = None
        return True
    return False


def collect_credential_paths(
    payload: Any,
    *,
    declared_fields: Iterable[str] = (),
    prefix: str = "",
) -> List[str]:
    """递归收集凭据字段的 JSON 路径。

    ``declared_fields`` 是连接器/Provider 自己在表单里声明的密钥字段名
    （``DataSourceSecretService`` 走的就是这条），与本地词表取并集。
    """
    declared = {str(item or "").strip().lower() for item in declared_fields if str(item or "").strip()}
    found: List[str] = []
    _collect_paths(payload, declared, prefix, found)
    return found


def _collect_paths(node: Any, declared: set[str], prefix: str, sink: List[str]) -> None:
    if isinstance(node, Mapping):
        # 常见 headers 数组为 {name/key: 头名, value: 值}，头名本身不是秘密。
        header_name = node.get("name", node.get("key"))
        header_value_secret = isinstance(header_name, str) and (
            header_name.strip().lower() in declared or is_credential_key(header_name)
        )
        for key, value in node.items():
            key_text = str(key)
            if key_text in CREDENTIAL_CONTAINER_KEYS:
                continue
            # Provider 的 secret 布尔值是字段声明，须保留给目标实例使用。
            if "/form_schema/" in prefix and key_text in {"secret", "write_only"} and isinstance(value, bool):
                continue
            path = _join_path(prefix, key_text)
            if (key_text == "value" and header_value_secret) or key_text.strip().lower() in declared or is_credential_key(key_text):
                # 只把「真的有值」的位置记成凭据，空值不需要重填提示。
                if value not in (None, ""):
                    sink.append(path)
                continue
            _collect_paths(value, declared, path, sink)
        return
    if isinstance(node, list):
        for index, item in enumerate(node):
            _collect_paths(item, declared, _join_path(prefix, str(index)), sink)


def redact_credentials(payload: Any, paths: Sequence[str]) -> Any:
    """把给定路径上的值替换成占位符，**返回新的结构，不改动入参**。

    内部先深拷贝：调用方常把数据源的 ``config`` 浅拷贝后传进来，若原地改写会连
    ``provider_config`` 这类嵌套字典一起改到源对象上——导出时就会把「已脱敏的配置」
    写回真实的源数据源。这个不变量太脆，直接在函数内兜住。
    """
    target = copy.deepcopy(payload)
    for path in dict.fromkeys(paths):
        if not set_by_path(target, path, CREDENTIAL_PLACEHOLDER):
            raise CredentialSafetyError("凭据脱敏校验失败，已中止导出")
    if any(_lookup(target, path) != CREDENTIAL_PLACEHOLDER for path in paths):
        raise CredentialSafetyError("凭据脱敏校验失败，已中止导出")
    return target


def extract_credentials(payload: Any, paths: Sequence[str]) -> Dict[str, Any]:
    """按路径取出凭据值，供明文模式下单独归档/审计。"""
    return {path: get_by_path(payload, path) for path in paths if get_by_path(payload, path) is not None}


def restore_credentials(payload: Any, credentials: Mapping[str, Any]) -> List[str]:
    """把凭据按路径写回；返回**未能写入**的路径清单（如实暴露，不静默忽略）。"""
    failed: List[str] = []
    if not isinstance(payload, (MutableMapping, list)):
        return list(credentials.keys())
    for path, value in dict(credentials or {}).items():
        if value in (None, "", CREDENTIAL_PLACEHOLDER):
            failed.append(str(path))
            continue
        if not set_by_path(payload, str(path), value):
            failed.append(str(path))
    return failed


@dataclass
class DatasourceCredentialEnvelope:
    """单个数据源的凭据归档。"""

    #: 凭据字段的 JSON 路径（脱敏模式下包内会写占位符）。
    paths: List[str] = field(default_factory=list)
    #: 明文模式下的凭据值（路径 → 值）。
    values: Dict[str, Any] = field(default_factory=dict)
    #: 源实例把凭据放在哪里：``inline``（config 内联）或 ``secret_ref``（加密表）。
    storage: str = "inline"
    #: 需要人工重填的路径（脱敏模式 = paths；明文但缺值 = 实际缺失项）。
    needs_refill: List[str] = field(default_factory=list)

    def to_dict(self, *, include_values: bool) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "paths": list(self.paths),
            "storage": self.storage,
            "needs_refill": list(self.needs_refill),
        }
        if include_values:
            payload["values"] = dict(self.values)
        return payload


def resolve_credentials_mode(value: Any) -> str:
    """归一化凭据模式；非法值一律回落到脱敏（安全侧默认）。"""
    normalized = str(value or "").strip().lower()
    if normalized == CREDENTIALS_PLAINTEXT:
        return CREDENTIALS_PLAINTEXT
    if normalized == CREDENTIALS_REDACTED:
        return CREDENTIALS_REDACTED
    return CREDENTIALS_REDACTED


__all__ = [
    "CREDENTIAL_KEY_NAMES",
    "CREDENTIAL_KEY_SUFFIXES",
    "CREDENTIAL_CONTAINER_KEYS",
    "CredentialSafetyError",
    "is_credential_key",
    "get_by_path",
    "set_by_path",
    "drop_by_path",
    "collect_credential_paths",
    "redact_credentials",
    "extract_credentials",
    "restore_credentials",
    "DatasourceCredentialEnvelope",
    "resolve_credentials_mode",
]
