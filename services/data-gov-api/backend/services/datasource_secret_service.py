"""Encrypted, project-scoped datasource secret persistence."""
from __future__ import annotations

import base64
import hashlib
import json
from typing import Any, Mapping, Optional
from uuid import uuid4

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.api_source_sync import DataSourceSecret
from services.api_sources.identity import is_api_source_type, normalize_api_source_identity


def _cipher() -> Fernet:
    configured = str(settings.ENCRYPTION_KEY or "").strip()
    if not configured:
        raise RuntimeError("ENCRYPTION_KEY must be configured before storing datasource secrets")
    key = base64.urlsafe_b64encode(hashlib.sha256(configured.encode("utf-8")).digest())
    return Fernet(key)


def encrypt_secret_payload(values: Mapping[str, Any]) -> str:
    payload = json.dumps(dict(values), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return _cipher().encrypt(payload.encode("utf-8")).decode("ascii")


def decrypt_secret_payload(value: str) -> dict[str, Any]:
    try:
        payload = _cipher().decrypt(str(value).encode("ascii"))
    except InvalidToken as exc:
        raise RuntimeError("datasource secret cannot be decrypted with the configured key") from exc
    decoded = json.loads(payload.decode("utf-8"))
    if not isinstance(decoded, dict):
        raise RuntimeError("datasource secret payload is invalid")
    return {str(key): item for key, item in decoded.items()}


def merge_datasource_secret_values(
    connector_key: str,
    config: Mapping[str, Any] | None,
    secret_values: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Merge decrypted credentials into the runtime datasource config.

    API providers have their own configuration namespace.  Keeping their
    credentials under ``provider_config`` is important because ``http_api`` is
    the connector identity and the provider can change independently.  Legacy
    provider datasource types are normalized here as well, so callers cannot
    accidentally reintroduce a provider as a top-level connector.
    """
    values = dict(config or {})
    secrets = {
        str(key): value
        for key, value in dict(secret_values or {}).items()
        if value not in (None, "")
    }
    normalized_type = str(connector_key or "").strip().lower()
    if is_api_source_type(normalized_type):
        _canonical_type, canonical = normalize_api_source_identity(
            normalized_type,
            values,
        )
        provider_config = dict(canonical.get("provider_config") or {})
        provider_config.update(secrets)
        canonical["provider_config"] = provider_config
        return canonical
    values.update(secrets)
    return values


class DataSourceSecretService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def store(
        self,
        *,
        project_id: int,
        connector_key: str,
        values: Mapping[str, Any],
        datasource_id: Optional[int] = None,
        created_by: Optional[int] = None,
        existing_ref: Optional[str] = None,
    ) -> str:
        if not values:
            if existing_ref:
                return existing_ref
            raise ValueError("datasource secret values are required")
        row = None
        if existing_ref:
            result = await self.db.execute(select(DataSourceSecret).where(
                DataSourceSecret.secret_ref == existing_ref,
                DataSourceSecret.project_id == int(project_id),
            ))
            row = result.scalar_one_or_none()
        if row is None:
            row = DataSourceSecret(
                secret_ref=f"dss_{uuid4().hex}",
                project_id=int(project_id),
                datasource_id=datasource_id,
                connector_key=str(connector_key),
                encrypted_payload=encrypt_secret_payload(values),
                created_by=created_by,
            )
            self.db.add(row)
        else:
            current = decrypt_secret_payload(row.encrypted_payload)
            current.update({str(key): value for key, value in values.items()})
            row.encrypted_payload = encrypt_secret_payload(current)
            if datasource_id is not None:
                row.datasource_id = int(datasource_id)
        await self.db.flush()
        return str(row.secret_ref)

    async def bind_datasource(self, *, project_id: int, secret_ref: str, datasource_id: int) -> None:
        row = await self._require(project_id=project_id, secret_ref=secret_ref)
        if row.datasource_id not in (None, int(datasource_id)):
            raise ValueError("datasource secret is already bound to another datasource")
        row.datasource_id = int(datasource_id)
        await self.db.flush()

    async def unbind_datasource(
        self,
        *,
        project_id: int,
        secret_ref: str,
        datasource_id: int,
    ) -> None:
        row = await self._require(project_id=project_id, secret_ref=secret_ref)
        if row.datasource_id not in (None, int(datasource_id)):
            raise ValueError("datasource secret does not belong to the requested datasource")
        row.datasource_id = None
        await self.db.flush()

    async def resolve(
        self,
        *,
        project_id: int,
        secret_ref: str,
        datasource_id: Optional[int] = None,
    ) -> dict[str, Any]:
        row = await self._require(project_id=project_id, secret_ref=secret_ref)
        if datasource_id is not None and row.datasource_id != int(datasource_id):
            raise LookupError("datasource secret does not belong to the requested datasource")
        return decrypt_secret_payload(row.encrypted_payload)

    async def _require(self, *, project_id: int, secret_ref: str) -> DataSourceSecret:
        result = await self.db.execute(select(DataSourceSecret).where(
            DataSourceSecret.secret_ref == str(secret_ref),
            DataSourceSecret.project_id == int(project_id),
        ))
        row = result.scalar_one_or_none()
        if row is None:
            raise LookupError("datasource secret was not found in this project")
        return row


async def hydrate_datasource_config(
    db: AsyncSession,
    *,
    project_id: int,
    connector_key: str,
    config: Mapping[str, Any],
    datasource_id: Optional[int] = None,
) -> dict[str, Any]:
    runtime = dict(config or {})
    secret_ref = str(runtime.pop("secret_ref", "") or "")
    runtime.pop("has_secret", None)
    if secret_ref:
        secret_values = await DataSourceSecretService(db).resolve(
            project_id=project_id,
            secret_ref=secret_ref,
            datasource_id=datasource_id,
        )
        runtime = merge_datasource_secret_values(
            connector_key,
            runtime,
            secret_values,
        )
    elif is_api_source_type(connector_key):
        _canonical_type, runtime = normalize_api_source_identity(
            connector_key,
            runtime,
        )
    return runtime
