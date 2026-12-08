"""Version-pinned ontology semantic package distribution."""

from __future__ import annotations

import hashlib
import hmac
import json
from datetime import datetime, timezone
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import httpx

from services.api_sources.security import OutboundSecurityPolicy


class DistributionError(ValueError):
    pass


@dataclass(frozen=True)
class DistributionDestination:
    url: str
    hostname: str


def validate_destination(
    url: str,
    *,
    allowed_hosts: set[str] | None = None,
    address_resolver=None,
) -> DistributionDestination:
    parsed = urlsplit(str(url or "").strip())
    host = str(parsed.hostname or "").lower().rstrip(".")
    allowed = {str(item).lower().rstrip(".") for item in (allowed_hosts or set()) if str(item).strip()}
    if parsed.scheme.lower() != "https":
        raise DistributionError("语义包分发地址必须使用 HTTPS")
    if not host:
        raise DistributionError("语义包分发地址缺少主机名")
    if not allowed:
        raise DistributionError("语义包分发目标必须配置主机允许列表")
    if allowed and host not in allowed:
        raise DistributionError(f"分发主机不在允许列表：{host}")
    try:
        OutboundSecurityPolicy(
            allowed_hosts={host},
            allow_private_hosts=set(),
            require_tls=True,
            **({"address_resolver": address_resolver} if address_resolver is not None else {}),
        ).validate_url(str(url))
    except ValueError as exc:
        raise DistributionError(str(exc)) from exc
    return DistributionDestination(url=str(url).strip(), hostname=host)


