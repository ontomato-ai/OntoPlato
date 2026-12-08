"""Target plugin contract for the single publication pipeline."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Protocol, Sequence


@dataclass(frozen=True)
class PipelineRunContext:
    run_id: str
    project_id: int
    release_batch_id: int | None
    plan_id: str
    plan_checksum: str
    plan: dict[str, Any]
    # 由运行时在全量暂存校验后设置，不从发布计划或用户请求读取。
    cardinality_checked_relationships: frozenset[str] = frozenset()
    verify_committed_relation_edges: bool = False
    suppress_destructive_ddl: bool = False
    report_target_preparation: Callable[[str], Awaitable[None]] | None = None


class TargetSink(Protocol):
    target_key: str
    durable_across_process_restarts: bool
    capabilities: dict[str, Any]

    async def open(self, context: PipelineRunContext) -> None: ...

    async def write_objects(self, records: Sequence[dict[str, Any]]) -> None: ...

    async def write_relations(self, records: Sequence[dict[str, Any]]) -> None: ...

    async def delete_objects(self, records: Sequence[dict[str, Any]]) -> None: ...

    async def tombstone_objects(self, records: Sequence[dict[str, Any]]) -> None: ...

    async def finish(self) -> dict[str, Any]: ...

    async def abort(self, error: BaseException) -> None: ...


__all__ = ["PipelineRunContext", "TargetSink"]
