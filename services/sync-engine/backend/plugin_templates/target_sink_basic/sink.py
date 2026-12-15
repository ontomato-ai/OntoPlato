"""Empty implementation of the DataGov TargetSink contract."""
from __future__ import annotations

from typing import Any, Sequence


class CustomTargetSink:
    durable_across_process_restarts = False
    capabilities = {
        "incremental": False,
        "upsert": False,
        "delete": False,
        "tombstone": False,
        "idempotency": False,
        "checkpoint": False,
        "transactions": False,
    }

    def __init__(self, target: dict[str, Any], **_kwargs: Any) -> None:
        self.target = target
        self.target_key = str(target.get("target_key") or "custom_target")

    async def open(self, context) -> None:
        del context
        raise NotImplementedError("请先实现连接、结构准备和恢复语义")

    async def write_objects(self, records: Sequence[dict[str, Any]]) -> None:
        del records
        raise NotImplementedError

    async def write_relations(self, records: Sequence[dict[str, Any]]) -> None:
        del records
        raise NotImplementedError

    async def delete_objects(self, records: Sequence[dict[str, Any]]) -> None:
        del records
        raise NotImplementedError

    async def tombstone_objects(self, records: Sequence[dict[str, Any]]) -> None:
        del records
        raise NotImplementedError

    async def finish(self) -> dict[str, Any]:
        raise NotImplementedError

    async def abort(self, error: BaseException) -> None:
        del error


def build_sink(target: dict[str, Any], **kwargs: Any) -> CustomTargetSink:
    return CustomTargetSink(target, **kwargs)
