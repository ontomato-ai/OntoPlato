"""Opaque, scoped continuation for interactive API preview only."""
from __future__ import annotations

from base64 import urlsafe_b64encode
from hashlib import sha256
import hmac
import json
from typing import Any, Mapping

from cryptography.fernet import Fernet, InvalidToken

from app.config import settings
from app.exceptions import BadRequestException

TOKEN_TTL_SECONDS = 30 * 60
MAX_TOKEN_LENGTH = 16_384


def _cipher() -> Fernet:
    key = hmac.digest(settings.SECRET_KEY.encode(), b"api-source-preview-page-v1", "sha256")
    return Fernet(urlsafe_b64encode(key))


def scope_digest(scope: Mapping[str, Any]) -> str:
    def stable_value(value: Any) -> Any:
        if isinstance(value, (set, frozenset)):
            return sorted(value, key=str)
        return str(value)

    encoded = json.dumps(scope, sort_keys=True, default=stable_value, ensure_ascii=False).encode()
    return sha256(encoded).hexdigest()


def encode_page_token(position: Mapping[str, Any], scope: str) -> str:
    token = _cipher().encrypt(json.dumps({"scope": scope, "position": position}).encode()).decode("ascii")
    if len(token) > MAX_TOKEN_LENGTH:
        raise ValueError("接口续页信息超过预览限制")
    return token


def decode_page_token(token: str, scope: str) -> dict[str, Any]:
    try:
        if len(token) > MAX_TOKEN_LENGTH:
            raise InvalidToken
        payload = json.loads(_cipher().decrypt(token.encode("ascii"), ttl=TOKEN_TTL_SECONDS))
        if payload.get("scope") != scope or not isinstance(payload.get("position"), dict):
            raise InvalidToken
        return payload["position"]
    except (InvalidToken, ValueError, TypeError, AttributeError) as exc:
        raise BadRequestException({
            "code": "api_preview_invalid_page_token",
            "message": "预览分页凭据已失效或与当前查询不匹配，请返回第一页。",
        }) from exc
