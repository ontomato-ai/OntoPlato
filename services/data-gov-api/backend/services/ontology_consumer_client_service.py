"""Issue and inspect API credentials for ontology application consumers.

The consumer identity is owned by ``OntologyApplicationBinding``.  A service
key can therefore never be created for an arbitrary tenant string: the
selected binding is checked against the project and ontology before an
``APIClient``/``APIKey`` pair is created or reused.
"""

from __future__ import annotations

import inspect
from typing import Any, Iterable

from sqlalchemy import select, text

from app.models import OntologyApplicationBinding
from app.models.api_platform import APIClient, APIKey, generate_tenant_schema_name
from services.ontology_external_service_service import normalize_consumer_service_scopes
from app.middleware.api_platform import generate_api_key_pair, hash_secret


class OntologyConsumerClientService:
    def __init__(self, db: Any):
        self.db = db

    async def _binding(self, *, project_id: int, ontology_id: int, binding_id: int):
        row = await self.db.scalar(
            select(OntologyApplicationBinding).where(
                OntologyApplicationBinding.id == int(binding_id),
                OntologyApplicationBinding.project_id == int(project_id),
                OntologyApplicationBinding.ontology_id == int(ontology_id),
                OntologyApplicationBinding.status == "active",
            )
        )
        if row is None:
            raise ValueError("只能为当前项目中已启用的应用绑定创建服务凭据")
        return row

    async def issue_key(
        self,
        *,
        project_id: int,
        ontology_id: int,
        binding_id: int,
        name: str,
        scopes: Iterable[Any],
        actor_name: str = "",
        allowed_ips: list[str] | None = None,
    ) -> dict[str, Any]:
        binding = await self._binding(
            project_id=project_id,
            ontology_id=ontology_id,
            binding_id=binding_id,
        )
        key_name = str(name or "").strip()
        if not key_name:
            raise ValueError("服务凭据名称不能为空")
        normalized_scopes = normalize_consumer_service_scopes(scopes)
        tenant_id = str(binding.consumer_key or "").strip()
        if not tenant_id:
            raise ValueError("应用绑定缺少消费方技术标识")

        client = await self.db.scalar(select(APIClient).where(APIClient.tenant_id == tenant_id))
        if client is not None and client.project_id not in (None, int(project_id)):
            raise ValueError("消费方技术标识已被其他项目占用")
        if client is None:
            client = APIClient(
                tenant_id=tenant_id,
                tenant_name=str(binding.display_name or tenant_id),
                project_id=int(project_id),
                schema_name=generate_tenant_schema_name(tenant_id),
                is_active=True,
            )
            self.db.add(client)
            await self.db.flush()
            execute = getattr(self.db, "execute", None)
            if callable(execute):
                # The schema is a platform compatibility field.  It is not
                # used to store ontology rows, but keeping it provisioned
                # preserves the existing API platform contract.
                result = execute(text(f'CREATE SCHEMA IF NOT EXISTS "{client.schema_name}"'))
                if inspect.isawaitable(result):
                    await result
        elif client.project_id is None:
            client.project_id = int(project_id)
            await self.db.flush()

        key_id, key_secret = generate_api_key_pair()
        api_key = APIKey(
            client_id=int(client.id),
            key_id=key_id,
            key_secret_hash=hash_secret(key_secret),
            name=key_name,
            scopes=normalized_scopes,
            allowed_ips=allowed_ips or None,
            is_active=True,
            created_by=str(actor_name or "")[:100] or None,
        )
        self.db.add(api_key)
        await self.db.flush()
        return {
            "client": {
                "id": int(client.id),
                "tenant_id": tenant_id,
                "tenant_name": str(client.tenant_name or tenant_id),
                "project_id": int(client.project_id or project_id),
            },
            "binding": {
                "id": int(binding.id),
                "ontology_version_id": int(binding.ontology_version_id),
                "environment_key": str(binding.environment_key or "default"),
            },
            "key": {
                "id": int(api_key.id),
                "key_id": key_id,
                "key_secret": key_secret,
                "name": key_name,
                "scopes": normalized_scopes,
            },
        }


__all__ = ["OntologyConsumerClientService"]
