"""M3 target sink for the unified streaming publication pipeline."""

from __future__ import annotations

import asyncio
import re
import time
from typing import Any, Iterable, Sequence

from app.api.schemas import M3RelationPreviewPayload
from app.config import settings
from app.relation_cardinality import constrained_sides, relation_cardinality
from app.sync_io_metrics import measure_io
from app.targets.base import PipelineRunContext

from .client import (
    M3Transport,
    is_m3_already_exists_error,
    is_m3_drop_refused_error,
    is_m3_relation_write_retryable_error,
)
from .mql import M3MQLContract
from .normalization import extract_graph
from .preview import build_m3_relation_match_mql, m3_relation_edge_matches_payload, m3_relation_endpoint_identity
from .schema import build_add_class_field_mql, build_create_edge_mql, build_drop_class_field_mql
from app.m3_incremental import build_rename_field_mql


_RELATION_STATEMENT_PATTERN = re.compile(
    r"-\s*\[:(?P<relation>[A-Za-z_][A-Za-z0-9_]*)\]\s*->",
)
_DEFAULT_RELATION_RETRY_DELAYS = (1.0, 2.0, 3.0, 4.0, 5.0)
# M3 acknowledges a batch before its graph index is queryable.  Under the
# concurrent relation load used by publication, a short fixed window makes a
# successful write look missing.  Keep verification batched, but poll long
# enough for the target to converge (initial query + 60 seconds of backoff).
_DEFAULT_RELATION_VERIFY_DELAYS = (2.0, 4.0, 8.0, 16.0, 30.0)
# M3 每个类自动带的内置字段，结构收敛（drop column）时必须排除。
# 注意必须包含 name：M3 每个对象自动生成 name 字段（值等于 RID），不是本体属性。
_M3_SYSTEM_COLUMNS = frozenset({"_group", "_owner", "_tokens", "class", "day", "name", "tags", "vtime", "id"})


class M3SinkBatchError(RuntimeError):
    def __init__(self, *, record_kind: str, failures: list[dict[str, Any]]) -> None:
        self.record_kind = record_kind
        self.failures = failures
        self.retryable = bool(failures) and all(item.get("retryable") is True for item in failures)
        self.commit_unknown = any(item.get("commit_unknown") for item in failures)
        super().__init__(f"M3 {record_kind} 批次有 {len(failures)} 条记录执行失败")


class M3RelationConflict(ValueError):
    code = "target_relationship_cardinality_conflict"
    retryable = False

    def __init__(self, key, side, owner, old_peer, new_peer):
        self.details = {"relationship_key": key, "constrained_side": side, "object_id": owner,
                        "first_peer_id": old_peer, "last_peer_id": new_peer}
        super().__init__(f"M3 关系 {key} 的端点 {owner} 已连接 {old_peer}，无法再连接 {new_peer}。请核对基数或旧关系。")


class M3SinkVerificationError(RuntimeError):
    def __init__(
        self,
        verification: dict[str, Any],
        *,
        object_count: int = 0,
        relation_count: int = 0,
    ) -> None:
        self.verification = dict(verification or {})
        self.object_count = max(0, int(object_count))
        self.relation_count = max(0, int(relation_count))
        self.failures = [
            item
            for item in self.verification.get("samples") or []
            if isinstance(item, dict) and not item.get("matched")
        ]
        super().__init__(
            "M3 关系精确回读验证失败："
            f"{len(self.failures)} 条关系样本未匹配到目标关系和端点"
        )