def build_delivery_headers(*, version: str, content_hash: str, secret: str | None = None) -> dict[str, str]:
    headers = {
        "Content-Type": "application/json",
        "X-Ontology-Version": str(version or ""),
        "X-Ontology-Content-Hash": str(content_hash or ""),
    }
    if secret:
        digest = hmac.new(
            str(secret).encode("utf-8"),
            f"{version}:{content_hash}".encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        headers["X-Ontology-Signature"] = f"sha256={digest}"
    return headers


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


class OntologyDistributionService:
    """The persistence/network adapter is intentionally thin and version-bound."""

    def __init__(self, db: Any):
        self.db = db

    async def load_subscription(self, *, project_id: int, subscription_id: int):
        from app.models.ontology_distribution import OntologyDistributionSubscription
        from sqlalchemy import select

        row = await self.db.scalar(select(OntologyDistributionSubscription).where(
            OntologyDistributionSubscription.id == int(subscription_id),
            OntologyDistributionSubscription.project_id == int(project_id),
        ))
        if row is None:
            raise DistributionError("语义包分发订阅不存在")
        if str(row.status or "").lower() != "active":
            raise DistributionError("语义包分发订阅未启用")
        return row

    async def _load_subscription_any_status(self, *, project_id: int, subscription_id: int):
        from app.models.ontology_distribution import OntologyDistributionSubscription
        from sqlalchemy import select

        row = await self.db.scalar(select(OntologyDistributionSubscription).where(
            OntologyDistributionSubscription.id == int(subscription_id),
            OntologyDistributionSubscription.project_id == int(project_id),
        ))
        if row is None:
            raise DistributionError("语义包分发订阅不存在")
        return row

    @staticmethod
    def serialize_subscription(row: Any) -> dict[str, Any]:
        return {
            "id": int(getattr(row, "id", 0) or 0),
            "project_id": int(getattr(row, "project_id", 0) or 0),
            "ontology_id": int(getattr(row, "ontology_id", 0) or 0),
            "ontology_version_id": int(getattr(row, "ontology_version_id", 0) or 0),
            "name": str(getattr(row, "name", "") or ""),
            "destination_url": str(getattr(row, "destination_url", "") or ""),
            "delivery_mode": str(getattr(row, "delivery_mode", "webhook") or "webhook"),
            "status": str(getattr(row, "status", "") or ""),
            "has_secret": bool(getattr(row, "secret_ref", None)),
            "last_delivery_status": getattr(row, "last_delivery_status", None),
            "last_delivered_at": getattr(row, "last_delivered_at", None).isoformat() if getattr(row, "last_delivered_at", None) else None,
            "last_error": str(getattr(row, "last_error", "") or ""),
        }

    async def list_subscriptions(self, *, project_id: int, ontology_id: int) -> list[dict[str, Any]]:
        from app.models.ontology_distribution import OntologyDistributionSubscription
        from sqlalchemy import select

        rows = (await self.db.execute(
            select(OntologyDistributionSubscription).where(
                OntologyDistributionSubscription.project_id == int(project_id),
                OntologyDistributionSubscription.ontology_id == int(ontology_id),
            ).order_by(OntologyDistributionSubscription.name.asc())
        )).scalars().all()
        return [self.serialize_subscription(row) for row in rows]

    async def create_subscription(
        self,
        *,
        project_id: int,
        ontology_id: int,
        ontology_version_id: Any,
        name: str,
        destination_url: str,
        delivery_mode: str = "webhook",
        webhook_secret: str | None = None,
        created_by: int | None = None,
    ) -> dict[str, Any]:
        from app.models import OntologyModel
        from app.models.ontology_distribution import OntologyDistributionSubscription
        from services.ontology_manager_service import OntologyManagerService
        from services.datasource_secret_service import DataSourceSecretService
        from sqlalchemy import select

        key = str(name or "").strip()
        if not key:
            raise DistributionError("分发订阅名称不能为空")
        if str(delivery_mode or "webhook").strip().lower() != "webhook":
            raise DistributionError("当前仅支持 Webhook 语义包分发")
        ontology = await self.db.scalar(select(OntologyModel).where(
            OntologyModel.id == int(ontology_id), OntologyModel.project_id == int(project_id)
        ))
        if ontology is None:
            raise DistributionError("分发订阅所属本体不存在")
        version = await OntologyManagerService(self.db).get_published_version(
            project_id=project_id, ontology_id=ontology_id, ontology_version_id=ontology_version_id
        )
        destination = validate_destination(destination_url, allowed_hosts={str(urlsplit(destination_url).hostname or "").lower()})
        secret_ref = None
        if str(webhook_secret or "").strip():
            secret_ref = await DataSourceSecretService(self.db).store(
                project_id=project_id,
                connector_key="ontology_distribution",
                values={"webhook_secret": str(webhook_secret)},
                created_by=created_by,
            )
        row = OntologyDistributionSubscription(
            project_id=int(project_id),
            ontology_id=int(ontology_id),
            ontology_version_id=int(version.id),
            name=key,
            destination_url=destination.url,
            delivery_mode="webhook",
            status="active",
            secret_ref=secret_ref,
            allowed_hosts=[destination.hostname],
            created_by=created_by,
        )
        self.db.add(row)
        await self.db.flush()
        return self.serialize_subscription(row)

    async def set_status(self, *, project_id: int, ontology_id: int, subscription_id: int, status: str) -> dict[str, Any]:
        row = await self._load_subscription_any_status(project_id=project_id, subscription_id=subscription_id)
        if int(row.ontology_id) != int(ontology_id):
            raise DistributionError("分发订阅不属于当前本体")
        value = str(status or "").strip().lower()
        if value not in {"active", "paused", "retired"}:
            raise DistributionError("分发订阅状态无效")
        row.status = value
        await self.db.flush()
        return self.serialize_subscription(row)

    async def load_package(self, *, project_id: int, subscription: Any) -> dict[str, Any]:
        from app.models import OntologyModel
        from services.ontology_manager_service import OntologyManagerService
        from services.ontology_registry_service import build_registry_package
        from sqlalchemy import select

        ontology = await self.db.scalar(select(OntologyModel).where(
            OntologyModel.id == int(subscription.ontology_id),
            OntologyModel.project_id == int(project_id),
        ))
        if ontology is None:
            raise DistributionError("分发订阅所属本体不存在")
        version = await OntologyManagerService(self.db).get_published_version(
            project_id=project_id,
            ontology_id=int(subscription.ontology_id),
            ontology_version_id=subscription.ontology_version_id,
        )
        return build_registry_package(ontology=ontology, version_record=version)

    async def deliver(self, *, subscription_id: int, project_id: int, actor_id: int | None = None, preview: bool = True) -> dict[str, Any]:
        subscription = await self.load_subscription(project_id=project_id, subscription_id=subscription_id)
        destination = validate_destination(
            subscription.destination_url,
            allowed_hosts=set(getattr(subscription, "allowed_hosts", None) or []),
        )
        package = await self.load_package(project_id=project_id, subscription=subscription)
        ontology = package.get("ontology") if isinstance(package.get("ontology"), Mapping) else {}
        content_hash = str(ontology.get("content_hash") or "")
        version = str(ontology.get("version") or "")
        # Preview is the default control-plane operation.  Actual delivery is
        # enabled by the explicit API operation and uses the same package.
        if preview:
            return {
                "subscription": {"id": int(subscription.id), "name": str(subscription.name or ""), "destination": destination.url},
                "delivery": {"status": "preview", "content_hash": content_hash, "version": version},
            }
        secret = None
        secret_ref = str(getattr(subscription, "secret_ref", "") or "").strip()
        if secret_ref:
            from services.datasource_secret_service import DataSourceSecretService

            values = await DataSourceSecretService(self.db).resolve(
                project_id=project_id,
                secret_ref=secret_ref,
            )
            secret = str(values.get("webhook_secret") or values.get("secret") or "") or None
        headers = build_delivery_headers(version=version, content_hash=content_hash, secret=secret)
        from app.models.ontology_distribution import OntologyDistributionDelivery

        try:
            async with httpx.AsyncClient(
                timeout=30.0,
                follow_redirects=False,
                trust_env=False,
            ) as client:
                response = await client.post(
                    destination.url,
                    headers=headers,
                    content=_json(package).encode("utf-8"),
                )
            if 300 <= int(response.status_code) < 400:
                raise DistributionError("语义包分发目标不允许重定向")
            status = "delivered" if 200 <= int(response.status_code) < 300 else "failed"
            error_summary = None if status == "delivered" else f"目标返回 HTTP {int(response.status_code)}"
            delivery = OntologyDistributionDelivery(
                subscription_id=int(subscription.id),
                project_id=int(project_id),
                ontology_version_id=int(subscription.ontology_version_id),
                content_hash=content_hash,
                status=status,
                response_status=int(response.status_code),
                error_summary=error_summary,
                created_by=actor_id,
            )
            self.db.add(delivery)
            subscription.last_delivery_status = status
            subscription.last_delivered_at = datetime.now(timezone.utc) if status == "delivered" else getattr(subscription, "last_delivered_at", None)
            subscription.last_error = error_summary
            await self.db.flush()
            return {
                "subscription": {"id": int(subscription.id), "name": str(subscription.name or ""), "destination": destination.url},
                "delivery": {
                    "status": status,
                    "response_status": int(response.status_code),
                    "content_hash": content_hash,
                    "version": version,
                },
            }
        except DistributionError:
            raise
        except Exception as exc:
            delivery = OntologyDistributionDelivery(
                subscription_id=int(subscription.id),
                project_id=int(project_id),
                ontology_version_id=int(subscription.ontology_version_id),
                content_hash=content_hash,
                status="failed",
                response_status=None,
                error_summary=str(exc)[:500],
                created_by=actor_id,
            )
            self.db.add(delivery)
            subscription.last_delivery_status = "failed"
            subscription.last_error = str(exc)[:500]
            await self.db.flush()
            raise DistributionError("语义包分发请求失败") from exc


__all__ = [
    "DistributionDestination",
    "DistributionError",
    "OntologyDistributionService",
    "build_delivery_headers",
    "validate_destination",
]
