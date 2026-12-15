"""迁移包加密信封。

用户拍板：允许明文带出凭据，因此**明文包必须加密**。这里定义的不是 ZIP 密码，
而是一个自带说明的信封容器：

```
[6 字节 magic "DGPKG1"]
[4 字节大端 header 长度][header JSON(UTF-8)]
[密文]
```

选这个形态而不是 zip AES 的理由：

- **零新依赖**：``cryptography`` 已是本仓库依赖（Fernet 在用），AES-256-GCM 直接可用；
  zip AES 需要额外库，离线交付还得一起打包。
- **信封自带元信息**：不输密码也能读出「这是本系统的包、契约版本、导出时间、明文校验和」，
  便于导入界面先做兼容性提示再让用户输密码。
- **留足余量**：``kdf``/``cipher`` 都写进头部，将来换算法可以并存；``extensions`` 留给扩展。
- **篡改可检测**：header 作为 AES-GCM 的 AAD，改头部即解密失败。
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
from dataclasses import dataclass
from typing import Any, Dict, Mapping

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from app.time_utils import utc_now_iso
from services.ontology_package.contract import (
    CONTRACT_ID,
    ENCRYPTED_CONTRACT_ID,
    ENCRYPTED_FORMAT_VERSION,
    MANIFEST_NAME,
)

#: 信封 magic。改动它等于不兼容旧包，不要改。
MAGIC = b"DGPKG1"

#: 当前默认 KDF 迭代次数。提高它会拖慢导入，降低会削弱抗爆破能力。
DEFAULT_KDF_ITERATIONS = 600_000

#: 口令最小长度（导出侧校验）。
MIN_PASSWORD_LENGTH = 8

_KDF_NAME = "pbkdf2-hmac-sha256"
_CIPHER_NAME = "aes-256-gcm"
_NONCE_BYTES = 12
_SALT_BYTES = 16
_KEY_BYTES = 32


class PackageCryptoError(Exception):
    """包解密/加密失败。调用方应转成面向用户的错误提示。"""


@dataclass(frozen=True)
class EnvelopeHeader:
    """信封头部（不含密文）。"""

    raw: Dict[str, Any]

    @property
    def contract(self) -> str:
        return str(self.raw.get("contract") or "")

    @property
    def format_version(self) -> int:
        try:
            return int(self.raw.get("format_version") or 0)
        except (TypeError, ValueError):
            return 0

    @property
    def plain_contract(self) -> str:
        return str(self.raw.get("plain_contract") or "")

    @property
    def plain_sha256(self) -> str:
        return str(self.raw.get("plain_sha256") or "")

    @property
    def plain_bytes(self) -> int:
        try:
            return int(self.raw.get("plain_bytes") or 0)
        except (TypeError, ValueError):
            return 0

    @property
    def exported_at(self) -> str:
        return str(self.raw.get("created_at") or "")


def is_encrypted_package(blob: bytes) -> bool:
    """按 magic 判断是否是加密信封。"""
    return bool(blob) and blob[: len(MAGIC)] == MAGIC


def _derive_key(password: str, salt: bytes, iterations: int) -> bytes:
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=_KEY_BYTES,
        salt=salt,
        iterations=int(iterations),
    )
    return kdf.derive(str(password).encode("utf-8"))


def _pack_header(header: Mapping[str, Any]) -> bytes:
    return json.dumps(dict(header), ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def encrypt_package(zip_bytes: bytes, password: str) -> bytes:
    """用口令加密一个 ZIP 包，返回加密信封字节。"""
    text = str(password or "")
    if len(text) < MIN_PASSWORD_LENGTH:
        raise PackageCryptoError(f"迁移包口令至少 {MIN_PASSWORD_LENGTH} 个字符")

    salt = os.urandom(_SALT_BYTES)
    nonce = os.urandom(_NONCE_BYTES)
    iterations = DEFAULT_KDF_ITERATIONS
    key = _derive_key(text, salt, iterations)

    header: Dict[str, Any] = {
        "contract": ENCRYPTED_CONTRACT_ID,
        "format_version": ENCRYPTED_FORMAT_VERSION,
        "kdf": _KDF_NAME,
        "kdf_iterations": iterations,
        "kdf_salt": base64.b64encode(salt).decode("ascii"),
        "cipher": _CIPHER_NAME,
        "nonce": base64.b64encode(nonce).decode("ascii"),
        "plain_contract": CONTRACT_ID,
        "plain_sha256": hashlib.sha256(zip_bytes).hexdigest(),
        "plain_bytes": len(zip_bytes),
        "created_at": utc_now_iso(),
        "extensions": {},
    }
    header_bytes = _pack_header(header)

    ciphertext = AESGCM(key).encrypt(nonce, zip_bytes, header_bytes)
    length = len(header_bytes).to_bytes(4, "big")
    return MAGIC + length + header_bytes + ciphertext


def read_envelope_header(blob: bytes) -> EnvelopeHeader:
    """只读信封头部，不解密。用于导入前先给出兼容性/来源提示。"""
    if not is_encrypted_package(blob):
        raise PackageCryptoError("不是加密的迁移包")
    if len(blob) < len(MAGIC) + 4:
        raise PackageCryptoError("迁移包已损坏（缺少信封头长度）")
    header_length = int.from_bytes(blob[len(MAGIC): len(MAGIC) + 4], "big")
    start = len(MAGIC) + 4
    end = start + header_length
    if header_length <= 0 or end > len(blob):
        raise PackageCryptoError("迁移包已损坏（信封头长度非法）")
    try:
        raw = json.loads(blob[start:end].decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PackageCryptoError("迁移包信封头无法解析") from exc
    if not isinstance(raw, dict):
        raise PackageCryptoError("迁移包信封头格式非法")
    return EnvelopeHeader(raw=raw)


def decrypt_package(blob: bytes, password: str) -> bytes:
    """用口令解密信封，返回 ZIP 包字节。"""
    header = read_envelope_header(blob)
    raw = header.raw

    if header.contract != ENCRYPTED_CONTRACT_ID:
        raise PackageCryptoError(f"不是本系统的加密迁移包（contract={header.contract or '<缺省>'}）")
    if header.format_version > ENCRYPTED_FORMAT_VERSION:
        raise PackageCryptoError(
            f"迁移包加密格式版本过高（包 {header.format_version}，当前支持 {ENCRYPTED_FORMAT_VERSION}），请升级系统"
        )
    if str(raw.get("kdf")) != _KDF_NAME:
        raise PackageCryptoError(f"不支持的密钥派生算法：{raw.get('kdf')}")
    if str(raw.get("cipher")) != _CIPHER_NAME:
        raise PackageCryptoError(f"不支持的加密算法：{raw.get('cipher')}")

    try:
        salt = base64.b64decode(str(raw.get("kdf_salt") or ""))
        nonce = base64.b64decode(str(raw.get("nonce") or ""))
        iterations = int(raw.get("kdf_iterations") or 0)
    except (ValueError, TypeError) as exc:
        raise PackageCryptoError("迁移包信封参数非法") from exc
    if not salt or not nonce or iterations <= 0:
        raise PackageCryptoError("迁移包信封参数缺失")

    header_bytes = _pack_header(raw)
    start = len(MAGIC) + 4 + len(header_bytes)
    ciphertext = blob[start:]
    if not ciphertext:
        raise PackageCryptoError("迁移包已损坏（缺少密文）")

    key = _derive_key(str(password or ""), salt, iterations)
    try:
        plain = AESGCM(key).decrypt(nonce, ciphertext, header_bytes)
    except InvalidTag as exc:
        raise PackageCryptoError("口令错误，或迁移包已被篡改") from exc

    expected = header.plain_sha256
    if expected and hashlib.sha256(plain).hexdigest() != expected:
        raise PackageCryptoError("迁移包内容校验失败（明文校验和不匹配）")
    return plain


def probe_package(blob: bytes) -> Dict[str, Any]:
    """给导入界面用的「先探一眼」信息：是否加密、来源与契约版本。"""
    if is_encrypted_package(blob):
        header = read_envelope_header(blob)
        return {
            "encrypted": True,
            "contract": header.plain_contract or CONTRACT_ID,
            "format_version": header.format_version,
            "plain_bytes": header.plain_bytes,
            "plain_sha256": header.plain_sha256,
            "exported_at": header.exported_at,
            "manifest_name": MANIFEST_NAME,
        }
    return {"encrypted": False, "contract": None, "format_version": None}


__all__ = [
    "MAGIC",
    "DEFAULT_KDF_ITERATIONS",
    "MIN_PASSWORD_LENGTH",
    "PackageCryptoError",
    "EnvelopeHeader",
    "is_encrypted_package",
    "encrypt_package",
    "decrypt_package",
    "read_envelope_header",
    "probe_package",
]