class M3Sink:
    durable_across_process_restarts = True

    def __init__(
        self,
        target: dict[str, Any],
        *,
        concurrency: int | None = None,
        batch_rows: int | None = None,
        transport_factory=None,
        relation_retry_delays: Sequence[float] | None = None,
        relation_verify_delays: Sequence[float] | None = None,
        relation_verify_sample_limit: int = 20,
        relation_verify_concurrency: int | None = None,
        relation_verify_request_timeout: float | None = None,
    ) -> None:
        target_id = target.get("id") or target.get("target_id") or target.get("target_key") or "primary"
        self.target_key = f"m3:{target_id}"
        self.target = dict(target)
        self.capabilities = {
            "incremental": True,
            "upsert": True,
            # M3 原生支持按 RID 删除对象（实测 delete from /ns/cls where id='rid'
            # 后回读 count 减少）。墓碑（tombstone）语义 M3 无对应能力，仍关闭。
            "delete": True,
            "tombstone": False,
            # M3 支持 add/rename/drop column、drop class/edge type（2026-09-07 实测，
            # 见 docs/integration/m3-capability-matrix.md），但不支持字段类型变更与
            # 类重命名，故声明 review（破坏性 DDL 需按 ddl_mode 门禁，不能 auto）。
            "ddl": "review",
            "transactions": False,
            "idempotency": True,
            "checkpoint": True,
        }
        requested_concurrency = max(
            1,
            int(concurrency or settings.M3_WRITE_CONCURRENCY),
        )
        requested_batch_rows = max(
            1,
            int(batch_rows or settings.M3_WRITE_BATCH_ROWS),
        )
        # 运行时可调（性能调度），未下发时使用 settings 基线。
        from app.runtime_config import get_int_or_none

        max_concurrency = max(
            1,
            int(get_int_or_none("m3_write_max_concurrency") or settings.M3_WRITE_MAX_CONCURRENCY),
        )
        max_batch_rows = max(1, int(settings.M3_WRITE_MAX_BATCH_ROWS))
        max_inflight_rows = max(
            1,
            int(get_int_or_none("m3_write_max_inflight_rows") or settings.M3_WRITE_MAX_INFLIGHT_ROWS),
        )
        self.concurrency = min(
            requested_concurrency,
            max_concurrency,
            max_inflight_rows,
        )
        self.batch_rows = min(
            requested_batch_rows,
            max_batch_rows,
            max(1, max_inflight_rows // self.concurrency),
        )
        self.max_inflight_rows = max_inflight_rows
        # 对象多语句比关系更安全，可以在同一 inflight 预算内放大批：
        # 关系仍保持较小的 batch_rows（M3 服务端对大批关系会超时），
        # 对象减少 round-trip，关系不改变既有行为。
        self.object_batch_rows = (
            self.batch_rows
            if self.batch_rows < 100
            else min(
                max_batch_rows,
                max(self.batch_rows, min(250, max(1, max_inflight_rows // self.concurrency))),
            )
        )
        self.transport_factory = transport_factory or M3Transport.connect
        self.transport: M3Transport | None = None
        self.contract: M3MQLContract | None = None
        self.object_count = 0
        self.relation_count = 0
        self.delete_count = 0
        # 结构收敛时未执行的破坏性 DDL（drop column），按 ddl_mode=review 记录。
        self.destructive_ddl_plan: list[dict[str, Any]] = []
        # 目标侧拒绝执行的结构删除（drop class / drop edge type）：记为结构跳过并继续，
        # 避免一个类删不掉把整跑打成失败。
        self.structure_skips: list[dict[str, Any]] = []
        self.relation_retry_delays = tuple(
            float(value)
            for value in (
                relation_retry_delays
                if relation_retry_delays is not None
                else _DEFAULT_RELATION_RETRY_DELAYS
            )
        )
        self.relation_verify_delays = tuple(
            float(value)
            for value in (
                relation_verify_delays
                if relation_verify_delays is not None
                else _DEFAULT_RELATION_VERIFY_DELAYS
            )
        )
        self.relation_verify_sample_limit = max(0, int(relation_verify_sample_limit))
        self.relation_verify_concurrency = max(
            1,
            int(
                relation_verify_concurrency
                if relation_verify_concurrency is not None
                else settings.M3_RELATION_VERIFY_CONCURRENCY
            ),
        )
        self.relation_verify_request_timeout = max(
            1.0,
            float(
                relation_verify_request_timeout
                if relation_verify_request_timeout is not None
                else settings.M3_RELATION_VERIFY_REQUEST_TIMEOUT_SECONDS
            ),
        )
        self._relation_verification_payloads: dict[str | tuple[str, str, str], M3RelationPreviewPayload] = {}
        self._empty_namespace = False
        self._source_checked = frozenset()
        self._reference_recheck = False

    async def open(self, context: PipelineRunContext) -> None:
        if self.transport is not None:
            raise RuntimeError("M3 Sink 已经打开")
        self.contract = M3MQLContract(context.plan)
        self._source_checked = context.cardinality_checked_relationships
        self._suppress_destructive_ddl = context.suppress_destructive_ddl
        ontology = context.plan.get("ontology") if isinstance(context.plan.get("ontology"), dict) else {}
        self.attribute_renames: dict[str, dict[str, str]] = (
            ontology.get("attribute_renames") if isinstance(ontology.get("attribute_renames"), dict) else {}
        )
        self.object_count = 0
        self.relation_count = 0
        self.delete_count = 0
        self._relation_verification_payloads = {}
        self._reference_recheck = False
        self.transport = await self.transport_factory(
            self.target,
            timeout=float(settings.M3_STREAMING_REQUEST_TIMEOUT_SECONDS),
        )
        if isinstance(self.transport, M3Transport):
            self.transport.before_retry = self._guard_mutation
        report = context.report_target_preparation
        last_report = 0.0

        async def progress(detail: str, *, force: bool = False) -> None:
            nonlocal last_report
            now = time.monotonic()
            if report and (force or now - last_report >= 3):
                await report(detail)
                last_report = now

        await progress("正在确认 M3 命名空间和已有对象类", force=True)
        try:
            await self._execute_mutation(self.transport, self.contract.namespace_ddl)
        except Exception as exc:
            if not is_m3_already_exists_error(exc):
                raise
        existing_classes = await self.transport.fetch_class_fields(self.contract.namespace)
        self._empty_namespace = not existing_classes
        statements = self.contract.schema_after_namespace(existing_classes)
        for index, statement in enumerate(statements):
            await progress(f"正在准备 M3 目标结构，已处理 {index} / {len(statements)} 项", force=index == 0)
            try:
                await self._execute_mutation(self.transport, statement)
            except Exception as exc:
                if is_m3_already_exists_error(exc):
                    continue
                # 删除类/边被目标侧拒绝（类有数据、类仍被目标侧引用登记指向）属于
                # 目标既有状态，不是平台错误：记为结构跳过并继续收敛其余结构，
                # 避免一个类删不掉把整跑打成失败。
                if statement.lstrip().lower().startswith("drop ") and is_m3_drop_refused_error(exc):
                    parts = statement.strip().rstrip(";").split()
                    self.structure_skips.append({
                        "kind": "drop_refused",
                        "statement": statement.strip().rstrip(";"),
                        "target": parts[-1] if parts else "",
                        "reason": str(exc).strip().replace("\n", " ")[:400],
                    })
                    continue
                raise
        # ``create class if not exists`` 不会给已存在的类补新增字段。本体重建模
        # 或结构融合后，已有 M3 类会缺少新属性，导致对象写入报 field not exist。
        # 这里回读目标类现有字段，为缺失字段逐个 ``alter class ... add column``，
        # 使结构漂移在数据写入前收敛，且对无结构变更的发布保持幂等。
        await progress("正在回读 M3 目标字段并核对结构差异", force=True)
        # 新建类或边后重新读取实际字段。没有结构操作时复用本轮目标回读。
        remote = await self.transport.fetch_class_fields(self.contract.namespace) if statements else existing_classes
        await self._reconcile_class_fields(remote, progress)

    async def open_reference_recheck(self, context: PipelineRunContext, records) -> bool:
        """补偿复用已有结构；finish 的精确关系回读保证缺端点时不会误标已补齐。"""
        if self.transport is not None:
            raise RuntimeError("M3 Sink 已经打开")
        self.contract = M3MQLContract(context.plan)
        self._empty_namespace = False
        self._reference_recheck = True
        # 补偿以单驱动行的有界关系为单位，每条都要回读，不能沿用全量抽样口径。
        self.relation_verify_sample_limit = len(records)
        self._relation_verification_payloads = {}
        self.transport = await self.transport_factory(self.target,
            timeout=float(settings.M3_STREAMING_REQUEST_TIMEOUT_SECONDS))
        return True

    def _ddl_mode(self) -> str:
        """读取目标级 DDL 策略，控制结构收敛里的破坏性动作（drop column）。"""
        if getattr(self, '_suppress_destructive_ddl', False):
            return 'review'
        config = self.target.get("config") if isinstance(self.target.get("config"), dict) else {}
        policy = config.get("sync_execution_policy") if isinstance(config.get("sync_execution_policy"), dict) else {}
        return str(policy.get("ddl_mode") or "review").strip().lower()

    async def _reconcile_class_fields(self, remote, progress) -> None:
        """回读 M3 类已有字段，收敛结构漂移（rename + 补列 + 按 ddl_mode 删列）。

        字段重命名由发布计划 ``attribute_renames`` 映射驱动，执行
        ``alter class rename`` 保留数据。补列无条件执行；删列按目标级
        ``ddl_mode`` 门禁：auto 执行、review 记录、block 阻断。
        """
        contract, transport = self._require_open()
        # 读取失败一律上抛（2026-10-09）：此前 transport 内部先吞成 `{}`，这里再兜一层
        # `except Exception: return`，于是"读不到"被降级成"目标端没有字段"、补列被静默跳过，
        # 最后由 M3 以 `field not exist` 拒绝写入——症状在写入、病因在读取。
        # `fetch_class_fields` 现在只在**根清单确认命名空间确实不存在**时返回空映射。
        if not remote:
            # 留痕：空映射只可能是"命名空间新建"或"命名空间内尚无类"，本次确实无可收敛内容。
            # 不阻断写入，但如实记进发布结果，免得日后看到"没补列"却查不出缘由。
            self.structure_skips.append({
                "kind": "field_reconcile_skipped",
                "namespace": contract.namespace,
                "reason": "目标 M3 该命名空间没有可收敛的类字段（命名空间新建，或其中尚无类），本次未执行补列/改名/删列",
            })
            return
        # 字段重命名（保留数据）：按发布计划提供的旧名→新名映射执行。
        for class_name, renames in self.attribute_renames.items():
            existing = remote.get(class_name, set())
            for old_name, new_name in renames.items():
                if old_name not in existing or new_name in existing:
                    continue
                stmt = build_rename_field_mql(contract.namespace, class_name, old_name, new_name)
                await self._execute_mutation(transport, stmt)
                existing.discard(old_name)
                existing.add(new_name)
        ddl_mode = self._ddl_mode()
        for index, (class_name, local_types) in enumerate(contract.column_types.items()):
            await progress(f"正在核对 M3 字段，已检查 {index} / {len(contract.column_types)} 个类 · {class_name}")
            existing = remote.get(class_name, set())
            missing = sorted(
                name for name in local_types
                if name not in existing and name != "id"
            )
            for field_name in missing:
                field_type = local_types[field_name]
                statement = build_add_class_field_mql(
                    contract.namespace,
                    class_name,
                    {"name": field_name, "type": field_type, "comment": field_name},
                )
                try:
                    await self._execute_mutation(transport, statement)
                except Exception as exc:
                    if not is_m3_already_exists_error(exc):
                        raise
            local_names = {name for name in local_types if name != "id"}
            removed = sorted(
                name for name in existing
                if name not in local_names and name not in _M3_SYSTEM_COLUMNS
            )
            for field_name in removed:
                if ddl_mode == "auto":
                    await self._execute_mutation(transport,
                        build_drop_class_field_mql(contract.namespace, class_name, field_name)
                    )
                elif ddl_mode == "block":
                    raise RuntimeError(
                        f"目标 M3 命名空间 {contract.namespace} 的类 {class_name} "
                        f"存在待删除字段 {field_name}，但 DDL 策略为 block，已阻断发布。"
                    )
                else:
                    self.destructive_ddl_plan.append({
                        "kind": "drop_column",
                        "class": class_name,
                        "field": field_name,
                    })

    async def write_objects(self, records: Sequence[dict[str, Any]]) -> None:
        contract, transport = self._require_open()
        await self._execute_records(
            "object",
            (contract.object_statement(record) for record in records),
            transport,
            batch_rows=self.object_batch_rows,
            count_attribute="object_count",
        )

    async def delete_objects(self, records: Sequence[dict[str, Any]]) -> None:
        """按稳定身份删除 M3 对象（TargetSink 协议的软删除契约）。

        M3 的 ``delete from /ns/cls where id='rid'`` 会真正移除对象，且相关关系
        边随端点对象删除（实测回读确认）。删除语句对不存在的 id 幂等（M3 返回
        success=0 但无副作用），因此重复重放安全。
        """
        contract, transport = self._require_open()
        await self._execute_records(
            "object",
            (contract.delete_object_statement(record) for record in records),
            transport,
            count_attribute="delete_count",
        )

    async def write_relations(self, records: Sequence[dict[str, Any]]) -> None:
        contract, transport = self._require_open()
        await self._check_single_peer_assignments(records, contract, transport)
        for record in records:
            self._capture_relation_verification_payload(record, contract)
        await self._execute_records(
            "relation",
            (contract.relation_statement(record) for record in records),
            transport,
            count_attribute="relation_count",
        )

    async def _check_single_peer_assignments(self, records, contract, transport):
        assignments = {}
        for record in records:
            key = record.get("relationship_key")
            sides = constrained_sides(relation_cardinality(contract.relations.get(key, {})))
            for side in sides:
                opposite = "to" if side == "from" else "from"
                owner = contract.object_rid(record[side + "_class"], record[side + "_id"])
                peer = contract.object_rid(record[opposite + "_class"], record[opposite + "_id"])
                previous = assignments.setdefault((key, side, owner), peer)
                if previous != peer:
                    raise M3RelationConflict(key, side, owner, previous, peer)

        async def check(key, side, owner, peer):
            payload = M3RelationPreviewPayload(namespace=contract.namespace, relation_name=contract.relation_names[key],
                source_id=owner, direction="out" if side == "from" else "in", include_attributes=False)
            with measure_io("target_readback"):
                result = await asyncio.wait_for(transport.execute(build_m3_relation_match_mql(payload)),
                                                timeout=self.relation_verify_request_timeout)
            # A successful anchored match with no neighbors returns message=[] on M3.
            error = f"M3 未完整返回关系 {key} 端点 {owner} 的邻接结果，无法核验现有关系。"
            if not isinstance(result, dict) or result.get("status") != "ok" or not isinstance(result.get("message"), list):
                raise RuntimeError(error)
            for part in [result, *result["message"]]:
                if not isinstance(part, dict) or part.get("truncated") or part.get("has_more"):
                    raise RuntimeError(error)
            for item in result["message"]:
                graph = item.get("graph")
                if not isinstance(graph, dict) or not isinstance(graph.get("edges"), list) or graph.get("truncated") or graph.get("has_more"):
                    raise RuntimeError(error)
                for edge in graph["edges"]:
                    if not isinstance(edge, dict) or not m3_relation_edge_matches_payload(edge, payload):
                        raise RuntimeError(error)
                    existing = m3_relation_endpoint_identity(edge.get("target" if side == "from" else "source"), contract.namespace)
                    if not existing:
                        raise RuntimeError(error)
                    if existing != peer:
                        raise M3RelationConflict(key, side, owner, existing, peer)

        # The source gate covers within-run assignments in an initially empty namespace.
        probes = [(*identity, peer) for identity, peer in assignments.items()
                  if not (self._empty_namespace and identity[0] in self._source_checked)]
        for offset in range(0, len(probes), self.relation_verify_concurrency):
            await asyncio.gather(*(check(*probe) for probe in probes[offset:offset + self.relation_verify_concurrency]))

    def capture_relation_verification_records(
        self,
        records: Iterable[dict[str, Any]],
    ) -> None:
        """Capture a bounded sample even when sink checkpoints skip writes."""

        contract = self.contract
        if contract is None:
            raise RuntimeError("M3 Sink 尚未打开")
        for record in records:
            self._capture_relation_verification_payload(record, contract)
            if len(self._relation_verification_payloads) >= self.relation_verify_sample_limit:
                break

    async def finish(self) -> dict[str, Any]:
        if self.transport is None:
            raise RuntimeError("M3 Sink 尚未打开")
        transport = self.transport
        try:
            relation_verification = await self._verify_relation_edges(transport)
            if not relation_verification["verified"]:
                raise M3SinkVerificationError(
                    relation_verification,
                    object_count=self.object_count,
                    relation_count=self.relation_count,
                )
        finally:
            await transport.close()
            self.transport = None
        return {
            "target_key": self.target_key,
            "object_count": self.object_count,
            "relation_count": self.relation_count,
            "delete_count": self.delete_count,
            "destructive_ddl_plan": list(self.destructive_ddl_plan),
            "structure_skips": list(self.structure_skips),
            # 身份不可精确回查、但**已按原样写入**的对象（2026-10-11 分级口径）：
            # 不阻断本次写入（存量现场优先），但必须让运行记录/执行摘要查得到，
            # 否则"以后一加关系就失败"会变成事后无据可查的谜团。
            "unqueryable_object_identities": list(self.contract.unqueryable_object_identities)
            if self.contract is not None
            else [],
            "unqueryable_object_identity_count": (
                self.contract.unqueryable_object_identity_count if self.contract is not None else 0
            ),
            "endpoint": self.target.get("endpoint"),
            "relation_verification": relation_verification,
        }

    async def abort(self, _error: BaseException) -> None:
        if self.transport is not None:
            await self.transport.close()
            self.transport = None
        self._relation_verification_payloads = {}
        if self.contract is not None:
            self.contract.unqueryable_object_identities = []
            self.contract.unqueryable_object_identity_count = 0
        self.structure_skips = []

    def set_before_target_commit(self, guard) -> None:
        self.before_target_commit = guard

    def _guard_mutation(self):
        guard = getattr(self, "before_target_commit", None)
        if callable(guard):
            try:
                guard()
            except Exception as exc:
                exc.target_commit_denied = True
                raise

    async def _execute_mutation(self, transport, statement, *, data_write=False):
        self._guard_mutation()
        if data_write:
            with measure_io("target_write"):
                return await transport.execute(statement)
        return await transport.execute(statement)

    async def _execute_records(
        self,
        record_kind: str,
        statements: Iterable[str],
        transport: M3Transport,
        *,
        batch_rows: int | None = None,
        count_attribute: str | None = None,
    ) -> None:
        from app.release_execution import failure_is_retryable

        confirmed = 0

        def acknowledge(count: int) -> None:
            nonlocal confirmed
            confirmed += count
            if count_attribute:
                setattr(self, count_attribute, int(getattr(self, count_attribute)) + count)

        async def execute_one(index: int, batch: Sequence[str]):
            statement = ";\n".join(item.strip().rstrip(";") for item in batch) + ";"
            try:
                reply = await self._execute_mutation(transport, statement, data_write=True)
                if len(batch) > 1 and isinstance(reply, dict) and reply.get("idempotent"):
                    # A duplicate may stop a multi-statement request at its first row.
                    raise ValueError("M3 返回重复记录，需要逐条确认本批剩余记录")
                acknowledge(len(batch))
            except Exception as exc:
                if getattr(exc, "target_commit_denied", False):
                    raise
                if failure_is_retryable(exc):
                    return [{"index": index, "count": len(batch), "message": str(exc),
                             "statement": statement[:240], "retryable": True, "commit_unknown": True}]
                if len(batch) == 1:
                    if record_kind == "relation":
                        retry_error = await self._retry_relation_statement(
                            batch[0],
                            transport,
                            initial_error=exc,
                        )
                        if retry_error is None:
                            acknowledge(1)
                            return None
                        exc = retry_error
                    return [{
                        "index": index,
                        "count": 1,
                        "message": str(exc),
                        "statement": statement[:240],
                        "retryable": failure_is_retryable(exc),
                        "commit_unknown": failure_is_retryable(exc),
                    }]

                # Some M3 deployments reject multi-statement requests. Retry
                # only this bounded chunk so successful idempotent rows remain
                # safe to replay.
                failures: list[dict[str, Any]] = []
                for offset, single_statement in enumerate(batch):
                    single_error: BaseException | None = None
                    if record_kind == "relation":
                        single_error = await self._retry_relation_statement(
                            single_statement,
                            transport,
                        )
                    else:
                        try:
                            await self._execute_mutation(transport, single_statement, data_write=True)
                        except Exception as single_exc:
                            if getattr(single_exc, "target_commit_denied", False):
                                raise
                            single_error = single_exc
                    if single_error is None:
                        acknowledge(1)
                    if single_error is not None:
                        failures.append({
                            "index": index + offset,
                            "count": 1,
                            "message": str(single_error),
                            "statement": str(single_statement)[:240],
                            "retryable": failure_is_retryable(single_error),
                            "commit_unknown": failure_is_retryable(single_error),
                        })
                        if failure_is_retryable(single_error):
                            break
                return failures
            return None

        failures: list[dict[str, Any]] = []
        size = max(1, int(batch_rows or self.batch_rows))
        byte_limit = min(8 * 1024 * 1024, 32 * 1024 * 1024 // max(1, self.concurrency))

        def batches():
            chunk, total = [], 0
            for item in statements:
                item_size = len(item.encode("utf-8")) + 2
                if chunk and total + item_size > byte_limit:
                    yield chunk
                    chunk, total = [], 0
                chunk.append(item)
                total += item_size
                if len(chunk) >= size or total >= byte_limit:
                    yield chunk
                    chunk, total = [], 0
            if chunk:
                yield chunk

        iterator = batches()
        next_index = 0
        while True:
            window: list[tuple[int, list[str]]] = []
            for _ in range(self.concurrency):
                batch = next(iterator, None)
                if not batch:
                    break
                window.append((next_index, batch))
                next_index += len(batch)
            if not window:
                break
            failure_groups = await asyncio.gather(
                *(execute_one(index, batch) for index, batch in window),
                return_exceptions=True,
            )
            for group in failure_groups:
                if isinstance(group, BaseException):
                    raise group
            failures.extend(
                failure
                for group in failure_groups
                if group is not None
                for failure in group
            )
            if any(item.get("commit_unknown") for item in failures):
                break
        if failures:
            error = M3SinkBatchError(record_kind=record_kind, failures=failures)
            key = "uncheckpointed_relations_written" if record_kind == "relation" else "uncheckpointed_objects_written"
            error.target_write_progress = {key: confirmed, "partial_commit": bool(confirmed),
                                           "commit_unknown": error.commit_unknown}
            raise error

    async def _retry_relation_statement(
        self,
        statement: str,
        transport: M3Transport,
        *,
        initial_error: BaseException | None = None,
    ) -> BaseException | None:
        error = initial_error
        for attempt in range(len(self.relation_retry_delays) + 1):
            if error is None:
                try:
                    await self._execute_mutation(transport, statement, data_write=True)
                    return None
                except Exception as exc:
                    if getattr(exc, "target_commit_denied", False):
                        raise
                    error = exc
            if not is_m3_relation_write_retryable_error(error) or attempt >= len(self.relation_retry_delays):
                return error
            try:
                await self._ensure_relation_type(statement, transport)
            except Exception as ensure_error:
                if getattr(ensure_error, "target_commit_denied", False):
                    raise
                error = ensure_error
                if not is_m3_relation_write_retryable_error(error):
                    return error
            delay = max(0.0, self.relation_retry_delays[attempt])
            if delay:
                await asyncio.sleep(delay)
            error = None
        return error

    async def _ensure_relation_type(self, statement: str, transport: M3Transport) -> None:
        contract = self.contract
        if contract is None:
            return
        match = _RELATION_STATEMENT_PATTERN.search(str(statement))
        if not match:
            return
        resolved_name = match.group("relation")
        relation = next(
            (
                contract.relations[key]
                for key, value in contract.relation_names.items()
                if value == resolved_name
            ),
            {"edge_alias": resolved_name},
        )
        try:
            await self._execute_mutation(transport,
                build_create_edge_mql(
                    contract.namespace,
                    relation,
                    edge_name=resolved_name,
                )
            )
        except Exception as exc:
            if not is_m3_already_exists_error(exc):
                raise

    def _capture_relation_verification_payload(
        self,
        record: dict[str, Any],
        contract: M3MQLContract,
    ) -> None:
        if len(self._relation_verification_payloads) >= self.relation_verify_sample_limit:
            return
        relationship_key = str(record.get("relationship_key") or "").strip()
        if not relationship_key:
            return
        relation_name = contract.relation_names.get(relationship_key)
        if not relation_name:
            return
        source_id = contract.object_rid(
            record.get("from_class"),
            record.get("from_id"),
        )
        target_id = contract.object_rid(
            record.get("to_class"),
            record.get("to_id"),
        )
        verification_key = (relationship_key, source_id, target_id) if self._reference_recheck else relationship_key
        if verification_key in self._relation_verification_payloads:
            return
        self._relation_verification_payloads[verification_key] = M3RelationPreviewPayload(
            source_id=source_id,
            relation_name=relation_name,
            target_id=target_id,
            namespace=contract.namespace,
            direction="out",
            max_hops=1,
            include_attributes=True,
        )

    async def _verify_relation_edges(self, transport: M3Transport) -> dict[str, Any]:
        payloads = list(self._relation_verification_payloads.values())
        samples = [
            {
                "relation": payload.relation_name,
                "source": payload.source_id,
                "target": payload.target_id,
                "mql": build_m3_relation_match_mql(payload),
                "matched": False,
                "edge_count": 0,
                "matched_edge_count": 0,
                "attempts": 0,
            }
            for payload in payloads
        ]
        pending = set(range(len(payloads)))
        request_count = 0

        async def query_batch(indices: list[int]) -> None:
            """Read bounded exact samples concurrently.

            M3's match endpoint returns one graph for a query and does not
            provide a reliable multi-match response contract.  A class
            wildcard is also unsafe because it scans every edge in a large
            object class.  Keep verification batched at the scheduler level:
            issue a bounded number of exact source/relation/target queries in
            parallel, then match each response locally.
            """

            nonlocal request_count
            if not indices:
                return
            async def query_one(index: int) -> None:
                nonlocal request_count
                request_count += 1
                payload = payloads[index]
                sample = samples[index]
                exact_mql = build_m3_relation_match_mql(payload)
                try:
                    with measure_io("target_readback"):
                        result = await asyncio.wait_for(
                            transport.execute(exact_mql),
                            timeout=self.relation_verify_request_timeout,
                        )
                except Exception as exc:
                    sample["error"] = str(exc)[:500]
                    return

                graphs = self._extract_relation_verification_graphs(result or {})
                edges = [
                    edge
                    for graph in graphs
                    for edge in graph.get("edges") or []
                    if isinstance(edge, dict)
                ]
                matched_edges = [
                    edge
                    for edge in edges
                    if m3_relation_edge_matches_payload(edge, payload)
                ]
                sample.pop("error", None)
                sample["edge_count"] = len(edges)
                sample["matched_edge_count"] = len(matched_edges)
                sample["matched"] = bool(matched_edges)
                if matched_edges:
                    sample["matched_edges"] = matched_edges[:5]
                    pending.discard(index)

            for offset in range(0, len(indices), self.relation_verify_concurrency):
                await asyncio.gather(
                    *(query_one(index) for index in indices[offset:offset + self.relation_verify_concurrency])
                )

        for attempt in range(1, len(self.relation_verify_delays) + 2):
            if not pending:
                break
            for sample in samples:
                sample["attempts"] = attempt
            await query_batch(sorted(pending))
            if pending and attempt <= len(self.relation_verify_delays):
                delay = max(0.0, self.relation_verify_delays[attempt - 1])
                if delay:
                    await asyncio.sleep(delay)

        matched = len(samples) - len(pending)
        return {
            "verified": matched == len(samples),
            "mode": "m3_match_relation_batch",
            "checked": len(samples),
            "matched": matched,
            "unmatched": len(samples) - matched,
            "request_count": request_count,
            "samples": samples,
        }

    @staticmethod
    def _extract_relation_verification_graphs(
        payload: dict[str, Any],
    ) -> list[dict[str, Any]]:
        """Normalize one or many M3 match results without issuing per-sample reads."""

        graphs: list[dict[str, Any]] = []
        for key in ("message", "data", "result", "items"):
            value = payload.get(key)
            items = value if isinstance(value, list) else [value]
            for item in items:
                if not isinstance(item, dict):
                    continue
                graph = item.get("graph")
                if isinstance(graph, dict):
                    graphs.append({
                        "nodes": graph.get("nodes") if isinstance(graph.get("nodes"), list) else [],
                        "edges": graph.get("edges") if isinstance(graph.get("edges"), list) else [],
                    })
                elif isinstance(item.get("edges"), list):
                    graphs.append({
                        "nodes": item.get("nodes") if isinstance(item.get("nodes"), list) else [],
                        "edges": item.get("edges"),
                    })
        if graphs:
            return graphs
        graph = extract_graph(payload)
        return [graph] if graph.get("raw") is not None else []

    def _require_open(self) -> tuple[M3MQLContract, M3Transport]:
        if self.contract is None or self.transport is None:
            raise RuntimeError("M3 Sink 尚未打开")
        return self.contract, self.transport


__all__ = ["M3Sink", "M3SinkBatchError", "M3SinkVerificationError"]
