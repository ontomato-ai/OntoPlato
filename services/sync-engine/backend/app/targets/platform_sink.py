"""TargetSink implementation that sends explicit sync writes through the platform channel.

This sink never opens a target database connection: every write goes through PlatformWriteClient to the
data-engine explicit DataAdapter endpoints. It is not registered in the target plugin registry yet.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any, Sequence

from app.targets.base import PipelineRunContext
from app.targets.platform_writer import PlatformWriteClient


class PlatformTargetSink:
    def __init__(
        self,
        *,
        target_key: str,
        client: PlatformWriteClient,
        sandbox_id: str,
        domain_id: str,
        class_names: Sequence[str],
        edge_types: Sequence[str] = (),
        durable_across_process_restarts: bool = True,
    ) -> None:
        self.target_key = target_key
        self._client = client
        self._sandbox_id = sandbox_id
        self._domain_id = domain_id
        self._class_names = list(class_names)
        self._edge_types = list(edge_types)
        self.durable_across_process_restarts = durable_across_process_restarts
        self.capabilities = {
            "incremental": True, "upsert": True, "delete": True, "tombstone": True,
            "ddl": "review", "transactions": True, "idempotency": True, "checkpoint": False,
        }
        self.context: PipelineRunContext | None = None
        self.object_count = 0
        self.relation_count = 0
        self.delete_count = 0

    async def open(self, context: PipelineRunContext) -> None:
        self.context = context
        await self._client.materialize(
            class_names=self._class_names, edge_types=self._edge_types,
            sandbox_id=self._sandbox_id, domain_id=self._domain_id,
        )

    def _object_payload(self, record: dict[str, Any]) -> dict[str, Any]:
        values = record.get("values") or {}
        if not isinstance(values, dict):
            raise ValueError("pipeline object values must be an object")
        # The pipeline identity is authoritative even when a mapped value also carries an `object_id` key.
        payload = dict(values)
        payload["object_id"] = record.get("object_id")
        return payload

    async def write_objects(self, records: Sequence[dict[str, Any]]) -> None:
        grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for record in records:
            grouped[str(record.get("class_name") or "")].append(self._object_payload(record))
        for class_name, objects in grouped.items():
            if not class_name:
                raise ValueError("pipeline object is missing class_name")
            count = await self._client.batch_upsert(
                class_name=class_name, objects=objects, sandbox_id=self._sandbox_id, domain_id=self._domain_id
            )
            self.object_count += count

    async def write_relations(self, records: Sequence[dict[str, Any]]) -> None:
        edges = [
            {
                "relationName": str(record.get("relationship_key") or record.get("edge_name") or ""),
                "sourceClassName": str(record.get("from_class") or ""),
                "sourceObjId": str(record.get("from_id") or ""),
                "targetClassName": str(record.get("to_class") or ""),
                "targetObjId": str(record.get("to_id") or ""),
            }
            for record in records
        ]
        if any(not edge["relationName"] or not edge["sourceObjId"] or not edge["targetObjId"] for edge in edges):
            raise ValueError("pipeline relation is missing identity fields")
        count = await self._client.upsert_relations(edges=edges, sandbox_id=self._sandbox_id, domain_id=self._domain_id)
        self.relation_count += count

    async def delete_objects(self, records: Sequence[dict[str, Any]]) -> None:
        grouped: dict[str, list[str]] = defaultdict(list)
        for record in records:
            grouped[str(record.get("class_name") or "")].append(str(record.get("object_id") or ""))
        for class_name, keys in grouped.items():
            if not class_name or any(not key for key in keys):
                raise ValueError("pipeline delete record is missing class_name or object_id")
            count = await self._client.batch_delete(
                class_name=class_name, primary_keys=keys, sandbox_id=self._sandbox_id, domain_id=self._domain_id
            )
            self.delete_count += count

    async def tombstone_objects(self, records: Sequence[dict[str, Any]]) -> None:
        await self.delete_objects(records)

    async def finish(self) -> dict[str, Any]:
        return {"objects_written": self.object_count, "relations_written": self.relation_count, "objects_deleted": self.delete_count}

    async def abort(self, error: BaseException) -> None:
        return None


def build_platform_sink(target: dict[str, Any], **kwargs: Any) -> PlatformTargetSink:
    config = dict(target.get("config") or {})
    auth = dict(target.get("auth_config") or {})
    base_url = str(config.get("platform_base_url") or "").strip()
    if not base_url:
        raise ValueError("platform target requires config.platform_base_url")
    token = str(auth.get("service_token") or "").strip()
    sandbox_id = str(config.get("sandbox_id") or "").strip()
    domain_id = str(config.get("domain_id") or "").strip()
    if not domain_id:
        raise ValueError("platform target requires config.domain_id; sandbox_id may be empty for the domain's real data source")
    class_names = list(config.get("class_names") or config.get("selected_classes") or [])
    edge_types = list(config.get("edge_types") or [])
    return PlatformTargetSink(
        target_key=str(target.get("target_key") or "platform"),
        client=PlatformWriteClient(base_url, service_token=token or None),
        sandbox_id=sandbox_id, domain_id=domain_id,
        class_names=class_names, edge_types=edge_types, **kwargs,
    )


def test_platform_connection(target: dict[str, Any]) -> dict[str, Any]:
    config = dict(target.get("config") or {})
    base_url = str(config.get("platform_base_url") or "").strip()
    if not base_url:
        return {"status": "failed", "target_type": "platform", "message": "platform_base_url is required"}
    import socket
    from urllib.parse import urlparse
    parsed = urlparse(base_url)
    host = parsed.hostname
    if not host:
        return {"status": "failed", "target_type": "platform", "message": "platform_base_url is not a valid URL"}
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        with socket.create_connection((host, port), timeout=3):
            pass
    except OSError as error:
        return {"status": "failed", "target_type": "platform", "message": f"platform_base_url unreachable: {error}"}
    return {"status": "success", "target_type": "platform"}
