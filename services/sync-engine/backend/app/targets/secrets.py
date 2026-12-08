from __future__ import annotations

import base64
from typing import Any

from cryptography.fernet import Fernet

from app.config import settings


TARGET_AUTH_SECRET_KEYS = frozenset({
    "password",
    "pwd",
    "token",
    "access_token",
    "refresh_token",
    "api_key",
    "api_secret",
    "client_secret",
    "cookie_tk",
    "authorization",
    "auth_header",
    "access_key",
    "secret_key",
    "private_key",
})


def is_target_auth_secret_key(key: Any) -> bool:
    normalized = str(key or "").strip().lower()
    return (
        normalized in TARGET_AUTH_SECRET_KEYS
        or normalized.endswith("_encrypted")
        or normalized.endswith(
            ("_password", "_secret", "_token", "_api_key", "_private_key")
        )
    )


def redact_secret_values(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: redact_secret_values(item)
            for key, item in value.items()
            if not is_target_auth_secret_key(key)
        }
    if isinstance(value, (list, tuple)):
        return [redact_secret_values(item) for item in value]
    return value


def configured_target_secret_fields(target: dict[str, Any]) -> list[str]:
    configured: set[str] = set()
    for container_name in ("auth_config", "config"):
        container = (
            target.get(container_name)
            if isinstance(target.get(container_name), dict)
            else {}
        )
        for key, value in container.items():
            if is_target_auth_secret_key(key) and value not in (None, ""):
                configured.add(
                    str(key)
                    if container_name == "auth_config"
                    else f"config.{key}"
                )
    return sorted(configured)


def _runtime_fernet() -> Fernet:
    key = settings.SECRET_KEY.encode()[:32].ljust(32, b"=")
    return Fernet(base64.urlsafe_b64encode(key))


def encrypt_runtime_secret(secret: str) -> str:
    return _runtime_fernet().encrypt(str(secret).encode("utf-8")).decode("utf-8")


def decrypt_runtime_secret(encrypted: str) -> str:
    return _runtime_fernet().decrypt(str(encrypted).encode("utf-8")).decode("utf-8")


def encrypt_target_auth_config(auth_config: dict[str, Any]) -> dict[str, Any]:
    encrypted: dict[str, Any] = {}
    for key, value in dict(auth_config or {}).items():
        if not is_target_auth_secret_key(key) or value in (None, ""):
            encrypted[key] = value
            continue
        if str(key).lower().endswith("_encrypted") or (
            isinstance(value, str) and value.startswith("gAAAAA")
        ):
            encrypted[key] = value
            continue
        encrypted[key] = encrypt_runtime_secret(str(value))
    return encrypted


def merge_target_auth_config(
    existing: dict[str, Any],
    incoming: dict[str, Any] | None,
    *,
    partial: bool,
) -> dict[str, Any]:
    current = dict(existing or {})
    provided = dict(incoming or {})
    merged = {**current, **provided} if partial else provided
    for key, value in current.items():
        if not is_target_auth_secret_key(key) or value in (None, ""):
            continue
        if key not in provided or provided.get(key) in (None, ""):
            merged[key] = value
    return encrypt_target_auth_config(merged)


def normalize_runtime_auth_config(auth_config: dict[str, Any]) -> dict[str, Any]:
    runtime: dict[str, Any] = {}
    for key, value in dict(auth_config or {}).items():
        if key.endswith("_encrypted") and value:
            try:
                runtime[key[:-10]] = decrypt_runtime_secret(str(value))
            except Exception:
                runtime[key] = value
        elif (
            is_target_auth_secret_key(key)
            and isinstance(value, str)
            and value.startswith("gAAAAA")
        ):
            try:
                runtime[key] = decrypt_runtime_secret(value)
            except Exception:
                runtime[key] = value
        else:
            runtime[key] = value
    return runtime


def encrypted_release_target_snapshot(target: dict[str, Any]) -> dict[str, Any]:
    snapshot = encrypt_target_auth_config(dict(target or {}))
    snapshot.pop("configured_secret_fields", None)
    snapshot["auth_config"] = encrypt_target_auth_config(
        snapshot.get("auth_config")
        if isinstance(snapshot.get("auth_config"), dict)
        else {}
    )
    snapshot["config"] = encrypt_target_auth_config(
        snapshot.get("config") if isinstance(snapshot.get("config"), dict) else {}
    )
    return snapshot


def runtime_release_target_snapshot(target: dict[str, Any]) -> dict[str, Any]:
    snapshot = normalize_runtime_auth_config(dict(target or {}))
    snapshot["auth_config"] = normalize_runtime_auth_config(
        snapshot.get("auth_config")
        if isinstance(snapshot.get("auth_config"), dict)
        else {}
    )
    snapshot["config"] = normalize_runtime_auth_config(
        snapshot.get("config") if isinstance(snapshot.get("config"), dict) else {}
    )
    return snapshot


__all__ = [
    "configured_target_secret_fields",
    "decrypt_runtime_secret",
    "encrypt_runtime_secret",
    "encrypt_target_auth_config",
    "encrypted_release_target_snapshot",
    "is_target_auth_secret_key",
    "merge_target_auth_config",
    "normalize_runtime_auth_config",
    "redact_secret_values",
    "runtime_release_target_snapshot",
]
