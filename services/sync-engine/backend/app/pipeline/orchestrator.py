"""Bounded, resumable orchestration for every publication target."""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
import sys
from contextlib import AsyncExitStack, aclosing
from dataclasses import replace
from datetime import datetime, timezone
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from typing import Any, Iterator, Optional

from app.config import settings
from app.sources.relation_candidate_index import CandidateIndex
from app.sources.wire_values import decode_wire_value, encode_wire_value
from app.release_progress import source_scan_progress, write_progress_from_records
from app.release_execution import ReleaseJobLeaseLost
from app.sync_io_metrics import collect_sync_io, io_snapshot
from app.failure_accounting import failure_accounting_from_code_counts
from app.relation_cardinality import conflict_sample, constrained_sides, relation_cardinality
from app.publication.context import (
    is_materializable_relationship,
    waived_relationship_keys as _waived_relationship_keys_from_plan,
)
from app.publication.contracts import validate_publication_plan
from app.publication.quality import (
    IDENTITY_CONFLICT_POLICY_EXCLUDE,
    normalize_identity_conflict_policy,
    build_execution_skip_scope,
    data_sync_skip_receipts,
)

logger = logging.getLogger(__name__)
# 同步耗时/阶段指标按 INFO 输出，便于内网直接 docker logs 定位慢点。
logger.setLevel(logging.INFO)
# data-sync 运行在 uvicorn 下，使用其已配置的 handler 保证 docker logs 可见。
observability_logger = logging.getLogger("uvicorn.error")
from app.targets.base import PipelineRunContext, TargetSink

from .source_io import SourceIO
from .identity_window import IdentityWindow
from .mapping_ir import (
    MappingIRContractError,
    MappingIRExecutor,
    RowFailure,
    _class_identity_rule,
    _canonical_source_token,
    _joins_for_relationship,
)
from .record_progress import RecordProgress
from .ordered_transform import ordered_transform_batches
from .staging import PipelineStageRepository
from .streaming_stage import (
    StreamingStage,
    StreamingStageOverflow,
    StreamingStageRepository,
)


_DEFAULT_SOURCE_BATCH_SIZE = 1_000
_DEFAULT_SOURCE_BATCH_MAX_BYTES = 32 * 1024 * 1024
_DEFAULT_RELATION_CONTEXT_PAGE_ROWS = 200
_DEFAULT_RELATION_CONTEXT_PAGE_BYTES = 8 * 1024 * 1024
_DEFAULT_OUTPUT_BATCH_RECORDS = 10_000
# 运行结果里最多带多少条"被跳过的行"明细（完整清单按 run 持久化在 pipeline_failures，
# 走"数据同步记录 → 问题清单"分页查询，不塞进 task 的 JSON 摘要）。
SKIPPED_ROW_SAMPLE_LIMIT = 50
# 可跳过的行级失败 code：都是**源值**层面的问题（类型转不了、日期格式不认识、
# LLM 结构化抽不到值），用户改不了源库，跳过并列出即可；身份表达式占位符这类
# 配置错误不在其中，仍然阻断（见 orchestrator 里的 quality gate）。
SKIPPABLE_ROW_FAILURE_CODES = frozenset({
    "mapping_conversion_error",
    # 空身份/身份字段为空：属于源数据问题（不是配置错误），跳过该行并列出，
    # 不能静默丢对象（2026-11-04 D5）。
    "identity_value_missing",
    "llm_structuring_error",
    "llm_structuring_validation_error",
    # 目标库的单行写入失败（超长/类型/约束）也应记录后跳过，不能拖垮整次同步。
    "target_write_error",
    # 单表结构失败（类型不支持/建表或补列被拒）记录后跳过该表，其他表继续。
    "target_schema_error",
    "relation_fanout_limit_exceeded",
})
_PIPELINE_GATE_LOCK = threading.Lock()
_PIPELINE_GATE: Optional["_PipelineResourceGate"] = None


def _positive_limit(value: Any, *, name: str) -> int:
    try:
        normalized = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} 必须是正整数") from exc
    if normalized <= 0:
        raise ValueError(f"{name} 必须是正整数")
    return normalized


def _resolve_m3_edge_names(
    relationships: Iterable[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """把关系定义解析成 relationship_key → M3 边类型元数据。

    M3 的关系类型在同一命名空间内必须唯一，而本体谓词允许在不同端点对之间重复；
    平台对**重名谓词**改用完整关系键作为 M3 边类型名
    （``targets/m3/schema.py::resolve_relation_edge_names``）。这里把最终边类型一并
    透出，用户按业务谓词回查 M3 时才不会误以为「关系没写进去」。
    """

    items = [dict(item) for item in relationships if isinstance(item, dict)]
    if not items:
        return {}
    try:
        from app.targets.m3.schema import (  # noqa: PLC0415
            m3_relation_type_name,
            resolve_relation_edge_names,
        )

        resolved_names = resolve_relation_edge_names(items)
    except Exception:
        return {}
    meta: dict[str, dict[str, Any]] = {}
    for item, resolved in zip(items, resolved_names):
        key = str(item.get("relationship_key") or "").strip()
        resolved_text = str(resolved or "").strip()
        if not key or not resolved_text:
            continue
        predicate = str(item.get("edge_name") or "").strip()
        try:
            predicate_name = m3_relation_type_name(predicate) if predicate else ""
        except Exception:
            predicate_name = ""
        meta[key] = {
            "m3_edge_name": resolved_text,
            "m3_edge_predicate": predicate_name,
            "m3_edge_name_scoped": bool(
                predicate_name and resolved_text != predicate_name
            ),
        }
    return meta


def enrich_relationship_quality(
    relationship_quality: Iterable[dict[str, Any]],
    plan: dict[str, Any],
) -> list[dict[str, Any]]:
    """把关系质量记录补上业务元数据，供前端把「无法建立关联」讲清楚。

    每条记录补充：关系中文谓词（edge_alias）、英文谓词（edge_name）、
    两端对象的中文名与技术键（from/to 的 name_zh/class_name）、关系说明。
    """

    ontology = plan.get("ontology") if isinstance(plan.get("ontology"), dict) else {}
    relationships = [
        dict(item)
        for item in (ontology.get("relationships") or ontology.get("relations") or [])
        if isinstance(item, dict)
    ]
    relation_meta = {
        str(item.get("relationship_key") or "").strip(): item
        for item in relationships
        if str(item.get("relationship_key") or "").strip()
    }
    m3_edge_meta = _resolve_m3_edge_names(relationships)
    classes = [
        dict(item)
        for item in (ontology.get("classes") or [])
        if isinstance(item, dict)
    ]
    class_meta = {
        str(item.get("class_name") or item.get("entity_key") or "").strip(): item
        for item in classes
        if str(item.get("class_name") or item.get("entity_key") or "").strip()
    }

    enriched: list[dict[str, Any]] = []
    for record in relationship_quality:
        if not isinstance(record, dict):
            enriched.append(record)
            continue
        item = dict(record)
        key = str(item.get("relationship_key") or "").strip()
        meta = relation_meta.get(key) or {}
        from_key = str(meta.get("from_class") or "").strip()
        to_key = str(meta.get("to_class") or "").strip()
        from_meta = class_meta.get(from_key) or {}
        to_meta = class_meta.get(to_key) or {}
        item["relationship_label"] = (
            str(meta.get("edge_alias") or meta.get("edge_name") or key).strip() or key
        )
        item["relationship_name"] = str(meta.get("edge_alias") or "").strip()
        item["relationship_english_name"] = str(meta.get("edge_name") or "").strip()
        item["from_class_key"] = from_key
        item["from_class_name"] = str(from_meta.get("name_zh") or from_meta.get("class_alias") or from_key).strip()
        item["to_class_key"] = to_key
        item["to_class_name"] = str(to_meta.get("name_zh") or to_meta.get("class_alias") or to_key).strip()
        item["relationship_description"] = str(meta.get("description") or "").strip()
        edge_meta = m3_edge_meta.get(key) or {}
        if edge_meta:
            item.update(edge_meta)
        enriched.append(item)
    return enriched


def enrich_class_progress(
    class_progress: Iterable[dict[str, Any]],
    plan: dict[str, Any],
) -> list[dict[str, Any]]:
    """为 class_progress 补上业务元数据，前端才能讲清「哪个对象 / 哪段关系」。

    对象行补：中文名（class_label）与中文注释（class_comment / class_name_zh）；
    关系行补：关系中文谓词（relationship_label）与两端对象中文名
    （from_class_name / to_class_name），并保留技术键供排查。
    """

    ontology = plan.get("ontology") if isinstance(plan.get("ontology"), dict) else {}
    classes = [
        dict(item)
        for item in (ontology.get("classes") or [])
        if isinstance(item, dict)
    ]
    class_meta = {
        str(item.get("class_name") or item.get("entity_key") or "").strip(): item
        for item in classes
        if str(item.get("class_name") or item.get("entity_key") or "").strip()
    }
    relationships = [
        dict(item)
        for item in (ontology.get("relationships") or ontology.get("relations") or [])
        if isinstance(item, dict)
    ]
    relation_meta = {
        str(item.get("relationship_key") or "").strip(): item
        for item in relationships
        if str(item.get("relationship_key") or "").strip()
    }
    m3_edge_meta = _resolve_m3_edge_names(relationships)

    enriched: list[dict[str, Any]] = []
    for record in class_progress:
        if not isinstance(record, dict):
            enriched.append(record)
            continue
        item = dict(record)
        class_type = str(item.get("class_type") or "").strip().lower()
        key = str(item.get("class_name") or "").strip()
        if class_type == "relation":
            meta = relation_meta.get(key) or {}
            from_key = str(
                meta.get("from_class") or meta.get("source_entity_key") or ""
            ).strip()
            to_key = str(
                meta.get("to_class") or meta.get("target_entity_key") or ""
            ).strip()
            from_meta = class_meta.get(from_key) or {}
            to_meta = class_meta.get(to_key) or {}
            item["relationship_label"] = (
                str(meta.get("edge_alias") or meta.get("edge_name") or key).strip() or key
            )
            item["relationship_name"] = str(meta.get("edge_alias") or "").strip()
            item["relationship_english_name"] = str(meta.get("edge_name") or "").strip()
            item["from_class_key"] = from_key
            item["from_class_name"] = str(
                from_meta.get("name_zh") or from_meta.get("class_alias") or from_key
            ).strip()
            item["to_class_key"] = to_key
            item["to_class_name"] = str(
                to_meta.get("name_zh") or to_meta.get("class_alias") or to_key
            ).strip()
            item["relationship_description"] = str(meta.get("description") or "").strip()
            edge_meta = m3_edge_meta.get(key) or {}
            if edge_meta:
                item.update(edge_meta)
            if not item.get("class_label") or item.get("class_label") == key:
                item["class_label"] = item["relationship_label"]
        else:
            meta = class_meta.get(key) or {}
            chinese_name = str(
                meta.get("name_zh") or meta.get("class_alias") or ""
            ).strip()
            if chinese_name and (
                not item.get("class_label") or item.get("class_label") == key
            ):
                item["class_label"] = chinese_name
            item["class_name_zh"] = chinese_name
            item["class_comment"] = str(
                meta.get("description") or meta.get("comment") or ""
            ).strip()
        enriched.append(item)
    return enriched


class _PipelineResourceGate:
    """A process-wide permit shared by pipeline event loops and worker threads.

    上限可在运行时通过「性能调度」调整：每次获取许可时刷新当前值，
    只限制新进入的管道运行，不打断进行中的任务。全局单例保证不同
    时刻发起、使用不同上限值的运行共享同一份许可计数。
    """

    def __init__(self, initial_limit: int) -> None:
        self._condition = threading.Condition()
        self._active = 0
        self._limit = max(1, int(initial_limit))
        self._fallback_limit = self._limit

    def _current_limit(self) -> int:
        try:
            from app.runtime_config import get_int

            return max(1, int(get_int("data_sync_pipeline_max_concurrent_runs")))
        except Exception:
            return self._fallback_limit

    def _acquire_blocking(self) -> None:
        with self._condition:
            limit = self._current_limit()
            self._limit = limit
            while self._active >= self._limit:
                self._condition.wait()
            self._active += 1

    def _release_blocking(self) -> None:
        with self._condition:
            self._active = max(0, self._active - 1)
            self._condition.notify_all()

    async def __aenter__(self) -> "_PipelineResourceGate":
        acquisition = asyncio.create_task(asyncio.to_thread(self._acquire_blocking))
        try:
            await asyncio.shield(acquisition)
        except asyncio.CancelledError:
            # ``to_thread`` may acquire after the waiting coroutine is
            # cancelled. Return that permit in its completion callback.
            def release_if_acquired(task: asyncio.Task[bool]) -> None:
                try:
                    if task.result():
                        self._release_blocking()
                except BaseException:
                    pass

            acquisition.add_done_callback(release_if_acquired)
            raise
        return self

    async def __aexit__(self, *_args: Any) -> None:
        self._release_blocking()


def _pipeline_resource_gate(limit: int) -> _PipelineResourceGate:
    """Return the shared process-wide pipeline resource gate.

    The initial limit comes from settings (baseline); the runtime performance
    registry can adjust it without a restart.
    """

    global _PIPELINE_GATE
    normalized_limit = _positive_limit(
        limit,
        name="DATA_SYNC_PIPELINE_MAX_CONCURRENT_RUNS",
    )
    with _PIPELINE_GATE_LOCK:
        if _PIPELINE_GATE is None:
            _PIPELINE_GATE = _PipelineResourceGate(normalized_limit)
        return _PIPELINE_GATE


def _payload_size_bytes(value: Any) -> int:
    return len(
        json.dumps(
            value,
            ensure_ascii=False,
            separators=(",", ":"),
            default=str,
        ).encode("utf-8")
    )


def _paginate_relation_contexts(
    contexts: list[dict[str, Any]],
    *,
    max_rows: int,
    max_bytes: int,
) -> Iterator[list[dict[str, Any]]]:
    """按行数和字节双上限切关系上下文页（宽行/长文本场景防止单页过大）。"""

    page: list[dict[str, Any]] = []
    page_bytes = 0
    for context in contexts:
        size = _payload_size_bytes(context)
        if page and (
            len(page) >= max(1, int(max_rows))
            or page_bytes + size > max(1, int(max_bytes))
        ):
            yield page
            page = []
            page_bytes = 0
        page.append(context)
        page_bytes += size
    if page:
        yield page


class PipelineResourceLimitExceeded(RuntimeError):
    """A source run exceeded a configured row, byte or relation budget."""

    def __init__(
        self,
        *,
        code: str,
        limit: int,
        observed: int,
        detail: str,
    ) -> None:
        self.code = str(code)
        self.limit = int(limit)
        self.observed = int(observed)
        super().__init__(
            f"同步资源预算已超限：{detail}；limit={self.limit}, observed={self.observed}"
        )


class _RunResourceBudget:
    """观测运行中的行数/字节数，不做任何累计总量硬限制。

    用户不应该在同步前计算数据量；峰值由源批次/关系页的 page bytes 控制，
    断点由 checkpoint 控制。这里保留计数仅用于日志/结果观测。
    """

    def __init__(
        self,
        *,
        max_source_rows: int | None = None,
        max_payload_bytes: int | None = None,
        max_relation_result_rows: int | None = None,
        initial_source_rows: int = 0,
        payload_budget_mode: str | None = None,
    ) -> None:
        self.source_rows = max(0, int(initial_source_rows))
        self.payload_bytes = 0
        self.relation_result_rows = 0
        self.relation_context_rows = 0
        self.relation_context_bytes = 0

    def reserve_source_row(self, row: dict[str, Any]) -> None:
        self.source_rows += 1
        self.payload_bytes += _payload_size_bytes(row)

    def reserve_payload_bytes(self, byte_count: int) -> None:
        self.payload_bytes += max(0, int(byte_count))

    def reserve_outputs(self, outputs: Iterable[Any]) -> int:
        total_bytes = 0
        for output in outputs:
            self.relation_result_rows += len(output.relations)
            byte_count = _payload_size_bytes({
                    "objects": [vars(item) for item in output.objects],
                    "relations": [vars(item) for item in output.relations],
                    "relation_quality": [vars(item) for item in output.relation_quality],
                    "failures": [vars(item) for item in output.failures],
                })
            self.reserve_payload_bytes(byte_count)
            total_bytes += byte_count
        return total_bytes

    def reserve_relation_contexts(self, contexts: Any) -> None:
        self.relation_context_rows += sum(
            len(values)
            for relations in (contexts or {}).values()
            if isinstance(relations, dict)
            for values in relations.values()
            if isinstance(values, list)
        )
        self.relation_context_bytes += _payload_size_bytes(contexts)
        self.reserve_payload_bytes(0)


def _batches(items: Iterable[dict[str, Any]], size: int, *, group: str | None = None) -> Iterator[list[dict[str, Any]]]:
    batch: list[dict[str, Any]] = []
    for item in items:
        if group and batch and batch[0][group] != item[group]:
            yield batch
            batch = []
        batch.append(item)
        if len(batch) >= size:
            yield batch
            batch = []
    if batch:
        yield batch


def _checkpoint_key(value: Any) -> tuple[str, str] | None:
    if not value:
        return None
    try:
        values = json.loads(str(value))
    except (TypeError, ValueError, json.JSONDecodeError):
        return None
    if not isinstance(values, list) or len(values) != 2:
        return None
    return str(values[0]), str(values[1])


def _checkpoint_values(value: Any) -> tuple[str, ...] | None:
    """解析任意长度 checkpoint key（对象增量水位是 updated_at/class/id 三元组）。"""

    if not value:
        return None
    try:
        values = json.loads(str(value))
    except (TypeError, ValueError, json.JSONDecodeError):
        return None
    if not isinstance(values, list) or not values:
        return None
    return tuple(str(item) for item in values)


def _sink_delete_mode(sink: Any) -> str:
    """Resolve the effective delete propagation mode for one target sink."""

    explicit = str(getattr(sink, "delete_mode", "") or "").strip().lower()
    if explicit in {"soft_delete", "tombstone"}:
        return explicit
    target = getattr(sink, "target", None)
    config = target.get("config") if isinstance(target, dict) else {}
    policy = config.get("sync_execution_policy") if isinstance(config.get("sync_execution_policy"), dict) else {}
    mode = str(policy.get("delete_mode") or "block").strip().lower()
    return mode if mode in {"soft_delete", "tombstone"} else "block"


def _canonical_plan_table(
    value: Any,
    table_aliases: dict[str, str],
) -> str:
    """Canonicalize a plan table name with the same aliases the executor uses."""
    table_name = str(value or "").strip()
    if not table_name:
        return ""
    return table_aliases.get(_canonical_source_token(table_name), table_name)


class PipelineScopeContractError(RuntimeError):
    """本次同步选中的对象/关系在发布计划里没有可读的来源扫描。

    这不是「源里没数据」，而是**执行层根本不会迭代到它**：`MappingIRExecutor` 按
    `primary_source_table` 把 class 分组挂到来源表上，来源表不在 `sources` 里就永远
    不会被遍历——过去的表现是「run completed、写入 0 行」，用户无从判断。
    同一个缺口在关系侧同样存在（驱动表没有扫描 → 关系行静默不物化）。
    所以这里必须失败关闭，把缺的扫描项直接摆出来（用户 2026-10-10：不留过渡方案、
    不允许「接受但静默 0 行」）。
    """


def _assert_scope_has_source_scans(
    *,
    sources: list[dict[str, Any]],
    primary_scans: dict[str, set[str]],
    primary_table_by_class: dict[str, str],
    class_table_raw: dict[str, str],
    class_datasource_raw: dict[str, Any],
    enabled_classes: set[str],
    enabled_relations: list[dict[str, Any]],
    relation_driver: Callable[[dict[str, Any]], tuple[str, set[str]]],
) -> None:
    """本次写入范围内的每个对象/关系都必须有定位到的来源扫描。"""

    physical_table_by_scan = {
        str(scan.get("scan_id") or ""): _canonical_source_token(scan.get("table_name"))
        for scan in sources
    }
    missing: list[str] = []
    for class_name, table_name in primary_table_by_class.items():
        if class_name not in enabled_classes or not table_name:
            continue
        if any(physical_table_by_scan.get(scan_id) == _canonical_source_token(table_name)
               for scan_id in primary_scans.get(class_name, set())):
            continue
        raw_table = str(class_table_raw.get(class_name) or table_name).strip()
        datasource_id = class_datasource_raw.get(class_name)
        target = f"{raw_table}（数据源 {datasource_id}）" if datasource_id else raw_table
        missing.append(f"对象 {class_name} → 主来源表 {target}")
    for relationship in enabled_relations:
        driver_table, scan_ids = relation_driver(relationship)
        if not driver_table or scan_ids:
            continue
        relationship_key = str(
            relationship.get("relationship_key")
            or relationship.get("edge_name")
            or ""
        ).strip()
        missing.append(
            f"关系 {relationship_key or '<未命名>'} → 驱动表 {str(driver_table).strip()}"
        )
    if not missing:
        return
    head = "；".join(missing[:10])
    tail = f"（另有 {len(missing) - 10} 项）" if len(missing) > 10 else ""
    raise PipelineScopeContractError(
        "本次同步范围内的对象/关系在发布计划里没有可读的来源扫描，"
        f"继续执行只会写出 0 行：{head}{tail}。"
        "请确认这些来源已接入并完成结构识别，然后重新生成发布候选与发布计划；"
        "确实不需要同步它们时，请在同步范围里取消勾选。"
    )


def _resolve_plan_class_tables(
    plan: dict[str, Any],
    ontology: dict[str, Any],
) -> dict[str, Any]:
    """解析发布计划里「对象 → 主来源表」与源表别名（执行器同款别名口径）。

    两条路径共用：① 选了对象的收窄同步；② 未选对象（全量）但设置了每类行数上限的
    采样同步（2026-10-21 现场：此前这条路径直接 return empty_scope，上限被忽略，
    用户设了"每类 10 行"却跑了全量 5 万行，看起来像卡死）。
    """

    sources = [
        dict(scan)
        for scan in (plan.get("sources") or [])
        if isinstance(scan, dict)
    ]
    table_aliases: dict[str, str] = {
        _canonical_source_token(scan.get("table_name")): str(scan.get("table_name") or "").strip()
        for scan in sources
        if str(scan.get("table_name") or "").strip()
    }
    classes = [
        dict(item)
        for item in (ontology.get("classes") or [])
        if isinstance(item, dict)
    ]
    class_names = {
        str(item.get("class_name") or item.get("entity_key") or "").strip()
        for item in classes
        if str(item.get("class_name") or item.get("entity_key") or "").strip()
    }
    # class_name -> 对象主表（执行器同款别名解析：对象名也可以作为表别名，
    # 且别名注册先于主表解析，与 MappingIRExecutor 的初始化顺序一致）
    class_table_raw: dict[str, str] = {}
    class_datasource_raw: dict[str, Any] = {}
    for item in classes:
        class_name = str(item.get("class_name") or item.get("entity_key") or "").strip()
        identity = _class_identity_rule(item)
        class_table_raw[class_name] = str(identity.get("primary_source_table") or "").strip()
        class_datasource_raw[class_name] = (
            identity.get("datasource_id") or identity.get("data_source_id")
        )
    for class_name, raw_table in class_table_raw.items():
        resolved = _canonical_plan_table(raw_table, table_aliases)
        if resolved:
            table_aliases.setdefault(_canonical_source_token(class_name), resolved)
    primary_table_by_class: dict[str, str] = {}
    for class_name, raw_table in class_table_raw.items():
        resolved = _canonical_plan_table(raw_table, table_aliases)
        if resolved:
            primary_table_by_class[class_name] = resolved
    return {
        "sources": sources,
        "table_aliases": table_aliases,
        "classes": classes,
        "class_names": class_names,
        "class_table_raw": class_table_raw,
        "class_datasource_raw": class_datasource_raw,
        "primary_table_by_class": primary_table_by_class,
    }


def class_source_scans(resolved, skipped_classes=(), *, require_unique=True):
    classes = resolved["classes"]
    class_table_raw = resolved["class_table_raw"]
    scans_by_id = {str(scan.get("scan_id") or ""): scan for scan in resolved["sources"]}
    scans_by_name: dict[str, set[str]] = {}
    for scan_id, scan in scans_by_id.items():
        names = {str(scan.get(key) or "") for key in ("table_name", "table_ref", "scan_alias", "source_alias", "alias")}
        if scan.get("schema_name"):
            names.add(f"{scan['schema_name']}.{scan.get('table_name')}")
        for name in names - {""}:
            scans_by_name.setdefault(_canonical_source_token(name), set()).add(scan_id)

    def matching_scans(table: str, reference: dict[str, Any]) -> set[str]:
        candidates = ({str(reference["scan_id"])} if reference.get("scan_id")
                      else set(scans_by_name.get(_canonical_source_token(table), set())))
        datasource = reference.get("datasource_id") or reference.get("primary_source_datasource_id") or reference.get("data_source_id")
        return {scan_id for scan_id in candidates if scan_id in scans_by_id
                and (not datasource or int(scans_by_id[scan_id].get("datasource_id") or 0) == int(datasource))
                and (not reference.get("schema_name") or scans_by_id[scan_id].get("schema_name") == reference["schema_name"])
                and (not reference.get("table_ref") or scans_by_id[scan_id].get("table_ref") == reference["table_ref"])}

    primary_scans: dict[str, set[str]] = {}
    for item in classes:
        name = str(item.get("class_name") or item.get("entity_key") or "")
        if name.casefold() in skipped_classes:
            continue
        identity = _class_identity_rule(item)
        candidates = matching_scans(class_table_raw.get(name, ""), identity)
        references = item.get("source_refs") or []
        if isinstance(references, dict):
            references = references.get("fields") or [references]
        if isinstance(references, list):
            table = class_table_raw.get(name, "")
            refs = [ref for ref in references if isinstance(ref, dict)]
            primary_refs = [ref for ref in refs if not (alias := ref.get("table_name") or ref.get("table"))
                            or _canonical_source_token(alias) == _canonical_source_token(table)
                            or candidates.intersection(matching_scans(alias, {}))]
            if primary_refs:
                candidates &= set().union(*(matching_scans(table, ref) for ref in primary_refs))
        if require_unique and len(candidates) > 1:
            raise ValueError(f"对象 {name} 的来源扫描不唯一，请补充 datasource_id/schema_name 或 scan_id")
        primary_scans[name] = candidates

    return primary_scans, matching_scans


def require_unique_class_sources(ambiguous, included):
    conflicts = sorted(set(ambiguous).intersection(included))
    if conflicts:
        raise ValueError("对象 " + "、".join(conflicts) + " 的来源扫描不唯一，请补充 datasource_id/schema_name 或 scan_id")


def _api_binding_scans(sources, binding_ids):
    bindings = {str(value) for value in binding_ids if value}
    return {str(scan["scan_id"]) for scan in sources if scan.get("scan_id") and
            str((scan.get("source_ref") or {}).get("resource_binding_id") or scan.get("resource_binding_id")
                or str(scan["scan_id"]).removeprefix("binding-")) in bindings}


def api_resource_classes(plan, resources, binding_ids=()):
    resolved = _resolve_plan_class_tables(plan, plan.get("ontology") or {})
    primary, _ = class_source_scans(resolved, require_unique=False)
    tables = {_canonical_source_token(value) for value in resources if value}
    bindings = {value for value in binding_ids if value}
    bound_scans = _api_binding_scans(resolved["sources"], bindings)
    allowed = {str(scan.get("scan_id") or "") for scan in resolved["sources"]
               if (_canonical_source_token(scan.get("table_name")) in tables or (not tables and bindings))
               and (not bindings or scan.get("scan_id") in bound_scans)}
    if not bindings:
        for table in tables:
            matching = {scan.get("scan_id") for scan in resolved["sources"]
                        if _canonical_source_token(scan.get("table_name")) == table}
            if len(matching) > 1:
                raise ValueError(f"多个来源包含 API 表 {table}，请按资源绑定选择来源。")
    require_unique_class_sources((name for name, scans in primary.items() if len(scans) > 1),
                                 (name for name, scans in primary.items() if scans & allowed))
    return [name for name, scans in primary.items() if scans & allowed or
            (not resolved["sources"] and not bindings and
             _canonical_source_token(resolved["primary_table_by_class"].get(name)) in tables)]


def resolve_pipeline_scope(
    plan: dict[str, Any],
    sync_scope: dict[str, Any] | None,
    issue_skip_scope: dict[str, Any] | None = None,
    *, validate_sources: bool = True,
) -> dict[str, Any]:
    """Resolve a partial-sync scope into executor and scan-level constraints.

    ``selected_classes`` 为空时返回全量执行。所选对象涉及的关系自动跟随；
    关系的另一端对象自动带入本次同步（只带入一层，不继续扩散），其行数
    上限跟随所选对象的上限。只服务于未选对象的来源表会被整体跳过。
    """
    raw_scope = {**(plan.get("release_scope") or {}), **(sync_scope or {})}
    if not raw_scope.get("selected_classes"):
        raw_scope["selected_classes"] = (plan.get("release_scope") or {}).get("selected_classes")
    skip_scope = issue_skip_scope or {}
    skipped_classes = {name.casefold() for name in skip_scope.get('classes') or []}
    skipped_relations = set(skip_scope.get('relationships') or [])
    selected = [
        str(item or "").strip()
        for item in (raw_scope.get("selected_classes") or [])
        if str(item or "").strip()
    ]
    limits = {
        str(name or "").strip(): int(value)
        for name, value in (raw_scope.get("class_row_limits") or {}).items()
        if str(name or "").strip() and int(value) > 0
    }
    empty_scope = {
        "enabled_classes": None,
        "relation_scope_classes": None,
        "auto_included_classes": [],
        "skipped_api_relations": [],
        "scan_row_limits": {},
        "skipped_scan_ids": {str(scan.get("scan_id") or "") for scan in plan.get("sources") or []
                             if isinstance(scan, dict) and scan.get("source_role") == "lookup"},
        "class_row_limits": limits,
    }
    if raw_scope.get("write_data") is False:
        # 结构收敛专用（数据库目标）：结构收敛发生在数据批次内部
        # （sink.open → _ensure_schema/_reconcile_schema），所以不能跳过数据步骤；
        # 但纯删除型结构变更没有要写的行。``enabled_classes`` 以 ``is not None`` 判定
        # （见 mapping_ir），空集合即"一个类都不写"——不要用 ``None``（那是全量）。
        return {**empty_scope, "enabled_classes": set(), "relation_scope_classes": set()}

    ontology = plan.get("ontology") if isinstance(plan.get("ontology"), dict) else {}
    resolved = _resolve_plan_class_tables(plan, ontology)
    sources = resolved["sources"]
    table_aliases = resolved["table_aliases"]
    classes = resolved["classes"]
    class_names = resolved["class_names"]
    class_table_raw = resolved["class_table_raw"]
    class_datasource_raw = resolved["class_datasource_raw"]
    primary_table_by_class = resolved["primary_table_by_class"]
    scans_by_id = {str(scan.get("scan_id") or ""): scan for scan in sources}
    quality_policy = plan.get("quality_policy") or {}
    unavailable_tables = {
        (str(item.get("datasource_id") or ""), str(item.get("table_name") or ""))
        for item in quality_policy.get("unavailable_source_tables") or [] if isinstance(item, dict)
    }
    unavailable_scans = {
        scan_id for scan_id, scan in scans_by_id.items()
        if (str(scan.get("datasource_id") or ""), str(scan.get("table_name") or "")) in unavailable_tables
    }
    primary_scans, source_matches = class_source_scans(resolved, skipped_classes, require_unique=False)
    ambiguous_classes = {name for name, ids in primary_scans.items() if len(ids) > 1}
    other_bindings: set[str] = set()

    def matching_scans(table, reference):
        return source_matches(table, reference) - other_bindings

    release_scope = plan.get("release_scope") if isinstance(plan.get("release_scope"), dict) else {}
    api_dispatch_scope = bool(
        str(release_scope.get("api_source_dispatch_key") or "").strip()
        and isinstance(release_scope.get("api_source_sync"), dict)
    )
    api_sync = release_scope.get("api_source_sync") if api_dispatch_scope else {}
    dispatch_binding_ids = {
        str(value) for value in (api_sync.get("resource_binding_ids") or [api_sync.get("resource_binding_id")])
        if value
    }
    dispatch_scans = _api_binding_scans(sources, dispatch_binding_ids)
    api_row_limit = api_sync.get('row_limit')
    if api_row_limit is not None and (
        type(api_row_limit) is not int or not 1 <= api_row_limit <= 10_000
        or len(dispatch_binding_ids) != 1 or len(dispatch_scans) != 1
        or api_sync.get('read_mode') != 'full'
    ):
        raise ValueError('限量试同步需要单张 API 表、全量读取模式及 1–10000 行上限')
    if api_row_limit is not None:
        unavailable_scans.update(set(scans_by_id) - dispatch_scans)
    if api_dispatch_scope and dispatch_binding_ids:
        resources = [*(api_sync.get("resource_ids") or []), api_sync.get("resource_id"),
                     *(item.get("resource_id") for item in api_sync.get("resources") or [])]
        names = {_canonical_source_token(name) for name in resources if name}
        names.update(_canonical_source_token(scans_by_id[key].get("table_name")) for key in dispatch_scans)
        other_bindings = {scan_id for scan_id, scan in scans_by_id.items()
                          if scan.get("storage") == "api_source" and scan_id not in dispatch_scans
                          and _canonical_source_token(scan.get("table_name")) in names}
        if other_bindings:
            for ids in primary_scans.values():
                ids.difference_update(other_bindings)
            unavailable_scans.update(other_bindings)
        if not selected:
            selected = api_resource_classes(plan, resources, dispatch_binding_ids)
        if not selected:
            return {**empty_scope, "enabled_classes": set(), "relation_scope_classes": set(),
                    "skipped_scan_ids": (set(scans_by_id) - dispatch_scans) | unavailable_scans,
                    "scan_row_limits": dict.fromkeys(dispatch_scans, api_row_limit) if api_row_limit is not None else {}}
    empty_scope["skipped_scan_ids"].difference_update(dispatch_scans)
    empty_scope["skipped_scan_ids"].update(unavailable_scans)
    if not selected and not api_dispatch_scope:
        require_unique_class_sources(ambiguous_classes, primary_scans)
        table_caps: dict[str, int] = {}
        for class_name, scan_ids in primary_scans.items():
            limit = limits.get(class_name, 0)
            for scan_id in scan_ids if limit > 0 else ():
                table_caps[scan_id] = min(table_caps.get(scan_id, limit), limit)
        return {**empty_scope, "scan_row_limits": table_caps,
                "source_backed_classes": {name for name, ids in primary_scans.items() if ids - unavailable_scans}}

    unknown = sorted(set(selected) - class_names)
    if unknown:
        raise ValueError("选择的本体对象不存在于发布计划：" + "、".join(unknown))
    selected_set = {name for name in selected if name.casefold() not in skipped_classes}
    if selected and not selected_set:
        return {**empty_scope, 'enabled_classes': set(), 'relation_scope_classes': set(),
                'skipped_scan_ids': set(scans_by_id)}

    # 用户在治理待办里忽略过的关系（`relationship:<key>`）不阻断、也不进入投影（2026-09-21 ③）
    waived_relationship_keys = _waived_relationship_keys_from_plan(plan)
    from app.publication.published_release import published_release_is_legacy
    legacy_published = published_release_is_legacy(ontology, plan.get("project_id"))
    relationships = [
        dict(item)
        for item in (ontology.get("relationships") or ontology.get("relations") or [])
        if isinstance(item, dict)
        and not any(str(item.get(side) or '').strip().casefold() in skipped_classes for side in ('from_class', 'to_class'))
        and str(item.get('relationship_key') or item.get('edge_name') or '') not in skipped_relations
        and is_materializable_relationship(
            item, waived_relationship_keys=waived_relationship_keys,
            allow_legacy_published=legacy_published and not item.get("relationship_definition"),
        )
    ]

    def relation_driver_role(rule: dict[str, Any], spec: dict[str, Any]) -> str:
        return _canonical_plan_table(
            (spec.get("driver") or {}).get("table") or (rule.get("materialization_driver") or {}).get("table"),
            table_aliases,
        )

    def relation_driver(relationship: dict[str, Any]) -> tuple[str, set[str]]:
        rule = relationship.get("relationship_rule") or {}
        spec = relationship.get("relation_fetch_spec") or {}
        active_spec = spec if spec.get("contract") == "relation_fetch_spec/v1" else {}
        legacy_driver = rule.get("materialization_driver") or {}
        role = relation_driver_role(rule, active_spec)
        role_sources = spec.get("table_sources") or rule.get("table_sources") or {}
        reference = {**(role_sources.get(role) or {}), **legacy_driver, **(active_spec.get("driver") or {})}
        table = str(reference.get("table_name") or role)
        candidates = matching_scans(table, reference)
        if len(candidates) > 1 and not any(reference.get(key) for key in (
            "datasource_id", "scan_id", "schema_name", "table_ref",
        )):
            side = str(legacy_driver.get("side") or "").lower()
            sides = (side,) if side in {"from", "to"} else ("from", "to")
            endpoint_scans: set[str] = set()
            for endpoint_side in sides:
                name = str(relationship.get(f"{endpoint_side}_class") or "")
                if primary_table_by_class.get(name) == role:
                    endpoint_scans.update(primary_scans.get(name, set()))
            if len(endpoint_scans) == 1:
                candidates &= endpoint_scans
        if len(candidates) > 1:
            raise ValueError(f"关系 {relationship.get('relationship_key')} 的驱动来源不唯一")
        return table, candidates

    def api_relation_sources_available(relationship: dict[str, Any]) -> bool:
        rule = relationship.get("relationship_rule") or {}
        spec = relationship.get("relation_fetch_spec") or {}
        spec_active = spec.get("contract") == "relation_fetch_spec/v1"
        if not relation_driver(relationship)[1]:
            return False
        for class_name in (relationship.get("from_class"), relationship.get("to_class")):
            if not primary_scans.get(str(class_name or "")):
                return False
        # 与执行器使用相同的 join 语义；same_table_split 没有辅助来源，不能误跳过。
        joins = _joins_for_relationship(
            fetch_spec=spec if spec_active else None,
            join_condition=rule.get("join_condition"),
            edge_strategy=str(rule.get("edge_generation_strategy") or "direct_fk").lower(),
        )
        table_sources = spec.get("table_sources") or rule.get("table_sources") or {}
        table_datasources = spec.get("table_datasources") or rule.get("table_datasources") or {}
        driver_role = relation_driver_role(rule, spec if spec_active else {})
        join_roles = {_canonical_plan_table(table, table_aliases) for join in joins
                      for table in (join.left_table, join.right_table) if table}
        for table in join_roles - {driver_role}:
            reference = dict(table_sources.get(table) or {})
            if table_datasources.get(table):
                reference.setdefault("datasource_id", table_datasources[table])
            physical_table = str(reference.get("table_name") or reference.get("table") or table)
            if not matching_scans(physical_table, reference):
                return False
        return True

    enabled_relations = []
    skipped_api_relations: list[str] = []
    skipped_unavailable_relations: set[str] = set()
    for relationship in relationships:
        from_class = str(relationship.get("from_class") or "").strip()
        to_class = str(relationship.get("to_class") or "").strip()
        if selected_set and from_class not in selected_set and to_class not in selected_set:
            continue
        # 已选范围不能通过关系重新带入没有来源扫描的端点。
        if selected_set and not api_dispatch_scope and any(primary_table_by_class.get(name) and not primary_scans.get(name)
                                for name in (from_class, to_class)):
            skipped_unavailable_relations.add(str(relationship.get('relationship_key') or relationship.get('edge_name') or ''))
            continue
        if api_dispatch_scope:
            if not api_relation_sources_available(relationship):
                # 单张 API 表同步不能把另一张未读取的 API 表自动纳入；否则会把
                # “只同步岗位列表”扩成员工、部门和关系三套数据并直接失败。
                skipped_api_relations.append(
                    str(relationship.get("relationship_key") or relationship.get("edge_name") or "")
                )
                continue
        if raw_scope.get("include_related_classes") is False and selected_set and not {
            str(relationship.get("from_class") or ""), str(relationship.get("to_class") or "")
        }.issubset(selected_set):
            continue
        enabled_relations.append(relationship)

    if not selected:
        # 全量仍按对象主扫描下发行数上限；API 收窄计划也必须把跳过关系传到执行器。
        table_caps: dict[str, int] = {}
        for class_name, scan_ids in primary_scans.items():
            limit = limits.get(class_name, 0)
            for scan_id in scan_ids if limit > 0 else ():
                table_caps[scan_id] = min(table_caps.get(scan_id, limit), limit)
        return {
            **empty_scope,
            "scan_row_limits": table_caps,
            "skipped_api_relations": sorted(item for item in skipped_api_relations if item),
        }

    # 关系端点自动带入：carried_class -> 携带它的已选对象集合。
    auto_carried: dict[str, set[str]] = {}
    for relationship in enabled_relations:
        from_class = str(relationship.get("from_class") or "").strip()
        to_class = str(relationship.get("to_class") or "").strip()
        if raw_scope.get("include_related_classes") is False:
            continue
        if from_class in selected_set and to_class not in selected_set:
            auto_carried.setdefault(to_class, set()).add(from_class)
        if to_class in selected_set and from_class not in selected_set:
            auto_carried.setdefault(from_class, set()).add(to_class)

    effective_limits: dict[str, int] = dict(limits)
    for carried_class, carriers in auto_carried.items():
        carrier_caps = [
            limits[carrier]
            for carrier in carriers
            if limits.get(carrier, 0) > 0
        ]
        # 携带对象全部设置了上限时，端点对象跟随最大的上限（覆盖所有关系端点）。
        if carrier_caps and len(carrier_caps) == len(carriers):
            effective_limits[carried_class] = max(carrier_caps)

    enabled_classes = selected_set | set(auto_carried)
    require_unique_class_sources(ambiguous_classes, enabled_classes)

    # 每张来源表的行数上限：取作用于该表的所有有限上限的最小值。
    table_caps: dict[str, int] = {}
    for class_name, scan_ids in primary_scans.items():
        if class_name not in enabled_classes:
            continue
        limit = effective_limits.get(class_name, 0)
        if limit > 0:
            for scan_id in scan_ids:
                table_caps[scan_id] = min(table_caps.get(scan_id, limit), limit)
    for relationship in enabled_relations:
        _, driver_scan_ids = relation_driver(relationship)
        if not driver_scan_ids:
            continue
        # 关系跟随：驱动表行数上限取“本次物化端点”的有限上限
        # （自动带入的端点使用由携带对象推导的上限）。
        for class_name in (
            str(relationship.get("from_class") or "").strip(),
            str(relationship.get("to_class") or "").strip(),
        ):
            if class_name not in enabled_classes:
                continue
            limit = effective_limits.get(class_name, 0)
            if limit > 0:
                for scan_id in driver_scan_ids:
                    table_caps[scan_id] = min(table_caps.get(scan_id, limit), limit)

    needed_scans = set().union(*(primary_scans.get(name, set()) for name in enabled_classes),
                               *(relation_driver(relationship)[1] for relationship in enabled_relations))
    scan_row_limits: dict[str, int] = {}
    skipped_scan_ids: set[str] = set(empty_scope["skipped_scan_ids"])
    for scan in sources:
        scan_id = str(scan.get("scan_id") or "").strip()
        table_name = str(scan.get("table_name") or "").strip()
        if not scan_id:
            continue
        # Every API binding selected by the dispatch must return its own scan
        # receipt, even when it has no object or relation writer in this scope.
        if scan_id not in unavailable_scans and (
            scan_id in needed_scans or (scan_id in dispatch_scans and scan.get("storage") == "api_source")
        ):
            skipped_scan_ids.discard(scan_id)
            scan_row_limits[scan_id] = api_row_limit if api_row_limit is not None else table_caps.get(scan_id, 0)
        else:
            skipped_scan_ids.add(scan_id)
    if validate_sources:
        _assert_scope_has_source_scans(
            sources=sources,
            primary_scans=primary_scans,
            primary_table_by_class=primary_table_by_class,
            class_table_raw=class_table_raw,
            class_datasource_raw=class_datasource_raw,
            enabled_classes=enabled_classes,
            enabled_relations=enabled_relations,
            relation_driver=relation_driver,
        )
    return {
        "enabled_classes": enabled_classes,
        "enabled_relationship_keys": {edge.get("relationship_key") or edge.get("edge_name") for edge in enabled_relations},
        "relation_scope_classes": selected_set,
        "auto_included_classes": sorted(auto_carried),
        "skipped_relationship_keys": sorted(
            skipped_unavailable_relations | {
                str(edge.get("relationship_key") or edge.get("edge_name") or "")
                for edge in relationships
                if raw_scope.get("include_related_classes") is False
                and not {str(edge.get("from_class") or ""), str(edge.get("to_class") or "")}.issubset(selected_set)
            }
        ),
        "scan_row_limits": scan_row_limits,
        "skipped_scan_ids": skipped_scan_ids,
        "skipped_api_relations": sorted(item for item in skipped_api_relations if item),
        "class_row_limits": effective_limits,
    }


class PipelineQualityBlocked(RuntimeError):
    """The source phase completed but quality facts block this publication attempt."""

    def __init__(self, *, failure_count: int, samples: list[dict[str, Any]]) -> None:
        self.failure_count = int(failure_count)
        self.samples = list(samples)
        first_message = next(
            (
                str(item.get("message") or "").strip()
                for item in self.samples
                if isinstance(item, dict) and str(item.get("message") or "").strip()
            ),
            "",
        )
        message = first_message or "同步未完成：本次数据没有通过发布前检查。"
        if self.failure_count > 1:
            message += f"（共有 {self.failure_count} 项问题）"
        super().__init__(message)


class PipelineOrchestrator:
    def __init__(
        self,
        *,
        repository: PipelineStageRepository,
        source_reader_factory: Callable[[dict[str, Any]], Any],
        # Source rows, relation contexts, transformed outputs and staging rows
        # coexist for one source batch. Keep the internal default bounded for
        # slower offline hosts; callers can still use a smaller test batch.
        source_batch_size: int = _DEFAULT_SOURCE_BATCH_SIZE,
        source_batch_max_bytes: int = _DEFAULT_SOURCE_BATCH_MAX_BYTES,
        llm_transform_batch_size: int = 32,
        sink_batch_size: int = 500,
        llm_runner: Any | None = None,
        # 直通流式（跳过 PostgreSQL staging 往返）：仅 MQL 文件导出这类无需
        # 断点续导、目标写入本地对象存储的路径启用。超限/有身份冲突时回退 staging。
        stream_direct: bool = False,
        stream_max_source_rows: int = 2_000_000,
        stream_max_objects: int = 1_200_000,
        stream_max_relations: int = 8_000_000,
        # 字段级「查表映射」（lookup_map 表级查找）的批量解析器：由调用方注入，
        # 传入执行器在编译期把表级查表解析成内联字典。缺省 None 时表级查表会在
        # 执行器编译阶段报错（见 MappingIRExecutor._resolve_table_lookup_steps）。
        lookup_resolver: Callable[[int, str, str, str], dict[str, Any]] | None = None,
        # 微批流式直写（2026-10-21）：源批次 staging 完成后立即把新增/变更对象写目标，
        # 关系仍在全部对象就绪后写。默认关闭，由 release_pipeline 按配置显式开启，
        # 避免影响 MQL 导出与测试路径的两阶段语义。
        stream_objects: bool = False,
        reconcile_target_relations: bool = False,
        stream_sealed_scopes: bool = False,
        verify_source_window=None,
    ) -> None:
        self.repository = repository
        self.source_reader_factory = source_reader_factory
        self.lookup_resolver = lookup_resolver
        self.source_batch_size = max(1, int(source_batch_size))
        self.source_batch_max_bytes = max(1, int(source_batch_max_bytes))
        self.llm_transform_batch_size = max(1, int(llm_transform_batch_size))
        self.sink_batch_size = max(1, int(sink_batch_size))
        self.llm_runner = llm_runner
        self.stream_direct = bool(stream_direct)
        self.stream_max_source_rows = max(0, int(stream_max_source_rows))
        self.stream_max_objects = max(1, int(stream_max_objects))
        self.stream_max_relations = max(1, int(stream_max_relations))
        self.stream_objects = bool(stream_objects)
        self.reconcile_target_relations = reconcile_target_relations
        self.stream_sealed_scopes = stream_sealed_scopes
        self.verify_source_window = verify_source_window

    def _source_row_estimates(
        self, *, project_id: int, scans: list[dict[str, Any]],
    ) -> dict[str, int]:
        """给没有行数估计的来源补一个分母。

        优先用同项目历史运行里这张来源实际读过的行数（真实数据），其次用本次
        已知表的行数中位数。两者都没有时返回空——宁可只按「表完成」推进，
        也不拿速率编一个看着在动、其实没有依据的百分比。
        """
        missing = [
            str(scan.get("scan_id") or "")
            for scan in scans
            if int(scan.get("row_count") or 0) <= 0
        ]
        missing = [scan_id for scan_id in missing if scan_id]
        if not missing:
            return {}
        lookup = getattr(self.repository, "previous_scan_row_counts", None)
        previous = (
            lookup(project_id=project_id, scan_ids=missing)
            if callable(lookup)
            else {}
        )
        known = sorted(
            int(scan.get("row_count") or 0)
            for scan in scans
            if int(scan.get("row_count") or 0) > 0
        )
        median = known[len(known) // 2] if known else 0
        return {
            scan_id: int(previous.get(scan_id) or median)
            for scan_id in missing
            if int(previous.get(scan_id) or median) > 0
        }

    async def execute(
        self,
        *,
        plan: dict[str, Any],
        run_id: str,
        release_batch_id: int | None,
        sink: TargetSink,
        progress_callback: Callable[[int], None] | None = None,
        class_progress_callback: Callable[[list[dict[str, Any]]], Any] | None = None,
        llm_progress_callback: Callable[[dict[str, Any]], Any] | None = None,
        stage_callback: Callable[[dict[str, Any]], Any] | None = None,
        force_llm_structuring_refresh: bool = False,
        identity_conflict_policy: str = "block",
        sync_scope: dict[str, Any] | None = None,
        plan_prevalidated: bool = False,
        issue_skip_scope: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        async with _pipeline_resource_gate(
            settings.DATA_SYNC_PIPELINE_MAX_CONCURRENT_RUNS
        ), AsyncExitStack() as resources:
            resources.enter_context(collect_sync_io())
            close_lookup = getattr(self.lookup_resolver, "close", None)
            if callable(close_lookup):
                resources.callback(close_lookup)
            if self.stream_direct and self._streaming_eligible(plan):
                store = StreamingStage(
                    max_objects=self.stream_max_objects,
                    max_relations=self.stream_max_relations,
                )
                original_repository = self.repository
                self.repository = StreamingStageRepository(original_repository, store)
                try:
                    return await self._execute_guarded(
                        plan=plan,
                        run_id=run_id,
                        release_batch_id=release_batch_id,
                        sink=sink,
                        progress_callback=progress_callback,
                        class_progress_callback=class_progress_callback,
                        llm_progress_callback=llm_progress_callback,
                        stage_callback=stage_callback,
                        force_llm_structuring_refresh=force_llm_structuring_refresh,
                        identity_conflict_policy=identity_conflict_policy,
                        sync_scope=sync_scope,
                        plan_prevalidated=plan_prevalidated,
                        issue_skip_scope=issue_skip_scope,
                    )
                except StreamingStageOverflow:
                    # 直通流式暂存超限：清理本次 run 后回退 PostgreSQL staging 路径重跑。
                    original_repository.delete_run(run_id=run_id)
                    self.repository = original_repository
            return await self._execute_guarded(
                plan=plan,
                run_id=run_id,
                release_batch_id=release_batch_id,
                sink=sink,
                progress_callback=progress_callback,
                class_progress_callback=class_progress_callback,
                llm_progress_callback=llm_progress_callback,
                stage_callback=stage_callback,
                force_llm_structuring_refresh=force_llm_structuring_refresh,
                identity_conflict_policy=identity_conflict_policy,
                sync_scope=sync_scope,
                plan_prevalidated=plan_prevalidated,
                issue_skip_scope=issue_skip_scope,
            )

    def _streaming_eligible(self, plan: dict[str, Any]) -> bool:
        if not self.stream_direct or self.reconcile_target_relations:
            return False
        if self.stream_max_source_rows <= 0:
            return True
        planned_rows = 0
        for scan in plan.get("sources") or []:
            if isinstance(scan, dict):
                planned_rows += max(0, int(scan.get("row_count") or 0))
        return planned_rows <= self.stream_max_source_rows

    async def _execute_guarded(
        self,
        *,
        plan: dict[str, Any],
        run_id: str,
        release_batch_id: int | None,
        sink: TargetSink,
        progress_callback: Callable[[int], None] | None = None,
        class_progress_callback: Callable[[list[dict[str, Any]]], Any] | None = None,
        llm_progress_callback: Callable[[dict[str, Any]], Any] | None = None,
        stage_callback: Callable[[dict[str, Any]], Any] | None = None,
        force_llm_structuring_refresh: bool = False,
        identity_conflict_policy: str = "block",
        sync_scope: dict[str, Any] | None = None,
        plan_prevalidated: bool = False,
        issue_skip_scope: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        # 批次执行入口已做过 require_published_candidate 全量校验时，
        # 跳过每个目标重复的 deepcopy + 全文档 checksum 校验。
        if not plan_prevalidated:
            plan = validate_publication_plan(plan, require_published_candidate=True)
        conflict_policy = normalize_identity_conflict_policy(identity_conflict_policy)
        delete_mode = _sink_delete_mode(sink)
        include_deleted = delete_mode in {"soft_delete", "tombstone"}
        release = plan.get('release_scope') or {}
        limited_api = (release.get('api_source_sync') or {}).get('row_limit') is not None
        if limited_api:
            delete_mode, include_deleted = 'block', False
        raw_window = release.get('target_source_window') or {}
        target_id = (getattr(sink, 'target', {}) or {}).get('id')
        from ..target_scope_baselines import can_certify_source_absence, window_for_target
        target_window = window_for_target(release, target_id)
        if raw_window and (not target_window or str(target_window.get('target_id')) != str(target_id)):
            # Collection/preview sinks do not own the target's deletion evidence.
            include_deleted = False
        execution_skips = data_sync_skip_receipts(plan, sync_scope=sync_scope) if (sync_scope or {}).get('write_data') is not False else []
        automatic_scope = build_execution_skip_scope(execution_skips)
        skip_scope = {key: value for key, value in automatic_scope.items() if value}
        requested_skip_scope = issue_skip_scope or {}
        for key in ('classes', 'relationships'):
            if requested_skip_scope.get(key):
                skip_scope[key] = sorted(set(skip_scope.get(key, [])) | set(requested_skip_scope[key]))
        for name, fields in (requested_skip_scope.get('class_attributes') or {}).items():
            attributes = skip_scope.setdefault('class_attributes', {})
            attributes[name] = sorted(set(attributes.get(name, [])) | set(fields))
        scope = resolve_pipeline_scope(plan, sync_scope, skip_scope)
        scope_type = str(
            (plan.get("release_scope") or {}).get("scope_type") or "full"
        ).strip().lower()
        if scope_type not in {"", "full", "incremental", "full_incremental"}:
            raise ValueError(
                "当前 publication pipeline 不支持该 scope_type；"
                f"scope_type={scope_type}"
            )
        if scope_type == "incremental":
            scope_config = plan.get("release_scope") if isinstance(plan.get("release_scope"), dict) else {}
            if not str(scope_config.get("change_set_id") or "").strip():
                raise ValueError("增量 publication plan 缺少 change_set_id")
            if not scope_config.get('full_refresh_datasource_ids') and not any(
                scan.get("incremental_data_revision_id") is not None
                for scan in (plan.get("sources") or [])
                if isinstance(scan, dict)
            ):
                raise ValueError("增量 publication plan 缺少可执行的 data_revision_id 来源范围")
        executor = MappingIRExecutor(
            plan,
            llm_runner=self.llm_runner,
            force_llm_structuring_refresh=force_llm_structuring_refresh,
            enabled_classes=scope["enabled_classes"],
            relation_scope_classes=scope["relation_scope_classes"],
            skipped_class_names=set(skip_scope.get("classes") or []),
            skipped_relationship_keys=(
                set(skip_scope.get("relationships") or [])
                | set(scope["skipped_api_relations"])
                | set(scope.get("skipped_relationship_keys") or [])
            ),
            skipped_rule_targets={
                (str(class_name).strip(), str(field_name).strip())
                for class_name, fields in (
                    skip_scope.get("class_attributes") or {}
                ).items()
                for field_name in fields
            },
            lookup_resolver=self.lookup_resolver,
        )
        if ((execution_skips or skip_scope.get('classes')) and (sync_scope or {}).get('write_data') is not False
                and not executor.materializing_class_names()):
            # 空数据范围禁止打开目标。SQL sink.open 会修改目标结构。
            self._emit_progress(progress_callback, 100)
            return {
                'run_id': str(run_id), 'objects_written': 0, 'relations_written': 0,
                'failure_count': 0, 'partial_commit': False, 'write_outcome': 'completed_with_skips',
                'code': 'no_executable_data_scope', 'execution_skips': execution_skips,
                'sink': {}, 'source_checkpoints': [],
            }
        execution_scans = [
            scan for scan in plan["sources"]
            if str(scan.get("scan_id") or "") not in scope["skipped_scan_ids"]
        ]
        if 'targets' in raw_window:
            execution_scans = [{**scan, 'target_delete_evidence': (scan.get('target_delete_evidence_by_target') or {}).get(
                str(target_id), {'state': 'no_baseline'})} if scan.get('storage') == 'postgresql_view_v2' else scan
                for scan in execution_scans]
        if not target_window or not self.verify_source_window:
            execution_scans = [{**scan, 'target_delete_evidence': {'state': 'no_baseline'}}
                               if scan.get('scope_coverage') and scan.get('storage') == 'postgresql_view_v2' else scan
                               for scan in execution_scans]
        if skip_scope.get('classes') and not (plan.get('release_scope') or {}).get('api_source_sync'):
            execution_scans = [scan for scan in execution_scans
                               if executor.object_names_for_scan(scan['scan_id'])
                               or executor.materializing_relationship_keys({scan['scan_id']})]
        # 行数缺失的来源：先找同项目历史运行的实测行数，其次用本次已知表的中位数。
        # 没有分母时不能按「读完几张表」硬撑——那一张大表就会把整段进度钉死。
        scan_row_estimates = self._source_row_estimates(
            project_id=int(plan["project_id"]),
            scans=execution_scans,
        )
        planned_rows = 0
        for scan in execution_scans:
            scan_id = str(scan.get("scan_id") or "")
            row_count = max(0, int(scan.get("row_count") or 0)) or int(
                scan_row_estimates.get(scan_id, 0)
            )
            row_limit = scope["scan_row_limits"].get(scan_id, 0)
            planned_rows += (min(row_count, row_limit) if row_count else row_limit) if row_limit else row_count
        executor.configure_llm_execution(
            total_rows=executor.planned_llm_rows(
                execution_scans,
                scan_row_limits=scope["scan_row_limits"],
                skipped_scan_ids=scope["skipped_scan_ids"],
            ),
            chunk_size=self.llm_transform_batch_size,
            scan_ids={str(scan["scan_id"]) for scan in execution_scans},
        )
        persist_receipt = (release_batch_id is not None and isinstance(self.repository, PipelineStageRepository)
                           and getattr(sink, "durable_across_process_restarts", False))
        if persist_receipt:
            receipt = self.repository.completed_target_receipt(run_id=run_id, project_id=int(plan["project_id"]),
                batch_id=release_batch_id, plan_checksum=str(plan["plan_checksum"]))
            if receipt is not None:
                return receipt
        self.repository.create_run(
            run_id=run_id,
            project_id=int(plan["project_id"]),
            release_batch_id=release_batch_id,
            plan_id=str(plan["plan_id"]),
            plan_checksum=str(plan["plan_checksum"]),
        )
        resource_budget = _RunResourceBudget(
            initial_source_rows=self.repository.processed_source_row_count(run_id=run_id),
        )
        active_relationship_keys = set(executor.materializing_relationship_keys({
            str(scan.get("scan_id") or "") for scan in execution_scans
        }))
        active_outputs = ({'object:' + key for key in executor.materializing_class_names()} |
                          {'relation:' + key for key in active_relationship_keys})
        for scan in execution_scans:
            evidence = scan.get('target_delete_evidence') or {}
            if 'selected_outputs' in evidence:
                actual = active_outputs.intersection((scan.get('scope_coverage') or {}).get('outputs') or [])
                if not actual <= set(evidence['selected_outputs']):
                    raise ValueError('对象或关系超出目标已核验的读取范围，请重新预检')
        declared_cardinalities = {
            key: relation_cardinality(item)
            for item in (plan.get("ontology") or {}).get("relationships") or []
            if isinstance(item, dict)
            and (key := str(item.get("relationship_key") or item.get("relation_key") or "").strip()) in active_relationship_keys
        }
        cardinality_constraints = {
            key: sides for key, declared in declared_cardinalities.items()
            if (sides := constrained_sides(declared))
        }
        ontology = plan.get("ontology") or {}
        durable_repository = isinstance(self.repository, PipelineStageRepository) and getattr(sink, "durable_across_process_restarts", False)
        saved_scopes = (self.repository.scoped_sink_receipts(run_id=run_id, target_key=str(sink.target_key))
                        if durable_repository else [])
        frozen_dependencies = {output: set(dependencies) for scan in execution_scans
                               for output, dependencies in (scan.get('scope_coverage') or {}).get('output_dependencies', {}).items()}
        # Keep the microbatch writer for a single unconstrained scan. With several
        # scans, close each dependency group and overlap it with the next reader.
        microbatch = (self.stream_objects and not self.reconcile_target_relations and not cardinality_constraints
                      and not any(len(deps) > 1 for output, deps in frozen_dependencies.items() if output.startswith('object:'))
                      and getattr(sink, "supports_incremental_objects", True))
        typed_identities = any(executor.local_identity_projection(scan['scan_id'], executor.object_names_for_scan(scan['scan_id']))
                               for scan in execution_scans) if durable_repository and self.stream_sealed_scopes else False
        use_scopes = self.stream_sealed_scopes and (typed_identities or not (len(execution_scans) == 1 and microbatch))
        sealed_mode = durable_repository and (any(row["record_kind"] == "scopes/v1" for row in saved_scopes)
                                               if saved_scopes else use_scopes)
        if sealed_mode and not saved_scopes:
            self.repository.advance_sink_checkpoint(run_id=run_id, target_key=str(sink.target_key),
                record_kind="scopes/v1", last_key=None, processed_rows=0)
        stream_objects = microbatch and not sealed_mode
        if saved_scopes and self.stream_sealed_scopes and not sealed_mode:
            stream_objects = any(row["record_kind"] == "objects_delta" for row in saved_scopes)
        pending_deletes = {scan['scan_id'] for scan in execution_scans if include_deleted and
                          (scan.get('target_delete_evidence') or {}).get('deleted_row_count')}
        if pending_deletes:
            stream_objects = False
        run_started = time.perf_counter()
        performance_metrics: dict[str, Any] = {
            "run_id": str(run_id),
            "source_seconds": 0.0,
            "target_open_seconds": 0.0,
            "target_object_seconds": 0.0,
            "target_relation_seconds": 0.0,
            "target_finish_seconds": 0.0,
            "total_seconds": 0.0,
            "source_rows": 0,
            "objects": 0,
            "relations": 0,
        }
        sink_opened = False
        stream_flushed_objects = 0
        # 读阶段百分比的单调下限：读进度、边读边写进度、关系上下文进度是三套估算，
        # 共用这一个水位（用列表是为了能传进 _stage_source 的批次回调）。
        source_percent_floor = [10]
        # 当前正在读的来源在整批里的序号/总数：边读边写的刷出要用同一套行数估算，
        # 否则它会用「已读/计划」直接顶到 70，把水位抬死后整段读都停在 69。
        active_scan_position = [0, 1]
        record_progress = RecordProgress(
            enrich_class_progress([
                *({"class_type": "object", "class_name": name}
                  for name in executor.materializing_class_names()),
                *({"class_type": "relation", "class_name": key}
                  for key in sorted(active_relationship_keys)),
            ], plan),
            resumed=resource_budget.source_rows > 0,
            streaming_objects=stream_objects,
            durable=bool(getattr(sink, "durable_across_process_restarts", False)),
            tracks_source=type(self.repository) is PipelineStageRepository,
        )
        written_scopes = {"object": set(), "relation": set()}
        completed_scans = set()
        validated_constraints = set()
        conflicted_constraints = set()
        drained_after_conflict = set()
        source_dependencies = executor.object_scan_dependencies() if sealed_mode else {}
        for name, dependencies in source_dependencies.items():
            dependencies.update(frozen_dependencies.get('object:' + name, ()))
        relation_ends = {str(rel.get("relationship_key") or rel.get("relation_key")):
                         {str(rel.get("from_class")), str(rel.get("to_class"))}
                         for rel in ontology.get("relationships") or [] if isinstance(rel, dict)}
        target_config = (getattr(sink, "target", {}) or {}).get("config") or {}
        ddl_policy = (target_config.get("sync_execution_policy") or {}).get("ddl_mode", "review")
        early_writes = sealed_mode and ddl_policy != "auto" and not any(
            ontology.get(key) for key in ("identity_alias_jobs", "identity_rebuild_namespace",
                                          "object_renames", "attribute_renames"))
        if early_writes and executor.has_llm_structuring:
            execution_scans = executor.independent_scans_first(execution_scans, source_dependencies, frozen_dependencies)
        last_object_scan = {
            name: scan["scan_id"] for scan in execution_scans
            for name in executor.object_names_for_scan(scan["scan_id"])
        }
        if saved_scopes and sealed_mode:
            for row in saved_scopes:
                kind, sep, name = row["record_kind"].partition(":")
                if sep and kind in written_scopes:
                    record_progress.attempts[kind][name] = int(row["processed_rows"])
                    record_progress.failures[kind][name] = int(row["failed_rows"])
            for kind in written_scopes:
                overall = next((r for r in saved_scopes if r["record_kind"] == kind), {})
                record_progress.unknown_writer[kind] = int(overall.get("processed_rows") or 0) != sum(record_progress.attempts[kind].values())
        if saved_scopes and sealed_mode:
            for r in self.repository.closed_receipt_counts(run_id, str(sink.target_key)):
                record_progress.attempts[r["kind"]][r["name"]] += r["attempted"]
                record_progress.failures[r["kind"]][r["name"]] += r["failed"]
        writer_task = None
        writer_stopping = False
        original_stage_callback = stage_callback
        last_stage = {}

        def stage_snapshot(snapshot):
            nonlocal last_stage
            last_stage = snapshot
            records = record_progress.snapshot()
            write_percent = write_progress_from_records(snapshot.get("key"), records)
            return {
                **snapshot,
                **({"detail": f"{snapshot.get('detail') or '正在转换并暂存'} · 目标正在写入 {record_progress.active[1]}"}
                   if sealed_mode and record_progress.active and snapshot.get("key") == "source_prepare" else {}),
                **({"progress_percent": write_percent} if write_percent is not None else {}),
                "source_rows_read": resource_budget.source_rows,
                "activity_at": datetime.now(timezone.utc).isoformat(),
                "record_progress": records,
            }

        async def publish_stage(snapshot):
            await self._emit_stage(original_stage_callback, stage_snapshot(snapshot))

        def publish_relation_activity(snapshot):
            # 同步关系页消费与生产进度落库回调在同一线程执行。
            if original_stage_callback is not None:
                original_stage_callback(stage_snapshot(snapshot))

        stage_callback = publish_stage if original_stage_callback is not None else None
        # 自定义异步消费者仍接收批次边界，页回调内不能 await。
        relation_activity_callback = (
            publish_relation_activity if original_stage_callback is not None
            and not asyncio.iscoroutinefunction(original_stage_callback)
            and not asyncio.iscoroutinefunction(getattr(original_stage_callback, "__call__", None))
            else None
        )

        async def publish_current_write():
            try:
                await publish_stage(last_stage)
            except ReleaseJobLeaseLost:
                raise
            except Exception:
                observability_logger.warning("record progress could not be published", exc_info=True)

        last_receipt_publish = 0.0

        async def publish_write(kind, name, released=0):
            record_progress.released_batch = released
            if writer_stopping:
                raise RuntimeError("来源处理已停止，停止调度目标批次")
            if record_progress.active != (kind, name):
                record_progress.active = (kind, name)
                if stage_callback and last_stage:
                    await publish_current_write()

        async def publish_receipt(kind, batch, failures, *, streaming=False):
            nonlocal last_receipt_publish
            record_progress.released_batch = 0
            failed_rows = len(failures) if streaming else sum(failures.values())
            if len(batch) > failed_rows and "first_target_confirmation_seconds" not in performance_metrics:
                performance_metrics["first_target_confirmation_seconds"] = time.perf_counter() - run_started
            if streaming:
                record_progress.add_stream_receipt(batch, failures)
            else:
                record_progress.add_receipt(kind, batch, failures)
            now = time.monotonic()
            if stage_callback and last_stage and now - last_receipt_publish >= 1.0:
                last_receipt_publish = now
                await publish_current_write()

        async def report_target_preparation(detail: str) -> None:
            await publish_stage({**last_stage, "detail": detail})

        context = PipelineRunContext(
            run_id=str(run_id),
            project_id=int(plan["project_id"]),
            release_batch_id=release_batch_id,
            plan_id=str(plan["plan_id"]),
            plan_checksum=str(plan["plan_checksum"]),
            plan=plan,
            suppress_destructive_ddl=bool(execution_skips or release.get('api_source_dispatch_key')),
            report_target_preparation=report_target_preparation if stage_callback else None,
        )

        async def open_target():
            nonlocal sink_opened
            started = time.perf_counter()
            sink_opened = True
            await sink.open(context)
            performance_metrics["target_open_seconds"] += time.perf_counter() - started
            await self._record_target_schema_failures(run_id=run_id, sink=sink)
            self.repository.set_run_status(run_id=run_id, status="sinking")

        def acknowledge(kind, name, identities, failures):
            try:
                self.repository.acknowledge_closed_batch(run_id, str(sink.target_key), kind, name, identities, failures)
            except Exception as exc:
                exc.target_write_progress = {"partial_commit": True, "commit_unknown": True}
                raise

        async def write_closed(keys):
            if writer_stopping:
                return
            target_key = str(sink.target_key)
            rows = self.repository.closed_object_batch(run_id, target_key, keys)
            for batch in _batches(rows, self.sink_batch_size, group="class_name"):
                if not sink_opened:
                    await open_target()
                name = batch[0]["class_name"]
                if name in (getattr(sink, "failed_tables", None) or {}):
                    continue
                await publish_write("object", name, len(batch))
                failures = set()
                started = time.perf_counter()
                await self._write_with_row_fallback(run_id=run_id, sink=sink, writer=sink.write_objects,
                    records=batch, record_kind="object", failed_ids=failures)
                performance_metrics["target_object_seconds"] += time.perf_counter() - started
                acknowledge("object", name, [r["object_id"] for r in batch], failures)
                await publish_receipt("object", batch, Counter({name: len(failures)}))
            record_progress.active = None

        async def write_confirmed_edge_batch(batch):
            name = batch[0]["relationship_key"]
            if writer_stopping or getattr(sink, "failed_tables", None):
                return
            if not sink_opened:
                await open_target()
            if self.reconcile_target_relations and name in cardinality_constraints:
                batch = await sink.select_nonreplacing_relations(batch)
                if not batch:
                    return
            await publish_write("relation", name, len(batch))
            failures = set()
            started = time.perf_counter()
            async def write(records):
                await self._write_and_record_relations(run_id, sink, records, early_destination)
            await self._write_with_row_fallback(run_id=run_id, sink=sink, writer=write, records=batch,
                record_kind="relation", failed_ids=failures)
            performance_metrics["target_relation_seconds"] += time.perf_counter() - started
            acknowledge("relation", name, [r["identity_hash"] for r in batch], failures)
            await publish_receipt("relation", batch, Counter({name: len(failures)}))

        async def write_closed_edges(keys, scope_sealed):
            if scope_sealed():
                return
            target_key = str(sink.target_key)
            eligible = {key: sides for key, sides in window_relations.items()
                        if all(record_progress.attempts["object"][endpoint] > record_progress.failures["object"][endpoint]
                               for endpoint in relation_ends[key])}
            for page in self.repository.closed_relation_batches(run_id, target_key, eligible, self.sink_batch_size, keys):
                if scope_sealed():
                    break
                for batch in _batches(page, self.sink_batch_size, group="relationship_key"):
                    await write_confirmed_edge_batch(batch)
            record_progress.active = None

        async def write_sealed(scans):
            complete = {key for key in executor.complete_relationship_keys(scans)
                        if frozen_dependencies.get('relation:' + key, set()) <= scans}
            newly_closed = (complete & cardinality_constraints.keys()) - validated_constraints - conflicted_constraints
            if newly_closed:
                count, conflicts = self.repository.relation_cardinality_conflicts(
                    run_id=run_id, constraints={key: cardinality_constraints[key] for key in newly_closed},
                    conflicted_keys=conflicted_constraints)
                if count and conflict_policy != IDENTITY_CONFLICT_POLICY_EXCLUDE:
                    raise PipelineQualityBlocked(failure_count=count, samples=[
                        conflict_sample(row, declared_cardinalities[row["relationship_key"]]) for row in conflicts])
                validated_constraints.update(newly_closed - conflicted_constraints)
            held = set().union(*(relation_ends.get(key, set()) for key in cardinality_constraints.keys() - validated_constraints))
            objects = {name for name, deps in source_dependencies.items() if deps and deps <= scans} - held
            # Independent objects are valid even if their relationship cannot be materialized.
            if conflict_policy == IDENTITY_CONFLICT_POLICY_EXCLUDE:
                objects = {name for name, deps in source_dependencies.items() if deps and deps <= scans}
            objects.difference_update(name for name, deps in source_dependencies.items() if pending_deletes & deps)
            if conflict_policy != IDENTITY_CONFLICT_POLICY_EXCLUDE:
                objects -= self.repository.conflicted_classes(run_id=run_id, names=objects - written_scopes["object"])
            relations = {key for key in complete - cardinality_constraints.keys()
                         if relation_ends.get(key) and relation_ends[key] <= objects
                         and declared_cardinalities.get(key) == "many_to_many"}
            # Net replacement always deletes old edges before adding new ones.
            if scope_type == "incremental" or include_deleted:
                relations.clear()
            for kind, names, writer in (("object", objects, self._write_objects),
                                        ("relation", relations, self._write_relations)):
                for name in sorted(names - written_scopes[kind]):
                    if writer_stopping:
                        return
                    if not sink_opened:
                        await open_target()
                    if kind == "relation" and (getattr(sink, "failed_tables", None) or
                            any(record_progress.failures["object"][endpoint] for endpoint in relation_ends[name])):
                        continue
                    started = time.perf_counter()
                    options = {"delete_mode": delete_mode} if kind == "object" else {"baseline_destination": early_destination}
                    await writer(run_id=run_id, sink=sink, class_progress=[], class_progress_callback=None,
                                 receipt_callback=publish_receipt, begin_callback=publish_write, scope_name=name, **options)
                    performance_metrics["target_" + kind + "_seconds"] += time.perf_counter() - started
                    written_scopes[kind].add(name)
            record_progress.active = None
            # The final gate still reports the conflict. Under partial publication, commit
            # independent sealed relations, retaining old target assignments until reconciliation.
            if (conflicted_constraints and scope_type in {"", "full"} and not include_deleted
                    and not pending_deletes and not getattr(sink, "failed_tables", None)
                    and (not self.reconcile_target_relations or callable(getattr(sink, "select_nonreplacing_relations", None)))):
                for key in sorted((complete & validated_constraints) - drained_after_conflict):
                    if (not relation_ends[key] <= written_scopes["object"]
                            or any(record_progress.failures["object"][end] for end in relation_ends[key])):
                        continue
                    rows = self.repository.iter_relations(run_id=run_id, scope_name=key, batch_size=self.sink_batch_size,
                                                          exclude_confirmed_target=str(sink.target_key))
                    for batch in _batches(rows, self.sink_batch_size, group="relationship_key"):
                        if writer_stopping:
                            return
                        await write_confirmed_edge_batch(batch)
                    drained_after_conflict.add(key)
                record_progress.active = None

        async def writer_tick():
            await asyncio.sleep(0)
            if writer_task is not None and writer_task.done():
                await writer_task

        namespace = str(ontology.get("publish_namespace") or ontology.get("namespace") or "").strip()
        early_destination = None
        if sealed_mode and self.reconcile_target_relations and namespace and active_relationship_keys:
            destination = getattr(sink, "relation_baseline_destination", None)
            if destination:
                early_destination = (destination, namespace)
                context = replace(context, verify_committed_relation_edges=True)

        async def flush_staged_objects() -> None:
            nonlocal stream_flushed_objects
            started = time.perf_counter()
            flushed = await self._flush_object_changes(
                run_id=run_id,
                sink=sink,
                delete_mode=delete_mode,
                receipt_callback=publish_receipt,
                begin_callback=publish_write if stage_callback else None,
            )
            record_progress.active = None
            performance_metrics["target_object_seconds"] += time.perf_counter() - started
            if flushed <= 0:
                return
            stream_flushed_objects += flushed
            source_rows_read = self.repository.processed_source_row_count(
                run_id=run_id
            )
            # 与源读取进度取较大值，避免"写完一批"把页面进度条往回拉。
            effective_rows = max(stream_flushed_objects, source_rows_read)
            # 边读边写仍在读阶段，stage key 必须留在 source_prepare：以前这里发
            # write_objects（75% 起），和读进度（10~70%）交替，页面会 93→89→93 回退。
            percent = max(
                source_percent_floor[0],
                source_scan_progress(
                    effective_rows, planned_rows,
                    max(0, active_scan_position[0] - 1), active_scan_position[1],
                ),
            )
            source_percent_floor[0] = percent
            await self._emit_stage(
                stage_callback,
                {
                    "key": "source_prepare",
                    "label": "准备源数据",
                    **{k: v for k, v in last_stage.items() if k.startswith("source_")},
                    "detail": f"边读边写：已写入 {stream_flushed_objects} 个对象",
                    "progress_percent": percent,
                    "object_processed": stream_flushed_objects,
                    "source_rows_read": source_rows_read,
                },
            )

        await self._emit_stage(
            stage_callback,
            {
                "key": "source_prepare",
                "label": "准备源数据",
                "detail": (
                    "正在读取、转换并清理源数据"
                    + ("；本次 API 同步未读取关系所需来源，已跳过关系："
                       + "、".join(scope["skipped_api_relations"])
                       if scope["skipped_api_relations"] else "")
                ),
                "skipped_api_relations": scope["skipped_api_relations"],
                "progress_percent": 10,
                "processed_rows": 0,
                "total_rows": planned_rows,
            },
        )
        self._emit_progress(progress_callback, 10)
        source_checkpoints: list[dict[str, Any]] = []
        scan_reports = []
        try:
            if stream_objects:
                # 目标结构/连接先就绪，随后源批次一完成 staging 就写对象（见 flush_staged_objects）。
                # 这些仍是「准备源数据」的子步骤：不能切到 target_connect/write_objects 阶段，
                # 否则阶段映射会把进度先推到 72~75 再撤回 22，页面看起来在倒退。
                await self._emit_stage(
                    stage_callback,
                    {
                        "key": "source_prepare",
                        "label": "准备源数据",
                        "detail": "正在连接目标系统并准备目标结构（边读边写）",
                        "progress_percent": 10,
                    },
                )
                if not bool(getattr(sink, "durable_across_process_restarts", False)):
                    self.repository.reset_sink_checkpoints(
                        run_id=run_id,
                        target_key=str(sink.target_key),
                    )
                opened_at = time.perf_counter()
                sink_opened = True  # abort also owns a partially opened target connection.
                await sink.open(context)
                performance_metrics["target_open_seconds"] += time.perf_counter() - opened_at
                sink_opened = True
                await self._record_target_schema_failures(run_id=run_id, sink=sink)
                self.repository.set_run_status(run_id=run_id, status="sinking")
                await self._emit_stage(
                    stage_callback,
                    {
                        "key": "source_prepare",
                        "label": "准备源数据",
                        "detail": "边读源数据边写入目标系统",
                        "progress_percent": 10,
                        "processed_rows": 0,
                        "total_rows": planned_rows,
                    },
                )
            staged_rows = 0
            # 行范围回执：被数据源「行范围」排除掉的行数（累计，跨所有来源）
            row_scope_skipped_out: dict[str, int] = {"rows": 0}
            source_started = time.perf_counter()
            for scan_index, scan in enumerate(execution_scans, start=1):
                source_table_index = scan_index
                source_table_total = len(execution_scans)
                active_scan_position[0] = scan_index
                active_scan_position[1] = source_table_total
                scan_id = str(scan.get("scan_id") or "")
                record_progress.reading = set(executor.object_names_for_scan(scan_id))
                scan_started_rows = staged_rows
                raw_scan_total_rows = max(0, int(scan.get("row_count") or 0)) or int(
                    scan_row_estimates.get(scan_id, 0)
                )
                scan_total_estimated = bool(scan_row_estimates.get(scan_id)) and not int(
                    scan.get("row_count") or 0
                )
                scan_row_limit = scope["scan_row_limits"].get(scan_id, 0)
                scan_total_rows = (
                    min(raw_scan_total_rows, scan_row_limit)
                    if scan_row_limit
                    else raw_scan_total_rows
                )
                await self._emit_stage(
                    stage_callback,
                    {
                        "key": "source_prepare",
                        "label": "准备源数据",
                        "detail": (
                            f"正在处理源表 {scan.get('table_name') or scan.get('scan_id') or '未命名来源'}"
                            + (
                                f"（本次最多读取 {scan_row_limit} 行）"
                                if scan_row_limit
                                else ""
                            )
                        ),
                        "progress_percent": (
                            max(
                                source_percent_floor[0],
                                source_scan_progress(scan_started_rows, planned_rows, source_table_index - 1, source_table_total),
                            )
                        ),
                        "processed_rows": scan_started_rows,
                        "total_rows": planned_rows,
                        "source_scan_id": scan_id,
                        "source_table": str(scan.get("table_name") or ""),
                            "source_table_index": int(source_table_index),
                            "source_table_total": int(source_table_total),
                        "source_processed_rows": 0,
                        "source_total_rows": scan_total_rows,
                        "source_total_estimated": bool(scan_total_estimated),
                    },
                )

                def report_source_progress(scan_rows: int) -> None:
                    current_rows = scan_started_rows + max(0, int(scan_rows))
                    progress = source_scan_progress(
                        current_rows, planned_rows, scan_index - 1, source_table_total,
                        scan_processed=scan_rows, scan_total=scan_total_rows,
                    )
                    # 同一阶段内只允许往前走：读进度、边读边写、关系上下文是三套
                    # 估算，不夹一下会出现 93% → 89% 的回退。
                    progress = max(source_percent_floor[0], progress)
                    source_percent_floor[0] = progress
                    self._emit_progress(progress_callback, progress)

                # A previously completed scope and a window writer must never share a target connection.
                window_names = {name for name, deps in source_dependencies.items() if deps == {scan_id}}
                projection = None
                if (early_writes and scope_type in {"", "full"} and not include_deleted and not pending_deletes
                        and not scope["scan_row_limits"].get(scan_id)
                        and conflict_policy == IDENTITY_CONFLICT_POLICY_EXCLUDE and window_names):
                    projection = executor.local_identity_projection(scan_id, window_names)
                complete_window_relations = executor.complete_relationship_keys({scan_id}) if projection else set()
                window_relations = {
                    key: cardinality_constraints.get(key, ()) for rel in ontology.get("relationships", ())
                    if (key := rel.get("relationship_key")) in active_relationship_keys
                    and relation_ends[key] <= window_names
                    and (rel.get("relationship_rule") or {}).get("edge_generation_strategy") == "same_table_split"
                    and (not self.reconcile_target_relations or declared_cardinalities.get(key) == "many_to_many"
                         or (key in cardinality_constraints and callable(getattr(sink, "select_nonreplacing_relations", None))))
                    and key in projection.relationship_keys and key in complete_window_relations
                    and frozen_dependencies.get("relation:" + key, set()) <= {scan_id}
                } if projection else {}
                for name in executor.object_names_for_scan(scan_id):
                    record_progress.wait_reasons["object", name] = (
                        f"等待 {scan.get('table_name') or scan_id} 的同一身份收齐" if projection and name in projection.names
                        else "等待对象的来源范围完整")
                for key, ends in relation_ends.items():
                    record_progress.wait_reasons["relation", key] = (
                        "等待端点确认 " + "、".join(sorted(ends)) if key in window_relations
                        else "等待端点及关系来源完整，核对基数和目标差异")
                if projection and writer_task is not None:
                    await writer_task
                    writer_task = None
                staged_count, candidate_cursor, scan_digest = await self._stage_source(
                    identity_projection=projection, write_closed=write_closed, write_closed_edges=write_closed_edges,
                    plan=plan,
                    scan=scan,
                    run_id=run_id,
                    executor=executor,
                    progress_callback=report_source_progress,
                    llm_progress_callback=llm_progress_callback,
                    stage_callback=stage_callback,
                    planned_rows=planned_rows,
                    staged_rows_offset=scan_started_rows,
                    source_table_index=scan_index,
                    source_table_total=source_table_total,
                    include_deleted=include_deleted and not (scan.get('scope_coverage') and (
                        scan_row_limit or scan.get('row_scope') or scan.get('row_filter_sql'))),
                    resource_budget=resource_budget,
                    row_limit=scan_row_limit,
                    after_batch=flush_staged_objects if stream_objects else writer_tick if early_writes else None,
                    row_scope_skipped_out=row_scope_skipped_out,
                    record_progress=record_progress,
                    percent_floor=source_percent_floor,
                    scan_total_rows=scan_total_rows,
                    scan_total_estimated=scan_total_estimated,
                    relation_activity_callback=relation_activity_callback,
                )
                if early_writes:
                    completed_scans.add(scan_id)
                    # At most one sealed group in flight. Staging remains the durable queue.
                    if writer_task is not None:
                        await writer_task
                    writer_task = asyncio.create_task(write_sealed(set(completed_scans)))
                    await writer_tick()
                record_progress.reading.clear()
                finished_names = [name for name, last_scan in last_object_scan.items() if last_scan == scan_id]
                if stage_callback and finished_names and isinstance(self.repository, PipelineStageRepository):
                    counts = self.repository.ready_object_counts(run_id=run_id, names=finished_names)
                    for name, total in counts.items():
                        record_progress.rows["object"][name].update(total=total, processed=total)
                evidence = scan.get('target_delete_evidence') or {}
                held_outputs = []
                if include_deleted:
                    filtered = scan_row_limit or scan.get('row_scope') or scan.get('row_filter_sql')
                    if (evidence.get('state') == 'incomplete_history' or evidence.get('requires_identity_review')
                            or filtered and evidence.get('deleted_row_count')):
                        held_outputs = (scan.get('scope_coverage') or {}).get('outputs') or []
                    elif evidence.get('state') == 'mixed_scope_baselines':
                        held_outputs = [name for name, bounds in evidence.get('output_windows', {}).items()
                                        if bounds.get('deleted_row_count') or bounds.get('state') == 'incomplete_history']
                scan_reports.append({"table": scan.get("table_name"), "scan_id": scan_id, "limited": bool(scan_row_limit),
                                     **({"materialization_scope": scan["materialization_scope"]}
                                        if not can_certify_source_absence(scan) else {}),
                                     "unresolved_delete_outputs": held_outputs,
                                     "planned": scan_total_rows or None, "processed": staged_count,
                                     "classes": sorted(executor.object_names_for_scan(scan_id))})
                staged_rows += staged_count
                if candidate_cursor:
                    checkpoint = {
                        "scan_id": scan_id,
                        "candidate_cursor": candidate_cursor,
                    }
                    if scan_digest:
                        checkpoint["scan_digest"] = scan_digest
                    source_checkpoints.append(checkpoint)
                report_source_progress(staged_rows - scan_started_rows)
                scan_done_percent = max(
                    source_percent_floor[0],
                    source_scan_progress(staged_rows, planned_rows, source_table_index, source_table_total),
                )
                source_percent_floor[0] = scan_done_percent
                await self._emit_stage(
                    stage_callback,
                    {
                        "key": "source_prepare",
                        "label": "准备源数据",
                        "detail": f"已完成源表 {scan.get('table_name') or scan.get('scan_id') or '未命名来源'}",
                        "progress_percent": scan_done_percent,
                        "processed_rows": staged_rows,
                        "total_rows": planned_rows,
                        "source_scan_id": scan_id,
                        "source_table": str(scan.get("table_name") or ""),
                            "source_table_index": int(source_table_index),
                            "source_table_total": int(source_table_total),
                        "source_processed_rows": max(staged_count, int(last_stage.get("source_processed_rows") or 0)),
                        "source_total_rows": scan_total_rows,
                        "source_total_estimated": scan_total_estimated,
                        "row_scope_skipped_rows": int(row_scope_skipped_out.get("rows", 0)),
                    },
                )
            if writer_task is not None:
                await writer_task
            verified_scans = set()
            if self.verify_source_window:
                managed_scans = [scan for scan in execution_scans if scan.get('storage') == 'postgresql_view_v2'
                                 and scan.get('scope_coverage') and scan.get('data_revision_id')]
                await self.verify_source_window(int(plan['project_id']), {
                    scan['datasource_id']: scan['data_revision_id'] for scan in managed_scans})
                verified_scans = {scan['scan_id'] for scan in managed_scans}
            scoped_scans = {s['scan_id'] for s in execution_scans if s.get('scope_coverage')}
            for report in scan_reports:
                if report['scan_id'] in scoped_scans:
                    report['revision_verified'] = report['scan_id'] in verified_scans
            if stream_objects:
                # 全量源数据读完：把最后一批对象写净，再进入关系阶段。
                await flush_staged_objects()
            performance_metrics["source_seconds"] = time.perf_counter() - source_started
            performance_metrics["source_rows"] = int(staged_rows)
            await self._emit_stage(
                stage_callback,
                {
                    "key": "relation_prepare",
                    "label": "准备关系数据",
                    "detail": "正在检查源数据质量",
                    "relation_substage": "quality_check",
                    "progress_percent": 70,
                    "processed_rows": staged_rows,
                    "total_rows": planned_rows,
                    "row_scope_skipped_rows": int(row_scope_skipped_out.get("rows", 0)),
                },
            )
            self._emit_progress(progress_callback, 70)
            self.repository.set_run_status(run_id=run_id, status="ready_for_sink")

            quality_filter = self.repository.quality_filter_summary(run_id=run_id)
            object_conflict_count = int(quality_filter["excluded_object_count"] or 0)
            row_failure_count = self.repository.row_failure_count(run_id=run_id)
            failure_code_counts = self.repository.row_failure_code_counts(run_id=run_id)
            # 用户口径（2026-09-21）：**值/样本层面的数据问题跳过并列出，不要让整批失败**。
            # 源数据本身有问题时用户往往改不了源库。但身份表达式这类**配置**问题
            # （unknown_tokens）不是数据问题，跳过只会静默丢对象，必须继续阻断。
            skippable_row_failure_count = sum(
                count
                for code, count in failure_code_counts.items()
                if code in SKIPPABLE_ROW_FAILURE_CODES
            )
            blocking_row_failure_count = row_failure_count - skippable_row_failure_count
            must_block_identity_conflicts = (
                object_conflict_count > 0
                and conflict_policy != IDENTITY_CONFLICT_POLICY_EXCLUDE
            )
            skipped_row_count = 0
            skipped_row_samples: list[dict[str, Any]] = []
            skipped_row_truncated = False
            if must_block_identity_conflicts or blocking_row_failure_count > 0:
                # 身份冲突（同一身份映射到不同对象）仍按策略阻断：这类问题静默跳过会整类丢对象，
                # 必须让人先处理（用户口径 2026-09-21 针对的是"值转换不了"的行级数据问题）。
                self.repository.set_run_status(run_id=run_id, status="failed")
                identity_rules_by_class = {
                    str(item.get("class_name") or item.get("entity_key") or "").strip(): (
                        item.get("identity_rule")
                        if isinstance(item.get("identity_rule"), dict)
                        else {}
                    )
                    for item in (plan.get("ontology") or {}).get("classes") or []
                    if isinstance(item, dict)
                    and str(item.get("class_name") or item.get("entity_key") or "").strip()
                }
                samples = self.repository.list_failures(
                    run_id=run_id,
                    limit=20,
                    identity_rules_by_class=identity_rules_by_class,
                )
                raise PipelineQualityBlocked(
                    failure_count=blocking_row_failure_count + (
                        object_conflict_count if must_block_identity_conflicts else 0
                    ),
                    samples=samples,
                )
            if object_conflict_count:
                self.repository.save_conflict_details(run_id=run_id)
            if skippable_row_failure_count:
                # 这些行不写入目标端，但在「数据同步记录 → 问题清单」里逐行可查
                # （pipeline_failures 按 run 持久化）。
                skipped_row_count = skippable_row_failure_count
                skipped_row_samples = self.repository.list_row_failures(
                    run_id=run_id,
                    limit=SKIPPED_ROW_SAMPLE_LIMIT,
                )
                skipped_row_truncated = skipped_row_count > len(skipped_row_samples)
                quality_detail = (
                    f"已跳过 {skipped_row_count} 行无法转换/校验的问题数据"
                    "（不阻断本次同步，明细见问题清单）"
                )
            else:
                quality_detail = "正在整理关系端点并检查关联"

            await self._emit_stage(
                stage_callback,
                {
                    "key": "relation_prepare",
                    "label": "准备关系数据",
                    "detail": quality_detail,
                    "relation_substage": "resolve_endpoints",
                    "progress_percent": 70,
                    "processed_rows": staged_rows,
                    "total_rows": planned_rows,
                    "skipped_row_count": skipped_row_count,
                },
            )
            self.repository.prepare_relation_endpoints(run_id=run_id)
            relation_baseline_destination = None
            release_scope = plan.get('release_scope') or {}
            full_refresh_ids = set(release_scope.get('full_refresh_datasource_ids') or [])
            baseline_scans = release_scope.get('lineage_source_baseline') or []
            complete_scans = set()
            frozen_scans = {scan['scan_id']: scan for scan in baseline_scans}
            for scan in execution_scans:
                scan_id = scan['scan_id']
                if not can_certify_source_absence(scan):
                    continue
                frozen = frozen_scans.get(scan_id)
                full_read = scope_type == 'full' and not release_scope.get('source_tables')
                if scope_type == 'incremental' and (frozen or scan.get('scope_coverage')):
                    full_read = (scan['datasource_id'] in full_refresh_ids and (not frozen or all(
                        scan.get(field) == frozen.get(field)
                        for field in ('datasource_id', 'table_name', 'table_ref', 'schema_name', 'storage')
                    )))
                managed = scan.get('storage') in {'postgresql_view', 'postgresql_view_v1', 'postgresql_view_v2'}
                if scan_id in scoped_scans and scan_id not in verified_scans:
                    continue
                if managed and full_read and not scope['scan_row_limits'].get(scan_id) and not any(scan.get(field) for field in (
                    'incremental_data_revision_id', 'incremental_data_revision_ids', 'row_scope', 'row_filter_sql',
                )):
                    complete_scans.add(scan_id)
            baseline_relationship_keys = executor.complete_relationship_keys(complete_scans) if complete_scans else set()
            for scan in plan.get('sources') or []:
                coverage = scan.get('scope_coverage') or {}
                for output, dependencies in (coverage.get('output_dependencies') or {}).items():
                    if output.startswith('relation:') and not set(dependencies) <= complete_scans:
                        baseline_relationship_keys.discard(output.removeprefix('relation:'))
            source_complete_relationships = frozenset(baseline_relationship_keys)
            if self.reconcile_target_relations and active_relationship_keys:
                ontology = plan.get('ontology') or {}
                namespace = str(ontology.get('publish_namespace') or ontology.get('namespace') or '').strip()
                destination = getattr(sink, 'relation_baseline_destination', None)
                if destination and namespace:
                    relation_baseline_destination = (destination, namespace)
                    context = replace(context, verify_committed_relation_edges=True)
            if target_window or frozen_dependencies:
                excluded = set(scope['skipped_api_relations']) | set(scope.get('skipped_relationship_keys') or [])
                excluded.update(skip_scope.get('relationships') or [])
                missing_classes = set(skip_scope.get('classes') or []) | set(skip_scope.get('class_attributes') or {})
                excluded.update(key for key, ends in relation_ends.items() if ends & missing_classes)
                baseline_relationship_keys -= excluded
                baseline_relationship_keys &= active_relationship_keys
                if (not include_deleted or not relation_baseline_destination or row_failure_count or object_conflict_count
                        or self.repository.relationship_quality_skipped_row_count(run_id=run_id)):
                    baseline_relationship_keys.clear()
            elif not (relation_baseline_destination and baseline_relationship_keys
                    and scope['enabled_classes'] is None and not any(scope['scan_row_limits'].values())
                    and not scope['skipped_api_relations'] and not scope.get('skipped_relationship_keys')
                    and not release_scope.get('api_source_sync')
                    and not execution_skips and not skip_scope and not row_failure_count and not object_conflict_count
                    and not self.repository.relationship_quality_skipped_row_count(run_id=run_id)):
                baseline_relationship_keys = set()
            if cardinality_constraints:
                await self._emit_stage(stage_callback, {
                    **last_stage, "detail": "正在校验关系基数",
                    "relation_substage": "check_cardinality",
                })
                remaining = {key: value for key, value in cardinality_constraints.items()
                             if key not in validated_constraints}
                conflict_count, conflicts = (self.repository.relation_cardinality_conflicts(
                    run_id=run_id, constraints=remaining,
                ) if remaining else (0, []))
                if conflict_count:
                    raise PipelineQualityBlocked(
                        failure_count=conflict_count,
                        samples=[conflict_sample(row, declared_cardinalities[row["relationship_key"]]) for row in conflicts],
                    )
                authoritative_full = (
                    scope_type in {"", "full"}
                    and scope["enabled_classes"] is None
                    and not any(scope["scan_row_limits"].values())
                    and not skip_scope
                    and not any(scan.get("incremental_data_revision_id") is not None
                                or scan.get("incremental_data_revision_ids")
                                or scan.get("row_scope") for scan in execution_scans)
                )
                if authoritative_full:
                    context = replace(context, cardinality_checked_relationships=frozenset(
                        source_complete_relationships & cardinality_constraints.keys()))
            await self._emit_stage(stage_callback, {
                **last_stage, "detail": "正在统计可写入的对象与关系",
                "relation_substage": "count_ready_records",
            })
            class_progress = self.repository.sink_progress_counts(run_id=run_id)
            record_progress.seal(class_progress)
            await self._emit_stage(
                stage_callback,
                {
                    "key": "target_connect",
                    "label": "连接目标系统",
                    "detail": "正在打开目标写入通道",
                    "progress_percent": 72,
                    "processed_rows": staged_rows,
                    "total_rows": planned_rows,
                },
            )
            self._emit_progress(progress_callback, 72)
            source_rows_read = self.repository.processed_source_row_count(run_id=run_id)
            # 部分对象同步时，空对象检查只看本次实际物化的对象集合。
            planned_object_classes = executor.materializing_class_names()
            publishable_object_rows = sum(
                max(0, int(item.get("total_rows") or 0))
                for item in class_progress
                if item.get("class_type") == "object"
            )
            # 空对象检查排除「整行被跳过」的情况：如果读到的行全都因行级数据问题
            # 被跳过（用户口径 2026-09-21：跳过并列出，不阻断），0 个可写对象是
            # 数据现状的结果，不是身份表达式配错。只有「存在未被跳过的行却仍没有
            # 任何可写对象」才是真正的配置问题，需要阻断。
            object_skip_count = max(0, skipped_row_count - int(failure_code_counts.get("relation_fanout_limit_exceeded") or 0))
            attempted_object_rows = max(0, source_rows_read - object_skip_count)
            if (
                attempted_object_rows > 0
                and planned_object_classes
                and publishable_object_rows == 0
                and not (isinstance(self.repository, PipelineStageRepository) and self.repository.all_objects_absent(
                    run_id, {s["scan_id"]: executor.object_names_for_scan(s["scan_id"]) for s in execution_scans}))
            ):
                self.repository.set_run_status(run_id=run_id, status="failed")
                details = {
                    "source_rows_read": source_rows_read,
                    "planned_object_classes": planned_object_classes,
                }
                if skipped_row_count:
                    details["skipped_row_count"] = skipped_row_count
                raise PipelineQualityBlocked(
                    failure_count=1,
                    samples=[{
                        "code": "object_materialization_empty",
                        "message": (
                            f"本次读取到 {source_rows_read} 行源数据"
                            + (
                                f"（其中 {skipped_row_count} 行因数据问题被跳过），但剩余数据"
                                if skipped_row_count
                                else "，但"
                            )
                            + "没有任何一行能转换成要写入数据库的业务对象。"
                            "请检查本次对象的来源表、主键/身份字段是否选对，"
                            "并确认这次单表同步没有把无关对象一起纳入。"
                        ),
                        "details": details,
                    }],
                )

            if not bool(getattr(sink, "durable_across_process_restarts", False)):
                self.repository.reset_sink_checkpoints(
                    run_id=run_id,
                    target_key=str(sink.target_key),
                )

            if not sink_opened:
                await open_target()
            elif sealed_mode and getattr(sink, "context", None) is not None:
                sink.context = context
            # The full quality pass temporarily moved the run to ready_for_sink.
            self.repository.set_run_status(run_id=run_id, status="sinking")
            if baseline_relationship_keys:
                destination, namespace = relation_baseline_destination
                await report_target_preparation("正在核对上次同步的关系并计算本次差异")
                while edges := self.repository.pending_target_relation_edges(
                    project_id=context.project_id, target_key=destination, namespace=namespace,
                    relationship_keys=baseline_relationship_keys, limit=self.sink_batch_size,
                ):
                    presence = await sink.read_relation_presence(edges)
                    self.repository.resolve_pending_target_relation_edges(
                        project_id=context.project_id, target_key=destination, namespace=namespace,
                        edges=edges, presence=presence,
                    )
                self.repository.stage_target_relation_difference(
                    run_id=run_id, target_key=destination, namespace=namespace,
                    relationship_keys=baseline_relationship_keys,
                )
                class_progress = self.repository.sink_progress_counts(run_id=run_id)
                record_progress.seal(class_progress)
            await self._emit_stage(
                stage_callback,
                {
                    "key": "write_objects",
                    "label": "写入对象数据",
                    "detail": (
                        "对象数据已随源批次写入目标，正在收尾"
                        if stream_objects
                        else "正在按批次写入对象数据"
                    ),
                    "progress_percent": 75,
                    "object_total": sum(
                        max(0, int(item.get("total_rows") or 0))
                        for item in class_progress
                        if item.get("class_type") == "object"
                    ),
                    "relation_total": sum(
                        max(0, int(item.get("total_rows") or 0))
                        for item in class_progress
                        if item.get("class_type") == "relation"
                    ),
                },
            )
            self._emit_progress(progress_callback, 75)
            if not stream_objects:
                await self._emit_class_progress(
                    class_progress_callback,
                    [
                        {
                            **item,
                            "processed_rows": 0,
                            "failed_rows": 0,
                            "status": "pending",
                        }
                        for item in class_progress
                    ],
                )
            capture_relation_samples = getattr(
                sink,
                "capture_relation_verification_records",
                None,
            )
            if callable(capture_relation_samples):
                sample_limit = max(
                    0,
                    int(getattr(sink, "relation_verify_sample_limit", 20)),
                )
                if sample_limit:
                    capture_relation_samples(
                        self.repository.iter_relations(
                            run_id=run_id,
                            batch_size=sample_limit,
                            after_key=None,
                        )
                    )
            # 用户 2026-10-09：**计数口径并列** —— 源行数 vs 收敛后对象数。
            # 去重维对象（object_row_policy=distinct_by_identity）会按身份归并（见 pipeline/staging.py），
            # 因此 `objects_written` 往往**小于**源行数；两个数都报出来，避免被误读为"丢数据"。
            source_rows_read = int(self.repository.processed_source_row_count(run_id=run_id) or 0)
            if stream_objects:
                # flush_staged_objects 已在每批源数据后执行；这里再兜底一次并回填对象进度。
                await flush_staged_objects()
                object_count = stream_flushed_objects
                await self._emit_class_progress(
                    class_progress_callback,
                    [
                        {
                            **item,
                            "processed_rows": int(item.get("total_rows") or 0),
                            "failed_rows": 0,
                            "status": "completed",
                        }
                        for item in class_progress
                        if item.get("class_type") == "object"
                    ],
                )
            else:
                object_write_started = time.perf_counter()
                object_count = await self._write_objects(
                    omit_active_scopes=tuple(written_scopes["object"]),
                    run_id=run_id,
                    sink=sink,
                    class_progress=class_progress,
                    class_progress_callback=class_progress_callback,
                    receipt_callback=publish_receipt,
                    begin_callback=publish_write,
                    delete_mode=delete_mode,
                )
                performance_metrics["target_object_seconds"] += time.perf_counter() - object_write_started
            await self._emit_stage(
                stage_callback,
                {
                    "key": "write_relations",
                    "label": "写入关系数据",
                    "detail": "正在按批次写入关系数据",
                    "progress_percent": 88,
                    "object_processed": object_count,
                    "source_rows_read": source_rows_read,
                },
            )
            self._emit_progress(progress_callback, 88)
            relation_write_started = time.perf_counter()
            if relation_baseline_destination and baseline_relationship_keys and (
                getattr(sink, 'failed_tables', None)
                or self.repository.target_write_summary(run_id=run_id, target_key=str(sink.target_key)).get('target_failed_rows')
            ):
                raise ValueError('目标对象写入存在失败，无法安全收敛旧关系')
            relation_count = await self._write_relations(
                omit_active_scopes=tuple(written_scopes["relation"]),
                run_id=run_id,
                sink=sink,
                class_progress=class_progress,
                class_progress_callback=class_progress_callback,
                receipt_callback=publish_receipt,
                begin_callback=publish_write,
                baseline_destination=relation_baseline_destination,
            )
            performance_metrics["target_relation_seconds"] += time.perf_counter() - relation_write_started
            await self._emit_stage(
                stage_callback,
                {
                    "key": "verify_complete",
                    "label": "校验并完成",
                    "detail": "正在校验写入结果并整理同步产物",
                    "progress_percent": 98,
                    "object_processed": object_count,
                    "source_rows_read": source_rows_read,
                    "relation_processed": relation_count,
                },
            )
            self._emit_progress(progress_callback, 98)
            finish_started = time.perf_counter()
            sink_result = await sink.finish()
            if release_batch_id and not limited_api and (sink_result or {}).get("write_completed"):
                try:
                    from ..targets.sql.index_policy import build_index_intent

                    # 仅在数据提交后生成轻量索引声明，随已有同步结果保存。
                    # scope_type 为空按 full 处理（与上方 execute 的归一化口径一致），
                    # 否则默认全量计划永远拿不到清理资格。
                    authoritative = (
                        scope_type in {"", "full", "full_incremental"}
                        and not (sync_scope or {}).get("selected_classes")
                        and not (sync_scope or {}).get("class_row_limits")
                        and not skip_scope
                        and not sink_result.get("destructive_ddl_plan")
                    )
                    intent = build_index_intent(sink, authoritative=authoritative)
                    if intent is not None:
                        sink_result["index_maintenance_intent"] = intent
                except Exception as exc:
                    observability_logger.warning("索引计划生成失败 (%s)", type(exc).__name__)
            # 走到这里说明目标写入没有抛错：本次可写集合已经全部落库。
            record_progress.settle(class_progress)
            if stage_callback is not None and last_stage:
                await self._emit_stage(stage_callback, last_stage)
            performance_metrics["target_finish_seconds"] = time.perf_counter() - finish_started
            performance_metrics["objects"] = int(object_count)
            performance_metrics["relations"] = int(relation_count)
            failure_count = self.repository.row_failure_count(run_id=run_id)
            failure_accounting = failure_accounting_from_code_counts(self.repository.row_failure_code_counts(run_id=run_id))
            failure_samples = (
                self.repository.list_row_failures(run_id=run_id, limit=200)
                if failure_count
                else []
            )
            quality_filter = self.repository.quality_filter_summary(run_id=run_id)
            relationship_quality = enrich_relationship_quality(
                self.repository.relationship_quality_summary(run_id=run_id),
                plan,
            )
            relationship_quality_skipped_row_count = (
                self.repository.relationship_quality_skipped_row_count(run_id=run_id)
            )
            write_summary = self.repository.target_write_summary(run_id=run_id, target_key=str(sink.target_key))
            performance_metrics.update(objects=write_summary["objects_written"], relations=write_summary["relations_written"])
            target_failed_rows = int(write_summary.get("target_failed_rows") or 0)
            if isinstance(self.repository, PipelineStageRepository):
                failure_accounting["absent_objects"] = self.repository.absent_object_counts(run_id)
                failure_accounting["source_issue_rows"] = self.repository.source_issue_row_count(run_id=run_id) if failure_count else 0
            skipped_row_count += target_failed_rows
            if target_failed_rows:
                skipped_row_samples = self.repository.list_row_failures(run_id=run_id, limit=SKIPPED_ROW_SAMPLE_LIMIT)
                skipped_row_truncated = skipped_row_count > len(skipped_row_samples)
            if (relation_baseline_destination and not skipped_row_count
                    and (sink_result or {}).get('write_completed')
                    and not (sink_result or {}).get('schema_operation_error_count')
                    and not getattr(sink, 'failed_tables', None)):
                destination, namespace = relation_baseline_destination
                self.repository.save_relation_target_baseline(
                    run_id=run_id, project_id=context.project_id, target_key=destination,
                    receipt_target_key=str(sink.target_key), namespace=namespace,
                    relationship_keys=baseline_relationship_keys,
                )
            performance_metrics["io"] = io_snapshot()
            performance_metrics["total_seconds"] = time.perf_counter() - run_started
            observability_logger.info(
                "pipeline_metrics run_id=%(run_id)s project_id=%(project_id)s batch_id=%(batch_id)s "
                "source_rows=%(source_rows)s objects=%(objects)s relations=%(relations)s "
                "source_seconds=%(source_seconds).3f target_open_seconds=%(target_open_seconds).3f "
                "target_object_seconds=%(target_object_seconds).3f target_relation_seconds=%(target_relation_seconds).3f "
                "target_finish_seconds=%(target_finish_seconds).3f total_seconds=%(total_seconds).3f io=%(io)s",
                {**performance_metrics, "project_id": plan.get("project_id"), "batch_id": release_batch_id},
            )
            result = {
                "run_id": str(run_id),
                "objects_written": object_count,
                "relations_written": relation_count,
                **write_summary,
                "partial_commit": False,
                "write_outcome": "completed_with_skips" if skipped_row_count or execution_skips else "completed",
                "execution_skips": execution_skips,
                "failure_count": failure_count,
                **failure_accounting,
                "failures": failure_samples,
                # 行级数据问题：跳过但不阻断，逐行明细由 pipeline_failures 持久化，
                # 前端「数据同步记录 → 问题清单」按 run 分页读取。
                "skipped_row_count": skipped_row_count,
                "skipped_row_samples": skipped_row_samples,
                "skipped_row_truncated": skipped_row_truncated,
                # 数据源「行范围」排除掉的行数（与上者不同：这是配置口径过滤，不是数据问题）
                "row_scope_skipped_rows": int(row_scope_skipped_out.get("rows", 0)),
                "quality_filter": quality_filter,
                "relationship_quality": relationship_quality,
                "skipped_api_relations": scope["skipped_api_relations"],
                "relationship_quality_skipped_row_count": relationship_quality_skipped_row_count,
                "sink": dict(sink_result or {}),
                "source_checkpoints": source_checkpoints,
                "scan_reports": scan_reports,
                "record_receipts": record_progress.snapshot(),
                # 页面/日志可观测：分阶段耗时，定位慢在源读取、目标对象还是关系写入。
                "performance_metrics": performance_metrics,
            }
            llm_summary = executor.llm_summary()
            if llm_summary is not None:
                persist_summary = getattr(self.llm_runner, "persist_summary", None)
                if callable(persist_summary):
                    try:
                        persist_summary(
                            batch_id=release_batch_id,
                            project_id=int(plan["project_id"]),
                            summary=llm_summary,
                        )
                    except Exception as exc:
                        llm_summary["summary_persistence_error"] = str(exc)
                result["llm_structuring"] = llm_summary
            if persist_receipt:
                self.repository.complete_target(run_id=run_id, result=result)
            else:
                self.repository.set_run_status(run_id=run_id, status="completed")
            try:
                self.repository.discard_staged_records(run_id=run_id)
            except Exception:
                logger.warning("completed run staging cleanup deferred run_id=%s", run_id, exc_info=True)
            return result
        except BaseException as exc:
            writer_stopping = True
            if writer_task is not None:
                # Let an in-flight commit obtain its receipt before closing the shared sink.
                await asyncio.gather(writer_task, return_exceptions=True)
            try:
                await self._record_target_schema_failures(run_id=run_id, sink=sink, errors=getattr(exc, "schema_operation_errors", None))
            except Exception:
                logger.warning("could not persist target schema diagnostics run_id=%s", run_id, exc_info=True)
            try:
                progress = self.repository.target_write_summary(run_id=run_id, target_key=str(sink.target_key))
            except Exception:
                progress = {"write_accounting_complete": False}
            boundary = getattr(exc, "source_read_boundary", None)
            if isinstance(boundary, dict):
                try:
                    checkpoint = self.repository.get_sink_checkpoint(run_id=run_id, target_key=str(sink.target_key),
                                                                     record_kind="objects_delta") or {}
                    boundary["target_processed_through_key"] = _checkpoint_values(checkpoint.get("last_key"))
                    boundary["target_checkpoint_failed_rows"] = checkpoint.get("failed_rows")
                except Exception:
                    logger.warning("target checkpoint unavailable run=%s", run_id, exc_info=True)
            target_progress = getattr(exc, "target_write_progress", {}) or {}
            for output_key, delta_key in (("objects_written", "uncheckpointed_objects_written"),
                                          ("relations_written", "uncheckpointed_relations_written")):
                progress[output_key] = int(progress.get(output_key) or 0) + int(target_progress.get(delta_key) or 0)
            committed = bool(progress.get("objects_written") or progress.get("relations_written")
                             or progress.get("relations_deleted") or target_progress.get("relations_deleted")
                             or target_progress.get("objects_written") or target_progress.get("relations_written"))
            try:
                failure_codes = self.repository.row_failure_code_counts(run_id=run_id)
                progress.update(failure_accounting_from_code_counts(failure_codes))
                progress["failure_count"] = sum(failure_codes.values())
                if isinstance(self.repository, PipelineStageRepository):
                    progress["absent_objects"] = self.repository.absent_object_counts(run_id)
                    progress["source_issue_rows"] = self.repository.source_issue_row_count(run_id=run_id) if failure_codes else 0
                if progress["failure_count"]:
                    progress["failures"] = self.repository.list_row_failures(run_id=run_id, limit=200)
            except Exception:
                logger.warning("could not read failure accounting run_id=%s", run_id, exc_info=True)
            exc.pipeline_result = {
                "run_id": str(run_id), **progress,
                "performance_metrics": {**performance_metrics, "io": io_snapshot(),
                                        "total_seconds": time.perf_counter() - run_started},
                "scan_reports": scan_reports,
                "record_receipts": record_progress.snapshot(),
                "partial_commit": committed or bool(target_progress.get("partial_commit")),
                "write_outcome": ("commit_unknown" if target_progress.get("commit_unknown") or target_progress.get("write_outcome") == "commit_unknown"
                                  or not progress.get("write_accounting_complete", True) else
                                  "partially_committed" if committed else "not_started"),
            }
            if sink_opened:
                try:
                    await sink.abort(exc)
                except Exception:
                    logger.warning("target abort failed run_id=%s", run_id, exc_info=True)
            if not isinstance(exc, ReleaseJobLeaseLost):
                self.repository.set_run_status(run_id=run_id, status="failed")
            raise
        finally:
            record_progress.close()

    async def _stage_source(
        self,
        *,
        plan: dict[str, Any],
        scan: dict[str, Any],
        run_id: str,
        executor: MappingIRExecutor,
        progress_callback: Callable[[int], None] | None = None,
        llm_progress_callback: Callable[[dict[str, Any]], Any] | None = None,
        stage_callback: Callable[[dict[str, Any]], Any] | None = None,
        planned_rows: int = 0,
        staged_rows_offset: int = 0,
        source_table_index: int = 0,
        source_table_total: int = 0,
        include_deleted: bool = False,
        row_limit: int = 0,
        resource_budget: _RunResourceBudget,
        after_batch: Callable[[], Any] | None = None,
        identity_projection=None,
        write_closed=None,
        write_closed_edges=None,
        row_scope_skipped_out: dict[str, int] | None = None,
        record_progress: RecordProgress | None = None,
        percent_floor: list[int] | None = None,
        scan_total_rows: int | None = None,
        scan_total_estimated: bool = False,
        relation_activity_callback: Callable[[dict[str, Any]], None] | None = None,
    ) -> tuple[int, dict[str, Any], str]:
        scan_id = str(scan.get("scan_id") or "")
        if not scan_id:
            raise ValueError("发布计划来源缺少 scan_id")
        scan_started = time.perf_counter()
        checkpoint = self.repository.get_checkpoint(run_id=run_id, scan_id=scan_id)
        if checkpoint and executor.has_llm_for_scan(scan_id):
            failed = self.repository.checkpoint_llm_failure_rows(
                run_id, scan_id, int(checkpoint["last_row_index"]),
            )
            executor.restore_llm_rows(scan_id, int(checkpoint.get("processed_rows") or 0), failed)
        if checkpoint and checkpoint.get("status") == "completed":
            if executor.has_llm_for_scan(scan_id):
                executor.record_llm_dataset_checkpoint(scan_id=scan_id, datasource_id=int(scan["datasource_id"]),
                    table_name=scan["table_name"], processed_rows=int(checkpoint.get("processed_rows") or 0))
                await self._emit_llm_progress(llm_progress_callback, executor.llm_summary())
            saved_key = str(checkpoint.get("last_row_key") or "")
            if saved_key.startswith("api-receipt:"):
                receipt = json.loads(saved_key[len("api-receipt:"):])
                return int(checkpoint.get("processed_rows") or 0), receipt["candidate_cursor"], receipt["scan_digest"]
            cursor = json.loads(saved_key[len("external-cursor:"):]) if saved_key.startswith("external-cursor:") else {}
            return int(checkpoint.get("processed_rows") or 0), cursor, ""
        after_row_index = int((checkpoint or {}).get("last_row_index", -1))
        after_row_key = str((checkpoint or {}).get("last_row_key") or "") or None
        reader = self.source_reader_factory(scan)
        pending: list[tuple[int, dict[str, Any], str | None, str]] = []
        object_rows_staged = 0
        expected_data_revision = scan.get("data_revision_id")
        prepared_extraction = scan.get("prepared_extraction") or {}
        pinned_revision = prepared_extraction.get("data_revision_id")
        if pinned_revision is not None and expected_data_revision != pinned_revision:
            raise ValueError(f"已冻结抽取结果版本 {pinned_revision} 与扫描计划的数据修订不一致")
        evidence = scan.get('target_delete_evidence')
        allowed_keys = set((evidence or {}).get('include_keys') or ())
        excluded_keys = set((evidence or {}).get('exclude_keys') or ())
        delete_revisions = set((evidence or {}).get('delete_revisions') or ())
        if evidence is not None:
            include_deleted = (include_deleted and bool(evidence.get('deleted_row_count'))
                               and not evidence.get('requires_identity_review'))
        reader_kwargs = {
            "project_id": int(plan["project_id"]),
            "datasource_id": int(scan["datasource_id"]),
            "table_name": str(scan["table_name"]),
            "storage": str(scan.get("storage") or "postgresql_view"),
            "after_row_index": after_row_index,
            "batch_size": self.source_batch_size,
            "include_deleted": include_deleted,
        }
        if scan.get("incremental_data_revision_id") is not None:
            reader_kwargs["incremental_data_revision_id"] = int(scan["incremental_data_revision_id"])
        if scan.get("incremental_data_revision_ids"):
            reader_kwargs["incremental_data_revision_ids"] = list(scan["incremental_data_revision_ids"])
        row_filter_sql = ''
        if reader_kwargs["storage"] == "postgresql_view_v2":
            reader_kwargs["after_row_key"] = after_row_key
            # 数据源行范围：主服务在发布计划里编译好的 JSONB 保留谓词（无则不过滤）
            row_filter_sql = str(scan.get("row_filter_sql") or "").strip()
            if row_filter_sql:
                reader_kwargs["row_filter_sql"] = row_filter_sql
        elif reader_kwargs["storage"] == "external_source":
            reader_kwargs.update(after_row_key=after_row_key, fields=sorted(set(scan.get("fields") or ()) | executor.presence_fields(scan_id)) if scan.get("fields") else [],
                                 table_ref=scan.get("table_ref"), schema_name=scan.get("schema_name"),
                                 read_context={key: scan.get(key) for key in ("row_scope", "row_scope_fingerprint", "schema_fingerprint")})
        # 回执：行范围排除掉多少行（count(无谓词) - count(有谓词)），供批次进度与结果展示。
        if identity_projection and reader_kwargs["storage"] == "external_source" and not row_limit and identity_projection.anchor:
            # Preserve the original request fingerprint when resuming an older cursor.
            if not after_row_key or (after_row_key.startswith("external-cursor:") and
                    json.loads(after_row_key[len("external-cursor:"):]).get("identity_anchor") == identity_projection.anchor):
                reader_kwargs["read_context"]["identity_anchor"] = identity_projection.anchor
        if row_filter_sql:
            row_scope_skipped = 0
            count_rows = getattr(reader, "count_rows", None)
            if callable(count_rows):
                try:
                    total_rows = count_rows(
                        project_id=int(plan["project_id"]),
                        datasource_id=int(scan["datasource_id"]),
                        table_name=str(scan["table_name"]),
                        storage=str(scan.get("storage") or "postgresql_view"),
                        include_deleted=include_deleted,
                    )
                    kept_rows = count_rows(
                        project_id=int(plan["project_id"]),
                        datasource_id=int(scan["datasource_id"]),
                        table_name=str(scan["table_name"]),
                        storage=str(scan.get("storage") or "postgresql_view"),
                        include_deleted=include_deleted,
                        row_filter_sql=row_filter_sql,
                    )
                    row_scope_skipped = max(0, int(total_rows) - int(kept_rows))
                except Exception:
                    row_scope_skipped = 0
            if row_scope_skipped_out is not None:
                row_scope_skipped_out["rows"] = int(
                    row_scope_skipped_out.get("rows", 0)
                ) + row_scope_skipped
        rows = None
        configure_api = getattr(reader, "configure_stage", None) if reader_kwargs["storage"] == "api_source" else None
        source_io = SourceIO(self.stream_sealed_scopes or callable(configure_api))
        processed_rows = 0
        relation_specs = list(executor.relation_context_specs_for_scan(scan_id))
        saved_scan_rows = int((checkpoint or {}).get("processed_rows") or 0)
        limited_api_scan = reader_kwargs['storage'] == 'api_source' and bool(row_limit)
        remaining_limit = max(0, int(row_limit) - saved_scan_rows) if limited_api_scan else row_limit
        if limited_api_scan and not remaining_limit:
            # 已提交最后一组暂存但尚未标记完成，重试不再请求下一页。
            self.repository.complete_source(run_id=run_id, scan_id=scan_id)
            source_io.close()
            return 0, {}, ''
        if scan_total_rows is None:
            scan_total_rows = max(0, int(scan.get("row_count") or 0))

        api_progress = {}
        def source_snapshot(*, staged: int, read: int, percent: int, detail: str) -> dict[str, Any]:
            return {
                "key": "source_prepare",
                "label": "准备源数据",
                "detail": detail,
                "progress_percent": percent,
                "processed_rows": staged_rows_offset + staged,
                "total_rows": planned_rows,
                "source_scan_id": scan_id,
                "source_table": str(scan.get("table_name") or ""),
                "source_table_index": source_table_index,
                "source_table_total": source_table_total,
                "source_rows_read": resource_budget.source_rows,
                "source_processed_rows": saved_scan_rows + read,
                "source_total_rows": scan_total_rows,
                "source_total_estimated": scan_total_estimated,
                **api_progress,
            }

        if callable(configure_api):
            last_page_update = 0.0
            async def page_update(read, total, number, phase):
                nonlocal last_page_update
                api_progress.update(api_page=number, api_rows_received=read)
                if total is not None:
                    api_progress.update(api_source_total=total,
                                        source_total_rows=min(total, row_limit) if row_limit else total,
                                        source_total_estimated=False)
                now = time.monotonic()
                if now - last_page_update >= 1 or read == total:
                    last_page_update = now
                    await self._emit_stage(stage_callback, source_snapshot(
                        staged=processed_rows, read=processed_rows, percent=percent_floor[0] if percent_floor else 0,
                        detail=f"{phase} · {scan.get('table_name') or scan_id}"))

            def observe_page(read, total, number, phase):
                asyncio.run_coroutine_threadsafe(page_update(read, total, number, phase), source_io.loop).result()

            configure_api(after_row_key, observe_page)

        def resolve_relation_contexts(
            pending_rows: list[tuple[int, dict[str, Any], str | None, str]],
        ) -> dict[int, dict[str, list[dict[str, dict[str, Any]]]]]:
            if not relation_specs:
                return {}
            resolver = getattr(reader, "resolve_relation_contexts", None)
            if not callable(resolver):
                raise ValueError(
                    f"来源读取器未提供关系上下文解析能力，无法执行 {scan_id} 的多表关系"
                )
            # 关系上下文不再读「参数配置」：平台侧固定安全上限，data-sync 按
            # 内部固定小批请求 + 自动拆批（2026-10-24 终态）。
            return resolver(
                project_id=int(plan["project_id"]),
                row_indices=[
                    row_index
                    for row_index, _source_row, _source_row_key, _row_state in pending_rows
                ],
                relation_specs=relation_specs,
                batch_size=self.source_batch_size,
                # 在线关系型数据源的行不落平台库：驱动行的字段值必须随请求带上，
                # 平台侧才能按连接键在源库做有界只读 JOIN（平台持久化来源会忽略它）。
                driver_rows={
                    row_index: source_row
                    for row_index, source_row, _source_row_key, _row_state in pending_rows
                },
            )

        def persist_stage(**kwargs):
            if isinstance(self.repository, PipelineStageRepository):
                from ..release_execution import assert_current_release_lease
                from ..onn_jobs import assert_lease
                def check_owner():
                    assert_lease(self.repository.connection_factory)
                    assert_current_release_lease(self.repository.connection_factory)
                kwargs["before_commit"] = check_owner
            if (plan.get("ontology") or {}).get("identity_alias_jobs"):
                from .identity_aliases import apply_aliases
                kwargs["rows"] = apply_aliases(plan, kwargs["rows"])
            if record_progress is None or type(self.repository) is not PipelineStageRepository:
                self.repository.stage_rows(**kwargs)
                return
            return self.repository.stage_rows(**kwargs, collect_progress=True)

        def stage_rows(**kwargs):
            counts = persist_stage(**kwargs)
            if record_progress is not None:
                record_progress.add_staged(counts)

        async def persist_chunk(rows):
            kwargs = dict(run_id=run_id, scan_id=scan_id, rows=rows)
            if identity_projection:
                counts = await asyncio.to_thread(persist_stage, **kwargs)
                if record_progress is not None:
                    record_progress.add_staged(counts)
            else:
                stage_rows(**kwargs)

        async def stage_pending(transforms: AsyncExitStack) -> int:
            nonlocal object_rows_staged
            if not pending:
                return 0

            async def llm_batches(*, object_context=None, prepare=None):
                async def transform(item, context):
                    index, row, _, state = item
                    return await executor.transform_row_async(
                        scan_id=scan_id, row_index=index, row=row, row_state=state,
                        relation_contexts=object_context(index) if object_context else context,
                    )

                async def heartbeat():
                    await self._emit_llm_progress(llm_progress_callback, executor.llm_summary())

                return await transforms.enter_async_context(aclosing(ordered_transform_batches(
                    pending, transform, window=self.llm_transform_batch_size, prepare=prepare,
                    heartbeat=heartbeat if llm_progress_callback else None,
                )))
            rows_in_batch = processed_rows + len(pending)
            batch_percent = max(
                percent_floor[0] if percent_floor else 0,
                source_scan_progress(
                    staged_rows_offset + rows_in_batch, planned_rows, source_table_index - 1,
                    source_table_total, scan_processed=rows_in_batch, scan_total=scan_total_rows,
                ),
            )
            if percent_floor is not None and not executor.has_llm_for_scan(scan_id):
                percent_floor[0] = batch_percent
            relation_snapshot = None
            last_relation_activity = time.monotonic()
            if stage_callback is not None and relation_specs:
                relation_snapshot = {
                    **source_snapshot(staged=processed_rows, read=rows_in_batch, percent=percent_floor[0] if percent_floor else batch_percent,
                                      detail="正在解析当前来源批次的关系上下文"),
                    "relation_substage": "resolve_contexts",
                }
                # 行已由读取器交付，关系页与源检查点可能还需长时间才能完成。
                await self._emit_stage(stage_callback, relation_snapshot)

            context_rows_read = 0

            def report_relation_page(count: int) -> None:
                nonlocal last_relation_activity, context_rows_read
                if relation_snapshot is None or relation_activity_callback is None:
                    return
                context_rows_read += count
                now = time.monotonic()
                if now - last_relation_activity >= 3.0:
                    last_relation_activity = now
                    table = relation_snapshot["source_table"] or scan_id
                    relation_activity_callback({
                        **relation_snapshot,
                        "detail": f"正在转换并暂存 {table}，本批已读取 {context_rows_read:,} 条关联上下文",
                    })

            # 终态关系上下文：外部在线源支持 NDJSON 流式返回。对象先按行写入，
            # 关系上下文按页消费/转换/暂存，不再持有整批上下文，也不受单批 JSON 上限约束。
            stream_relation_contexts = getattr(reader, "iter_relation_contexts", None)
            stream_relation_pages = getattr(reader, "stream_relation_contexts", None)
            if (
                relation_specs
                and (callable(stream_relation_contexts) or callable(stream_relation_pages))
            ):
                row_by_index = {
                    int(row_index): (source_row, source_row_key, row_state)
                    for row_index, source_row, source_row_key, row_state in pending
                }
                object_outputs = []
                object_buffer = []
                object_buffer_bytes = object_buffer_records = initial_object_count = 0
                relation_quality = {}
                source_object_ids = {}
                observed_relations = set()
                object_specs = [spec for spec in relation_specs if spec.get("requires_object_context")]
                edge_specs = [spec for spec in relation_specs if not spec.get("requires_object_context")]
                streamed_keys = {str(spec["relationship_key"]) for spec in edge_specs}

                # Even a unique companion per driver may carry large text or JSON fields.
                with CandidateIndex(max_rows=self.source_batch_size, max_bytes=self.source_batch_max_bytes,
                                    encode=encode_wire_value, decode=decode_wire_value) as object_index:
                    seen_views = set()
                    if object_specs:
                        # Object composition permits one qualifying match per driver and view. Resolve
                        # it first so attribute evaluation never retains all the unrelated edge pages.
                        inner_roles = {s["relationship_key"]: s["inner_roles"] for s in object_specs}

                        def keep_object_context(index, key, context):
                            if not all(context.get(role) for role in inner_roles[key]):
                                return
                            identity = (int(index), key)
                            if identity in seen_views:
                                raise MappingIRContractError(f"逻辑关联连接 {key} 在主表键上产生了多条匹配；当前对象身份无法唯一确定目标实例")
                            seen_views.add(identity)
                            object_index.add((str(index),), [key, context], _payload_size_bytes(context))

                        options = dict(project_id=int(plan["project_id"]), row_indices=list(row_by_index),
                                       relation_specs=object_specs, batch_size=self.source_batch_size,
                                       driver_rows={index: item[0] for index, item in row_by_index.items()})
                        if callable(stream_relation_pages):
                            def keep_page(page):
                                for index, relations in page.items():
                                    for key, contexts in relations.items():
                                        for context in contexts:
                                            keep_object_context(index, key, context)
                                        report_relation_page(len(contexts))
                            await source_io.stream(stream_relation_pages, keep_page, **options, page_rows=_DEFAULT_RELATION_CONTEXT_PAGE_ROWS)
                        else:
                            async for event in source_io.rows(stream_relation_contexts(**options), _payload_size_bytes,
                                                              max_bytes=self.source_batch_max_bytes, row_limit=0):
                                keep_object_context(event["row_index"], event["relationship_key"], event["context"])
                                report_relation_page(1)

                    object_index.finish()

                    def for_object(index):
                        if not object_specs:
                            return None
                        return {key: [context] for key, context in object_index.find((str(index),))} or None

                    async def evaluated_rows():
                        if executor.has_llm_for_scan(scan_id):
                            await self._emit_llm_progress(llm_progress_callback, executor.llm_summary())
                            async for batch in await llm_batches(object_context=for_object):
                                executor.record_llm_chunk()
                                await self._emit_llm_progress(llm_progress_callback, executor.llm_summary())
                                for item, output in batch:
                                    yield item, output
                        else:
                            for item in pending:
                                index, row, _, state = item
                                yield item, executor.transform_row(scan_id=scan_id, row_index=index, row=row,
                                    row_state=state, relation_contexts=for_object(index))

                    async for (row_index, source_row, source_row_key, row_state), output in evaluated_rows():
                        output.source_row_key = source_row_key
                        source_object_ids[int(row_index)] = {item.class_name: item.object_id for item in output.objects}
                        relation_quality[int(row_index)] = {q.relationship_key: q for q in output.relation_quality}
                        # 当前行即可生成的关系保留；外部关联由流式页生成。
                        output.relations = [r for r in output.relations if r.relationship_key not in streamed_keys]
                        output.relation_quality = []
                        object_outputs.append((row_index, output))
                        initial_object_count += len(output.objects)
                        object_buffer.append((row_index, output))
                        object_buffer_bytes += resource_budget.reserve_outputs([output])
                        object_buffer_records += len(output.objects) + len(output.relations)
                        if object_buffer_bytes >= self.source_batch_max_bytes or object_buffer_records >= _DEFAULT_OUTPUT_BATCH_RECORDS:
                            stage_rows(run_id=run_id, scan_id=scan_id,
                                rows=[(index, replace(item, failures=[], relation_quality=[])) for index, item in object_buffer],
                                advance_checkpoint=False)
                            for _index, item in object_buffer:
                                item.objects, item.relations = [], []
                            object_buffer, object_buffer_bytes, object_buffer_records = [], 0, 0
                # 对象留在当前有界源批中；所有关系页成功后再一并推进源检查点。
                # 否则页传输中断时重启会跳过该批尚未处理的关系。

                page_size = _DEFAULT_RELATION_CONTEXT_PAGE_ROWS
                page_byte_limit = _DEFAULT_RELATION_CONTEXT_PAGE_BYTES
                page_contexts: dict[int, dict[str, list[dict[str, dict[str, Any]]]]] = {}
                buffered_bytes: dict[tuple[int, str], int] = {}
                page_bytes = 0
                relation_outputs = []
                relation_output_bytes = relation_output_records = 0

                def flush_relation_outputs() -> None:
                    nonlocal relation_output_bytes, relation_output_records
                    if not relation_outputs:
                        return
                    # One helper page can contain many driver rows. Keep COPY
                    # batched across those rows, while the source checkpoint
                    # remains unchanged until every page succeeds.
                    stage_rows(run_id=run_id, scan_id=scan_id,
                        rows=list(relation_outputs), advance_checkpoint=False)
                    relation_outputs.clear()
                    relation_output_bytes = relation_output_records = 0

                def materialize_relation_page(
                    row_index: int,
                    relationship_key: str,
                    contexts: list[dict[str, dict[str, Any]]],
                ) -> None:
                    nonlocal relation_output_bytes, relation_output_records
                    if not contexts:
                        return
                    source = row_by_index.get(int(row_index))
                    if source is None:
                        return
                    for page in _paginate_relation_contexts(
                        list(contexts),
                        max_rows=page_size,
                        max_bytes=page_byte_limit,
                    ):
                        output = executor.transform_row(
                            scan_id=scan_id,
                            row_index=int(row_index),
                            row=source[0],
                            # transform_row 已绑定当前行，只接收关系键；再套行号会令已查到的关联被当成缺失。
                            relation_contexts={relationship_key: page},
                            row_state=source[2],
                            relationships_only=True,
                            source_object_ids=source_object_ids[int(row_index)],
                            relationship_keys={relationship_key},
                        )
                        # 质量计数随整个源批和检查点一次提交；分页中断重放不能重复累加。
                        # 未返回上下文的关系保留初次转换产生的缺失计数。
                        for quality in output.relation_quality:
                            if quality.relationship_key != relationship_key:
                                continue
                            key = (int(row_index), relationship_key)
                            previous = relation_quality[int(row_index)].get(relationship_key)
                            if key in observed_relations and previous:
                                quality = replace(quality, **{
                                    field: getattr(previous, field) + getattr(quality, field)
                                    for field in ("blank_join_count", "unmatched_join_count", "endpoint_id_failure_count",
                                                  "materialized_relation_count", "fanout_limit_exceeded_count")})
                            relation_quality[int(row_index)][relationship_key] = quality
                            observed_relations.add(key)
                        # 只保留当前关系，对象留在 object_outputs 随整批提交，避免重复写入。
                        output.objects = []
                        output.relations = [r for r in output.relations if r.relationship_key == relationship_key]
                        output.failures = []
                        output.relation_quality = []
                        output.source_row_key = source[1]
                        relation_outputs.append((int(row_index), output))
                        relation_output_bytes += resource_budget.reserve_outputs([output])
                        relation_output_records += len(output.relations)
                        if (relation_output_bytes >= self.source_batch_max_bytes
                                or relation_output_records >= _DEFAULT_OUTPUT_BATCH_RECORDS):
                            flush_relation_outputs()

                def flush_relation_page(row_index: int, relationship_key: str) -> None:
                    nonlocal page_bytes, page_size
                    row_entry = page_contexts.get(row_index) or {}
                    contexts = row_entry.get(relationship_key) or []
                    if not contexts:
                        return
                    group_bytes = buffered_bytes.pop((row_index, relationship_key))
                    materialize_relation_page(int(row_index), relationship_key, contexts)
                    # 平台自适应关系页：按本页平均上下文大小估算下一批条数；
                    # 长文本页自动缩小，窄行页自动放大，用户无需配置。
                    average_context_bytes = max(
                        1.0,
                        group_bytes / len(contexts),
                    )
                    page_size = max(20, min(1_000, int(page_byte_limit / average_context_bytes)))
                    row_entry[relationship_key] = []
                    page_bytes -= group_bytes

                relation_stream_started = time.perf_counter()
                relation_stream_events = 0
                relation_stream_wait_seconds = 0.0
                if edge_specs and callable(stream_relation_pages):
                    def on_relation_page(page: dict[int, dict[str, list[dict[str, dict[str, Any]]]]]) -> None:
                        for row_index, relationships in (page or {}).items():
                            for relationship_key, contexts in (relationships or {}).items():
                                materialize_relation_page(int(row_index), str(relationship_key), contexts)
                                report_relation_page(len(contexts))

                    await source_io.stream(stream_relation_pages, on_relation_page,
                        project_id=int(plan["project_id"]),
                        row_indices=[int(item[0]) for item in pending],
                        relation_specs=edge_specs,
                        page_rows=page_size,
                        batch_size=self.source_batch_size,
                        driver_rows={int(item[0]): item[1] for item in pending},
                    )
                elif edge_specs:
                    event_iterator = iter(stream_relation_contexts(
                        project_id=int(plan["project_id"]),
                        row_indices=[int(item[0]) for item in pending],
                        relation_specs=edge_specs,
                        driver_rows={
                            int(row_index): source_row
                            for row_index, source_row, _source_row_key, _row_state in pending
                        },
                        batch_size=self.source_batch_size,
                    ))
                    wait_started = time.perf_counter()
                    async for event in source_io.rows(event_iterator, _payload_size_bytes, max_bytes=page_byte_limit, row_limit=0):
                        relation_stream_wait_seconds += time.perf_counter() - wait_started
                        relation_stream_events += 1
                        row_index = int(event.get("row_index") or 0)
                        relationship_key = str(event.get("relationship_key") or "")
                        context = event.get("context")
                        if not relationship_key or not isinstance(context, dict):
                            continue
                        current = page_contexts.setdefault(row_index, {}).setdefault(relationship_key, [])
                        current.append(context)
                        size = _payload_size_bytes(context)
                        page_bytes += size
                        key = (row_index, relationship_key)
                        buffered_bytes[key] = buffered_bytes.get(key, 0) + size
                        if page_bytes >= page_byte_limit:
                            for buffered_index, buffered_relations in list(page_contexts.items()):
                                for buffered_key in list(buffered_relations):
                                    flush_relation_page(buffered_index, buffered_key)
                        elif len(current) >= page_size:
                            flush_relation_page(row_index, relationship_key)
                        report_relation_page(1)
                        wait_started = time.perf_counter()
                    for row_index, relations in list(page_contexts.items()):
                        for relationship_key in list(relations.keys()):
                            flush_relation_page(row_index, relationship_key)
                if (relation_outputs
                        and object_buffer_bytes + relation_output_bytes <= self.source_batch_max_bytes
                        and object_buffer_records + relation_output_records <= _DEFAULT_OUTPUT_BATCH_RECORDS):
                    # The common scalar join fits in the same bounded source
                    # batch. Merge by driver row so COPY and source accounting
                    # commit once, rather than adding 200-row page transactions.
                    object_output_by_index = dict(object_outputs)
                    for row_index, relation_output in relation_outputs:
                        object_output_by_index[row_index].relations.extend(relation_output.relations)
                    relation_outputs.clear()
                else:
                    flush_relation_outputs()
                for row_index, output in object_outputs:
                    output.relation_quality = list(relation_quality[int(row_index)].values())
                relation_stream_elapsed = time.perf_counter() - relation_stream_started
                observability_logger.info(
                    "relation_context_metrics run_id=%s scan_id=%s rows=%s specs=%s events=%s wait_seconds=%.3f process_seconds=%.3f total_seconds=%.3f",
                    run_id,
                    scan_id,
                    len(pending),
                    len(relation_specs),
                    relation_stream_events,
                    relation_stream_wait_seconds,
                    max(0.0, relation_stream_elapsed - relation_stream_wait_seconds),
                    relation_stream_elapsed,
                )
                stage_rows(run_id=run_id, scan_id=scan_id, rows=object_outputs)
                object_rows_staged += initial_object_count
                await self._emit_stage(stage_callback, source_snapshot(
                    staged=rows_in_batch, read=rows_in_batch, percent=batch_percent,
                    detail="已转换当前批次的对象与关联数据",
                ))
                if after_batch is not None:
                    await after_batch()
                return len(pending)

            if executor.has_llm_for_scan(scan_id):
                # Publish the phase before awaiting the first model result.
                await self._emit_llm_progress(llm_progress_callback, executor.llm_summary())
                processed = 0
                flushed_rows = 0
                last_flush = time.monotonic()
                async def prepare_contexts(chunk):
                    relation_contexts = await source_io.call(resolve_relation_contexts, chunk)
                    resource_budget.reserve_relation_contexts(relation_contexts)
                    return relation_contexts

                async for batch in await llm_batches(prepare=prepare_contexts if relation_specs else None):
                    staged = []
                    for (row_index, _source_row, source_row_key, _row_state), output in batch:
                        output.source_row_key = source_row_key
                        staged.append((row_index, output))
                    resource_budget.reserve_outputs(output for _row_index, output in staged)
                    stage_rows(
                        run_id=run_id,
                        scan_id=scan_id,
                        rows=staged,
                    )
                    processed += len(staged)
                    executor.record_llm_chunk()
                    if progress_callback is not None:
                        progress_callback(processed_rows + processed)
                    current_rows = staged_rows_offset + processed_rows + processed
                    chunk_percent = max(
                        percent_floor[0] if percent_floor else 0,
                        source_scan_progress(
                            current_rows, planned_rows, source_table_index - 1, source_table_total,
                            scan_processed=processed_rows + processed,
                            scan_total=scan_total_rows,
                        ),
                    )
                    if percent_floor is not None:
                        percent_floor[0] = chunk_percent
                    await self._emit_stage(
                        stage_callback,
                        {
                            "key": "source_prepare",
                            "label": "准备源数据",
                            "detail": f"正在处理源表 {scan.get('table_name') or scan_id}",
                            "progress_percent": chunk_percent,
                            "processed_rows": current_rows,
                            "total_rows": planned_rows,
                            "source_scan_id": scan_id,
                            "source_table": str(scan.get("table_name") or ""),
                            "source_table_index": int(source_table_index),
                            "source_table_total": int(source_table_total),
                            "object_processed": int(object_rows_staged),
                            "source_processed_rows": saved_scan_rows + rows_in_batch,
                            "source_total_rows": scan_total_rows,
                            "source_total_estimated": scan_total_estimated,
                            **api_progress,
                        },
                    )
                    await self._emit_llm_progress(
                        llm_progress_callback,
                        executor.llm_summary(),
                    )
                    # Keep the target's existing bulk size on warm-cache runs.
                    # Cold inference still exposes ready rows to the writer promptly.
                    if after_batch and (processed == len(pending)
                            or processed - flushed_rows >= self.sink_batch_size
                            or time.monotonic() - last_flush >= 1.0):
                        await after_batch()
                        flushed_rows = processed
                        last_flush = time.monotonic()
                return processed
            else:
                relation_contexts = await source_io.call(resolve_relation_contexts, pending) if relation_specs else {}
                resource_budget.reserve_relation_contexts(relation_contexts)
                transformed = (
                        executor.transform_row(
                            scan_id=scan_id,
                            row_index=row_index,
                            row=source_row,
                            relation_contexts=relation_contexts.get(row_index),
                            row_state=row_state,
                        )
                    for row_index, source_row, _source_row_key, row_state in pending
                )
            staged, staged_bytes, staged_records = [], 0, 0
            for (row_index, _source_row, source_row_key, _row_state), output in zip(pending, transformed):
                output.source_row_key = source_row_key
                staged_bytes += resource_budget.reserve_outputs([output])
                staged_records += len(output.objects) + len(output.relations)
                object_rows_staged += len(output.objects)
                staged.append((row_index, output))
                if staged_bytes >= self.source_batch_max_bytes or staged_records >= _DEFAULT_OUTPUT_BATCH_RECORDS:
                    await persist_chunk(staged)
                    staged, staged_bytes, staged_records = [], 0, 0
            if staged:
                await persist_chunk(staged)
            current_rows = staged_rows_offset + processed_rows + len(pending)
            relation_percent = max(
                percent_floor[0] if percent_floor else 0,
                source_scan_progress(
                    current_rows, planned_rows, source_table_index - 1, source_table_total,
                    scan_processed=processed_rows + len(pending),
                    scan_total=scan_total_rows,
                ),
            )
            if percent_floor is not None:
                percent_floor[0] = relation_percent
            await self._emit_stage(
                stage_callback,
                {
                    "key": "source_prepare",
                    "label": "准备源数据",
                    "detail": f"正在处理源表 {scan.get('table_name') or scan_id}",
                    "progress_percent": relation_percent,
                    "processed_rows": current_rows,
                    "total_rows": planned_rows,
                    "source_scan_id": scan_id,
                    "source_table": str(scan.get("table_name") or ""),
                            "source_table_index": int(source_table_index),
                            "source_table_total": int(source_table_total),
                            "object_processed": int(object_rows_staged),
                    "source_processed_rows": saved_scan_rows + rows_in_batch,
                    "source_total_rows": scan_total_rows,
                    "source_total_estimated": scan_total_estimated,
                    **api_progress,
                },
            )
            if after_batch is not None:
                await after_batch()
            return len(pending)

        window = IdentityWindow(identity_projection) if identity_projection else None
        window_writer = None
        window_stopping = False
        window_updated = asyncio.Event()
        staged_through = 0
        input_rows = None
        try:
            rows = await source_io.call(reader.iter_rows, **reader_kwargs)
            rows_read = 0
            pending_bytes = 0
            source_batches = 0
            transform_and_stage_seconds = 0.0

            committed_sequence = 0
            published_bytes = 0
            drained_bytes = 0

            def scope_sealed():
                return window_stopping or (window.complete and committed_sequence == window.rows_read)

            async def drain_window():
                nonlocal drained_bytes
                while not scope_sealed():
                    window_updated.clear()
                    through, byte_boundary = committed_sequence, published_bytes
                    for keys in window.closed(through, self.sink_batch_size):
                        if scope_sealed():
                            return
                        await write_closed(keys)
                        await write_closed_edges(keys, scope_sealed)
                    drained_bytes = byte_boundary
                    if drained_bytes < published_bytes:
                        continue
                    delay = window.next_flush_delay()
                    if delay is None or scope_sealed():
                        return
                    try:
                        await asyncio.wait_for(window_updated.wait(), timeout=delay)
                    except asyncio.TimeoutError:
                        pass  # Release a sparse committed page even if the next source page stalls.

            async def flush_pending() -> int:
                nonlocal source_batches, transform_and_stage_seconds, window_writer, committed_sequence, published_bytes
                started = time.perf_counter()
                async with AsyncExitStack() as transforms:
                    count = await stage_pending(transforms)
                transform_and_stage_seconds += time.perf_counter() - started
                source_batches += 1
                if window is not None:
                    # Acknowledge only fully persisted input. Multiple committed batches can
                    # coalesce while the consumer is waiting for a slower target.
                    committed_sequence = staged_through
                    published_bytes += max(1, pending_bytes)
                    window_updated.set()
                    if window_writer is not None and (window_writer.done()
                            or published_bytes - drained_bytes >= window.byte_limit):
                        await window_writer
                        window_writer = None
                    if window_writer is None:
                        window_writer = asyncio.create_task(drain_window())
                return count

            input_rows = source_io.rows(rows, _payload_size_bytes, max_bytes=self.source_batch_max_bytes, row_limit=remaining_limit)
            if window is not None:
                input_rows = window.rows(input_rows)
            async for source_row in input_rows:
                # 部分对象同步：到达本次行数上限后停止读取该来源表，
                # 但保留完整检查点语义，后续增量或全量运行不受影响。
                if remaining_limit and rows_read >= int(remaining_limit):
                    break
                rows_read += 1
                resource_budget.reserve_source_row(dict(source_row))
                row_index = int(source_row["row_index"])
                observed_revision = source_row.get("data_revision_id")
                # 发布计划绑定的是数据源「当前整体快照版本」；视图暴露的是「该行最后写入的版本」。
                # 未被触碰的行仍带旧的逐行版本号（例如整体到 v32，而原始行仍是 v29），
                # 因此只有「行最后写入版本 > 计划快照版本」才说明计划创建后数据又变了，
                # 必须阻断；逐行版本 ≤ 快照版本都属于该快照内的合法行，不能误报。
                if expected_data_revision is not None:
                    try:
                        observed_int = int(observed_revision) if observed_revision is not None else None
                        expected_int = int(expected_data_revision)
                    except (TypeError, ValueError):
                        observed_int = None
                        expected_int = None
                    missing_persisted_revision = observed_int is None and reader_kwargs["storage"] == "postgresql_view_v2"
                    wrong_revision = observed_int != expected_int if pinned_revision is not None else (
                        observed_int is not None and observed_int > expected_int
                    )
                    if expected_int is not None and (missing_persisted_revision or wrong_revision):
                        table = str(scan.get("table_ref") or scan["table_name"])
                        datasource_id = int(scan["datasource_id"])
                        if missing_persisted_revision:
                            code = "source_data_revision_missing"
                            message = f"缺少来源数据版本（计划版本 {expected_int}）"
                        else:
                            code = "source_data_revision_changed"
                            message = f"来源数据版本已变化（计划版本 {expected_int}，读取版本 {observed_int}）"
                        error = ValueError(f"数据源 {datasource_id} 的表 {table} {message}，必须重新生成发布计划")
                        error.code = code
                        error.source_revision = {"datasource_id": datasource_id, "table_name": table,
                                                 "expected_revision": expected_int, "observed_revision": observed_int}
                        raise error
                row_state = str(source_row.get("row_state") or "active").strip().lower() or "active"
                if row_state == 'deleted' and scan.get('scope_coverage') and not include_deleted:
                    continue
                if row_state == 'deleted' and evidence is not None:
                    key = source_row.get('row_key')
                    if not include_deleted or not key or not (key in allowed_keys or
                            (observed_revision in delete_revisions and key not in excluded_keys)):
                        continue
                pending.append(
                    (
                        row_index,
                        dict(source_row.get("data") or {}),
                        str(source_row.get("row_key") or "") or None,
                        row_state,
                    )
                )
                staged_through = source_row.get("_window_sequence", 0)
                pending_bytes += _payload_size_bytes(dict(source_row.get("data") or {}))
                if (
                    len(pending) >= self.source_batch_size
                    or pending_bytes >= self.source_batch_max_bytes
                    or source_row.get("page_end") is True
                ):
                    processed_rows += await flush_pending()
                    if progress_callback is not None:
                        progress_callback(processed_rows)
                    # 平台自适应源批次：按本批平均行大小估算下一批行数，窄行放大、
                    # 宽行/长文本缩小；不要求用户计算或配置。
                    if pending:
                        average_row_bytes = max(1.0, pending_bytes / len(pending))
                        self.source_batch_size = max(
                            100,
                            min(5_000, int(self.source_batch_max_bytes / average_row_bytes)),
                        )
                    pending = []
                    pending_bytes = 0
            if pending:
                processed_rows += await flush_pending()
                if progress_callback is not None:
                    progress_callback(processed_rows)
            if (pinned_revision is not None and prepared_extraction.get('result_rows') is not None
                    and not row_limit and not row_filter_sql and not scan.get('incremental_data_revision_id')
                    and not scan.get('incremental_data_revision_ids')
                    and saved_scan_rows + rows_read != int(prepared_extraction['result_rows'])):
                raise ValueError(f"已冻结抽取版本 {pinned_revision} 实际读取行数与版本记录不符")
            if window_writer is not None:
                window_updated.set()
                await window_writer
            candidate = getattr(reader, "candidate_cursor", None)
            scan_digest = str(getattr(reader, "scan_digest", "") or "").strip()
            receipt = {}
            if reader_kwargs["storage"] == "api_source" and row_limit:
                # A truncated scan cannot advance the upstream cursor.
                candidate, scan_digest = {}, ""
            if reader_kwargs["storage"] == "api_source" and isinstance(candidate, dict) and candidate and scan_digest:
                receipt["last_row_key"] = "api-receipt:" + json.dumps({
                    "candidate_cursor": candidate,
                    "scan_digest": scan_digest,
                }, separators=(",", ":"), ensure_ascii=False)
            self.repository.complete_source(run_id=run_id, scan_id=scan_id, **receipt)
            observability_logger.info(
                "source_scan_metrics run_id=%s scan_id=%s table=%s rows=%s batches=%s "
                "transform_and_stage_seconds=%.3f seconds=%.3f",
                run_id,
                scan_id,
                scan.get("table_name"),
                processed_rows,
                source_batches,
                transform_and_stage_seconds,
                time.perf_counter() - scan_started,
            )
            executor.record_llm_dataset_checkpoint(
                scan_id=scan_id,
                datasource_id=int(scan["datasource_id"]),
                table_name=str(scan["table_name"]),
                processed_rows=saved_scan_rows + processed_rows,
            )
            if executor.has_llm_for_scan(scan_id) and llm_progress_callback:
                await self._emit_llm_progress(llm_progress_callback, executor.llm_summary())
            return (
                processed_rows,
                dict(candidate) if isinstance(candidate, dict) else {},
                scan_digest,
            )
        finally:
            scan_error = sys.exc_info()[1]
            window_stopping = scan_error is not None
            window_updated.set()
            if window_writer is not None:
                await asyncio.gather(window_writer, return_exceptions=True)
            if input_rows is not None:
                await input_rows.aclose()
            if window is not None:
                window.close()
            close_rows = getattr(rows, "close", None)
            if callable(close_rows):
                await source_io.call(close_rows)
            close_reader = getattr(reader, "close", None)
            keep_snapshot = False
            boundary = getattr(scan_error, "source_read_boundary", None)
            if isinstance(boundary, dict):
                boundary["scan_id"] = scan_id
                try:
                    saved = self.repository.get_checkpoint(run_id=run_id, scan_id=scan_id) or {}
                    boundary["staged_through_row_index"] = saved.get("last_row_index")
                    cursor = str(saved.get("last_row_key") or "")
                    if cursor.startswith("external-cursor:"):
                        snapshot = json.loads(cursor[len("external-cursor:"):])
                        session = str(snapshot.get("session_id") or "")
                        if session:
                            import hashlib
                            boundary["snapshot_fingerprint"] = hashlib.sha256(session.encode()).hexdigest()[:16]
                except Exception:
                    logger.warning("source checkpoint unavailable run=%s scan=%s", run_id, scan_id, exc_info=True)
            if isinstance(scan_error, ReleaseJobLeaseLost) or getattr(scan_error, "retryable", False):
                try:
                    saved = self.repository.get_checkpoint(run_id=run_id, scan_id=scan_id) or {}
                    keep_snapshot = str(saved.get("last_row_key") or "").startswith("external-cursor:")
                except Exception:
                    pass
            try:
                if callable(close_reader) and not keep_snapshot:
                    await source_io.call(close_reader)
            finally:
                source_io.close()

    @staticmethod
    def _emit_progress(
        progress_callback: Callable[[int], None] | None,
        progress_percent: int,
    ) -> None:
        if progress_callback is not None:
            progress_callback(max(0, min(100, int(progress_percent))))

    @staticmethod
    async def _emit_llm_progress(
        callback: Callable[[dict[str, Any]], Any] | None,
        summary: dict[str, Any] | None,
    ) -> None:
        if callback is None or summary is None:
            return
        result = callback(json.loads(json.dumps(summary, ensure_ascii=False, default=str)))
        if asyncio.iscoroutine(result) or asyncio.isfuture(result):
            await result

    @staticmethod
    async def _emit_stage(
        callback: Callable[[dict[str, Any]], Any] | None,
        snapshot: dict[str, Any],
    ) -> None:
        if callback is None:
            return
        result = callback(json.loads(json.dumps(snapshot, ensure_ascii=False, default=str)))
        if asyncio.iscoroutine(result) or asyncio.isfuture(result):
            await result

    @staticmethod
    async def _emit_class_progress(
        callback: Callable[[list[dict[str, Any]]], Any] | None,
        items: list[dict[str, Any]],
    ) -> None:
        if callback is None or not items:
            return
        result = callback(items)
        if asyncio.iscoroutine(result) or asyncio.isfuture(result):
            await result

    @staticmethod
    def _is_target_row_error(exc: Exception) -> bool:
        """目标库单行数据错误（可跳过）与连接/事务故障（必须上抛）的区分。"""

        if getattr(exc, "code", "") in {"sql_attribute_binding_invalid", "platform_batch_refused"} or hasattr(exc, "schema_operation_errors"):
            return False
        sqlstate = str(getattr(exc, "sqlstate", None) or getattr(exc, "pgcode", None) or "")
        if sqlstate:
            return sqlstate[:2] in {"22", "23"}
        if getattr(exc, "retryable", None) is True:
            return False
        text = str(exc).lower()
        if any(marker in text for marker in (
            "connection", "server closed", "timeout", "timed out",
            "infailedsqltransaction", "current transaction is aborted",
            "not connected", "could not connect",
        )):
            return False
        return any(marker in text for marker in (
            "value too long", "invalid input", "out of range", "not-null",
            "violates", "invalid", "conversion", "类型", "字段", "长度",
            "null value", "null constraint", "data exception",
        ))

    @staticmethod
    def _target_failure(
        record: dict[str, Any],
        *,
        record_kind: str,
        target_key: str,
        exc: Exception,
    ) -> RowFailure:
        row_index = int(record.get("row_index") or record.get("first_row_index") or 0)
        table_name = str(record.get("table_name") or record.get("class_name") or record.get("relationship_key") or "")
        message = str(exc)
        field_name = None
        target_field = None
        for marker in ("column \"", "字段 ", "column '", "for column "):
            if marker in message:
                tail = message.split(marker, 1)[1]
                field_name = tail.split("\"", 1)[0].split("'", 1)[0].split(" ", 1)[0].strip()
                target_field = field_name
                break
        return RowFailure(
            code="target_write_error",
            message=f"{record_kind} write skipped: {message}",
            datasource_id=int(record.get("datasource_id") or 0),
            table_name=table_name,
            row_index=row_index,
            field_name=field_name,
            target_field=target_field,
            details={
                "target_key": target_key,
                "record_kind": record_kind,
                "class_name": record.get("class_name"),
                "object_id": record.get("object_id"),
                "relationship_key": record.get("relationship_key"),
                "error": message[:2000],
            },
        )

    async def _write_with_row_fallback(
        self,
        *,
        run_id: str,
        sink: TargetSink,
        writer: Callable[[list[dict[str, Any]]], Any],
        records: list[dict[str, Any]],
        record_kind: str,
        failed_by_class: dict[str, int] | None = None,
        failed_ids: set | None = None,
    ) -> int:
        """尝试写一批；失败则二分隔离坏行，坏行记录后跳过，其余继续写。"""

        skipped = 0
        acknowledged = 0
        target_key = str(sink.target_key)

        async def attempt(batch: list[dict[str, Any]]) -> None:
            nonlocal skipped, acknowledged
            if not batch:
                return
            try:
                result = writer(batch)
                if asyncio.iscoroutine(result) or asyncio.isfuture(result):
                    await result
                acknowledged += len(batch)
                return
            except Exception as exc:  # noqa: BLE001 - 逐行隔离目标数据错误
                if not self._is_target_row_error(exc):
                    progress = dict(getattr(exc, "target_write_progress", {}) or {})
                    key = "uncheckpointed_relations_written" if record_kind == "relation" else "uncheckpointed_objects_written"
                    progress[key] = int(progress.get(key) or 0) + acknowledged
                    progress["partial_commit"] = bool(progress.get("partial_commit") or acknowledged)
                    exc.target_write_progress = progress
                    raise
                if len(batch) > 1:
                    middle = len(batch) // 2
                    await attempt(batch[:middle])
                    await attempt(batch[middle:])
                    return
                failure = self._target_failure(
                    batch[0],
                    record_kind=record_kind,
                    target_key=target_key,
                    exc=exc,
                )
                self.repository.record_failure(
                    run_id=run_id,
                    scan_id=f"target:{target_key}",
                    failure=failure,
                )
                skipped += 1
                if failed_ids is not None:
                    failed_ids.add(batch[0]["identity_hash" if record_kind == "relation" else "object_id"])
                if failed_by_class is not None:
                    key = str(batch[0].get("relationship_key" if record_kind == "relation" else "class_name") or "")
                    failed_by_class[key] = failed_by_class.get(key, 0) + 1

        await attempt(list(records))
        return skipped

    async def _record_target_schema_failures(self, *, run_id: str, sink: TargetSink, errors=None) -> None:
        candidates = [*list(getattr(sink, "schema_errors", []) or []), *list(errors or [])]
        errors = list({json.dumps(error, sort_keys=True, default=str): error for error in candidates}.values())
        if not errors:
            return
        for error in errors:
            table_name = str(error.get("table") or "")
            self.repository.record_failure(
                run_id=run_id,
                scan_id=f"target:{sink.target_key}",
                failure=RowFailure(
                    code="target_schema_error",
                    message=f"目标结构操作 {error.get('kind') or ''} 失败（表 {table_name or '待确认'}）：{error.get('error') or ''}",
                    datasource_id=0,
                    table_name=table_name,
                    row_index=0,
                    field_name=error.get("column"),
                    target_field=error.get("column"),
                    details={
                        "target_key": str(sink.target_key),
                        "record_kind": "schema",
                        "kind": error.get("kind"),
                        "error": str(error.get("error") or "")[:2000],
                    },
                ),
            )
        setattr(sink, "schema_errors", [])

    async def _write_objects(
        self,
        *,
        run_id: str,
        sink: TargetSink,
        class_progress: list[dict[str, Any]],
        class_progress_callback: Callable[[list[dict[str, Any]]], Any] | None,
        receipt_callback: Callable[..., Any] | None = None,
        delete_mode: str = "block",
        begin_callback=None,
        scope_name: str | None = None,
        omit_active_scopes: tuple[str, ...] = (),
    ) -> int:
        target_key = str(sink.target_key)
        cursor_kind = "object" if scope_name is None else f"object:{scope_name}"
        selection = ({"scope_name": scope_name} if scope_name is not None else
                     {"omit_active_scopes": omit_active_scopes} if omit_active_scopes else {})
        checkpoint = self.repository.get_sink_checkpoint(
            run_id=run_id,
            target_key=target_key,
            record_kind=cursor_kind,
        )
        total = int((checkpoint or {}).get("succeeded_rows") or 0)
        if scope_name is not None and (checkpoint or {}).get("status") == "completed":
            return total
        after_key = _checkpoint_key((checkpoint or {}).get("last_key"))
        if isinstance(self.repository, PipelineStageRepository) and self.stream_sealed_scopes:
            selection['exclude_confirmed_target'] = target_key
        records = self.repository.iter_objects(
            run_id=run_id,
            batch_size=self.sink_batch_size,
            after_key=after_key,
            **selection,
        )
        progress_by_class = {
            str(item["class_name"]): dict(item)
            for item in class_progress
            if item.get("class_type") == "object"
        }
        processed_by_class = {name: 0 for name in progress_by_class}
        failed_by_class: dict[str, int] = {}
        for batch in _batches(records, self.sink_batch_size, group="class_name"):
            if begin_callback is not None:
                await begin_callback("object", batch[0]["class_name"], len(batch))
            batch_started = time.perf_counter()
            active = [
                record
                for record in batch
                if str(record.get("row_state") or "active").strip().lower() != "deleted"
            ]
            failed_tables = set(getattr(sink, "failed_tables", set()) or set())
            if failed_tables:
                active = [
                    record
                    for record in active
                    if str(record.get("class_name") or "") not in failed_tables
                    and str(record.get("from_class") or "") not in failed_tables
                    and str(record.get("to_class") or "") not in failed_tables
                    and str(record.get("table_name") or "") not in failed_tables
                ]
            deleted = [
                record
                for record in batch
                if str(record.get("row_state") or "active").strip().lower() == "deleted"
            ]
            skipped = len(batch) - len(active) - len(deleted)
            prior_failures = failed_by_class.copy() if receipt_callback else {}
            filtered_failures = Counter()
            if receipt_callback and failed_tables:
                active_ids = {id(record) for record in active}
                deleted_ids = {id(record) for record in deleted}
                filtered_failures.update(str(record["class_name"]) for record in batch
                                         if id(record) not in active_ids and id(record) not in deleted_ids)
            if active:
                skipped += await self._write_with_row_fallback(
                    run_id=run_id,
                    sink=sink,
                    writer=sink.write_objects,
                    records=active,
                    record_kind="object",
                    failed_by_class=failed_by_class,
                )
            if deleted:
                await self._write_object_deletes(sink, deleted, delete_mode)
                if delete_mode == "block":
                    skipped += len(deleted)
                    if receipt_callback:
                        filtered_failures.update(str(record["class_name"]) for record in deleted)
            last = batch[-1]
            self.repository.advance_sink_checkpoint(
                run_id=run_id,
                target_key=target_key,
                record_kind=cursor_kind,
                last_key=(str(last["class_name"]), str(last["object_id"])),
                processed_rows=len(batch),
                succeeded_rows=len(batch) - skipped,
                failed_rows=skipped,
            )
            total += len(batch) - skipped
            if receipt_callback is not None:
                filtered_failures.update(Counter(failed_by_class) - Counter(prior_failures))
                await receipt_callback("object", batch, filtered_failures)
            observability_logger.info(
                "target_batch_metrics kind=object run_id=%s rows=%s total=%s seconds=%.3f",
                run_id,
                len(batch),
                total,
                time.perf_counter() - batch_started,
            )
            changed: list[dict[str, Any]] = []
            for record in batch:
                name = str(record.get("class_name") or "")
                if name in processed_by_class:
                    processed_by_class[name] += 1
            for name in {str(record["class_name"]) for record in batch if str(record["class_name"]) in processed_by_class}:
                processed = processed_by_class[name]
                if processed <= 0:
                    continue
                item = progress_by_class[name]
                changed.append({
                    **item,
                    "processed_rows": processed,
                    "failed_rows": failed_by_class.get(name, 0),
                    "status": "completed" if processed >= int(item["total_rows"]) else "running",
                })
            await self._emit_class_progress(class_progress_callback, changed)
        self.repository.advance_sink_checkpoint(
            run_id=run_id,
            target_key=target_key,
            record_kind=cursor_kind,
            last_key=_checkpoint_key(
                (self.repository.get_sink_checkpoint(
                    run_id=run_id,
                    target_key=target_key,
                    record_kind=cursor_kind,
                ) or {}).get("last_key")
            ),
            processed_rows=0,
            status="completed",
        )
        await self._emit_class_progress(
            class_progress_callback,
            [
                {
                    **item,
                    "processed_rows": int(item.get("total_rows") or 0),
                    "failed_rows": failed_by_class.get(name, 0),
                    "status": "completed",
                }
                for name, item in progress_by_class.items()
                if int(item.get("total_rows") or 0) > 0
                and processed_by_class.get(name, 0) >= int(item.get("total_rows") or 0)
            ],
        )
        return total

    @staticmethod
    async def _write_object_deletes(
        sink: TargetSink,
        records: list[dict[str, Any]],
        delete_mode: str,
    ) -> None:
        """Dispatch staged deletes to the target's optional delete contract."""

        if delete_mode == "soft_delete":
            writer = getattr(sink, "delete_objects", None)
            if not callable(writer):
                raise ValueError("目标插件不支持 delete_objects 删除能力")
            await writer(records)
            return
        if delete_mode == "tombstone":
            writer = getattr(sink, "tombstone_objects", None)
            if not callable(writer):
                raise ValueError("目标插件不支持 tombstone_objects 墓碑能力")
            await writer(records)
            return
        # delete_mode == "block": keep the target untouched. The records are
        # still checkpointed so the batch never re-enters this sink.

    @staticmethod
    async def _write_relation_deletes(
        sink: TargetSink,
        records: list[dict[str, Any]],
    ) -> None:
        """按冻结的旧边身份删除，能力缺失时保留检查点并阻断。"""
        writer = getattr(sink, "delete_relations", None)
        if not callable(writer):
            raise ValueError("目标插件不支持 delete_relations，无法安全替换旧关系")
        await writer(records)

    async def _flush_object_changes(
        self,
        *,
        run_id: str,
        sink: TargetSink,
        delete_mode: str = "block",
        receipt_callback=None,
        begin_callback=None,
    ) -> int:
        """微批流式直写：把 staging 中新增/变更的 ready 对象按批写目标。

        与 `_write_objects` 的区别：只在 source_batch staging 后调用，读的是
        `updated_at` 水位增量（见 `PipelineStageRepository.iter_object_changes`），
        因此不会把还没被后续源批次合并过的对象漏掉或重复写。
        """

        target_key = str(sink.target_key)
        checkpoint = self.repository.get_sink_checkpoint(
            run_id=run_id,
            target_key=target_key,
            record_kind="objects_delta",
        )
        after_values = _checkpoint_values((checkpoint or {}).get("last_key"))
        after_key = (
            (after_values[0], after_values[1], after_values[2])
            if after_values and len(after_values) >= 3
            else None
        )
        records = self.repository.iter_object_changes(
            run_id=run_id,
            batch_size=self.sink_batch_size,
            after_key=after_key,
        )
        total = 0
        failed_by_class: dict[str, int] = {}
        for batch in _batches(records, self.sink_batch_size, group="class_name"):
            if begin_callback is not None:
                await begin_callback("object", batch[0]["class_name"], len(batch))
            active = [
                record
                for record in batch
                if str(record.get("row_state") or "active").strip().lower() != "deleted"
            ]
            failed_tables = set(getattr(sink, "failed_tables", set()) or set())
            if failed_tables:
                active = [
                    record
                    for record in active
                    if str(record.get("class_name") or "") not in failed_tables
                    and str(record.get("from_class") or "") not in failed_tables
                    and str(record.get("to_class") or "") not in failed_tables
                    and str(record.get("table_name") or "") not in failed_tables
                ]
            deleted = [
                record
                for record in batch
                if str(record.get("row_state") or "active").strip().lower() == "deleted"
            ]
            skipped = len(batch) - len(active) - len(deleted)
            failed_ids = set()
            if receipt_callback and (skipped or (deleted and delete_mode == "block")):
                submitted = {item["object_id"] for item in active}
                if delete_mode != "block":
                    submitted.update(item["object_id"] for item in deleted)
                failed_ids.update(item["object_id"] for item in batch if item["object_id"] not in submitted)
            if active:
                skipped += await self._write_with_row_fallback(
                    run_id=run_id,
                    sink=sink,
                    writer=sink.write_objects,
                    records=active,
                    record_kind="object",
                    failed_by_class=failed_by_class,
                    failed_ids=failed_ids,
                )
            if deleted:
                await self._write_object_deletes(sink, deleted, delete_mode)
                if delete_mode == "block":
                    skipped += len(deleted)
            last = batch[-1]
            self.repository.advance_sink_checkpoint(
                run_id=run_id,
                target_key=target_key,
                record_kind="objects_delta",
                last_key=(
                    str(last.get("updated_at") or ""),
                    str(last["class_name"]),
                    str(last["object_id"]),
                ),
                processed_rows=len(batch),
                succeeded_rows=len(batch) - skipped,
                failed_rows=skipped,
            )
            if receipt_callback:
                await receipt_callback("object", batch, failed_ids, streaming=True)
            total += len(batch) - skipped
        return total

    async def _delete_staged_relations(self, *, run_id: str, sink: TargetSink) -> bool:
        # 独立持久检查点保证所有旧边删除先于新增。新增中断后重试不能再次删除旧边，
        # 因为同一 owner 的新外键可能已经提交。
        target_key = str(sink.target_key)
        checkpoint = self.repository.get_sink_checkpoint(
            run_id=run_id, target_key=target_key, record_kind="relation_deletes",
        )
        has_deletes = bool((checkpoint or {}).get("succeeded_rows"))
        if (checkpoint or {}).get("status") == "completed":
            return has_deletes
        after_key = _checkpoint_key((checkpoint or {}).get("last_key"))
        reader = getattr(self.repository, "iter_relation_deletes", None)
        if not callable(reader):
            return False  # 非持久化导出没有旧边删除契约。
        records = reader(run_id=run_id, batch_size=self.sink_batch_size, after_key=after_key)
        for batch in _batches(records, self.sink_batch_size):
            await self._write_relation_deletes(sink, batch)
            has_deletes = True
            last = batch[-1]
            after_key = (str(last["relationship_key"]), str(last["identity_hash"]))
            self.repository.advance_sink_checkpoint(
                run_id=run_id, target_key=target_key, record_kind="relation_deletes",
                last_key=after_key, processed_rows=len(batch),
            )
        self.repository.advance_sink_checkpoint(
            run_id=run_id, target_key=target_key, record_kind="relation_deletes",
            last_key=after_key, processed_rows=0, status="completed",
        )
        return has_deletes

    async def _write_and_record_relations(self, run_id, sink, records, baseline_destination):
        if baseline_destination:
            destination, namespace = baseline_destination
            try:
                self.repository.record_committed_relation_edges(
                    run_id=run_id, target_key=destination, namespace=namespace, records=records, pending=True,
                )
            except Exception as exc:
                error = RuntimeError('控制库无法记录关系写入意图，请重试同一批次')
                error.retryable = True
                raise error from exc
        await sink.write_relations(records)
        if baseline_destination:
            try:
                self.repository.record_committed_relation_edges(
                    run_id=run_id, target_key=destination, namespace=namespace, records=records,
                )
            except Exception as exc:
                # 目标已经提交。控制库错误不能当作目标坏行隔离，重试从同一检查点重放。
                error = RuntimeError('目标关系已提交，控制库记账失败，请重试同一批次')
                error.retryable = True
                error.target_write_progress = {
                    'partial_commit': True, 'uncheckpointed_relations_written': len(records),
                }
                raise error from exc


    async def _write_relations(
        self,
        *,
        run_id: str,
        sink: TargetSink,
        class_progress: list[dict[str, Any]],
        class_progress_callback: Callable[[list[dict[str, Any]]], Any] | None,
        receipt_callback: Callable[..., Any] | None = None,
        begin_callback=None,
        scope_name: str | None = None,
        omit_active_scopes: tuple[str, ...] = (),
        baseline_destination: tuple[str, str] | None = None,
    ) -> int:
        async def write_and_record(records):
            await self._write_and_record_relations(run_id, sink, records, baseline_destination)

        has_relation_deletes = scope_name is None and await self._delete_staged_relations(run_id=run_id, sink=sink)
        target_key = str(sink.target_key)
        cursor_kind = "relation" if scope_name is None else f"relation:{scope_name}"
        selection = ({"scope_name": scope_name} if scope_name is not None else
                     {"omit_active_scopes": omit_active_scopes} if omit_active_scopes else {})
        checkpoint = self.repository.get_sink_checkpoint(
            run_id=run_id,
            target_key=target_key,
            record_kind=cursor_kind,
        )
        total = int((checkpoint or {}).get("succeeded_rows") or 0)
        if scope_name is not None and (checkpoint or {}).get("status") == "completed":
            return total
        after_key = _checkpoint_key((checkpoint or {}).get("last_key"))
        if isinstance(self.repository, PipelineStageRepository) and self.stream_sealed_scopes:
            selection['exclude_confirmed_target'] = target_key
        records = self.repository.iter_relations(
            run_id=run_id,
            batch_size=self.sink_batch_size,
            after_key=after_key,
            **selection,
        )
        progress_by_class = {
            str(item["class_name"]): dict(item)
            for item in class_progress
            if item.get("class_type") == "relation"
        }
        processed_by_class = {name: 0 for name in progress_by_class}
        failed_by_class: dict[str, int] = {}
        for batch in _batches(records, self.sink_batch_size, group="relationship_key"):
            if begin_callback is not None:
                await begin_callback("relation", batch[0]["relationship_key"], len(batch))
            batch_started = time.perf_counter()
            active = [
                record
                for record in batch
                if str(record.get("row_state") or "active").strip().lower() != "deleted"
            ]
            failed_tables = set(getattr(sink, "failed_tables", set()) or set())
            if failed_tables:
                active = [
                    record
                    for record in active
                    if str(record.get("class_name") or "") not in failed_tables
                    and str(record.get("from_class") or "") not in failed_tables
                    and str(record.get("to_class") or "") not in failed_tables
                    and str(record.get("table_name") or "") not in failed_tables
                ]
            deleted = [
                record
                for record in batch
                if str(record.get("row_state") or "active").strip().lower() == "deleted"
            ]
            skipped = len(batch) - len(active) - len(deleted)
            prior_failures = failed_by_class.copy() if receipt_callback else {}
            filtered_failures = Counter()
            if receipt_callback and failed_tables:
                active_ids = {id(record) for record in active}
                deleted_ids = {id(record) for record in deleted}
                filtered_failures.update(str(record["relationship_key"]) for record in batch
                                         if id(record) not in active_ids and id(record) not in deleted_ids)
            if active:
                if has_relation_deletes:
                    # 删除已提交后的新增失败不能作为坏行跳过；保留当前检查点供重试。
                    await write_and_record(active)
                else:
                    skipped += await self._write_with_row_fallback(
                        run_id=run_id,
                        sink=sink,
                        writer=write_and_record,
                        records=active,
                        record_kind="relation",
                        failed_by_class=failed_by_class,
                    )
            last = batch[-1]
            self.repository.advance_sink_checkpoint(
                run_id=run_id,
                target_key=target_key,
                record_kind=cursor_kind,
                last_key=(str(last["relationship_key"]), str(last["identity_hash"])),
                processed_rows=len(batch),
                succeeded_rows=len(batch) - skipped,
                failed_rows=skipped,
            )
            total += len(batch) - skipped
            if receipt_callback is not None:
                filtered_failures.update(Counter(failed_by_class) - Counter(prior_failures))
                await receipt_callback("relation", batch, filtered_failures)
            observability_logger.info(
                "target_batch_metrics kind=relation run_id=%s rows=%s total=%s seconds=%.3f",
                run_id,
                len(batch),
                total,
                time.perf_counter() - batch_started,
            )
            changed: list[dict[str, Any]] = []
            for record in batch:
                name = str(record.get("relationship_key") or "")
                if name in processed_by_class:
                    processed_by_class[name] += 1
            for name in {str(record["relationship_key"]) for record in batch if str(record["relationship_key"]) in processed_by_class}:
                processed = processed_by_class[name]
                if processed <= 0:
                    continue
                item = progress_by_class[name]
                changed.append({
                    **item,
                    "processed_rows": processed,
                    "failed_rows": failed_by_class.get(name, 0),
                    "status": "completed" if processed >= int(item["total_rows"]) else "running",
                })
            await self._emit_class_progress(class_progress_callback, changed)
        self.repository.advance_sink_checkpoint(
            run_id=run_id,
            target_key=target_key,
            record_kind=cursor_kind,
            last_key=_checkpoint_key(
                (self.repository.get_sink_checkpoint(
                    run_id=run_id,
                    target_key=target_key,
                    record_kind=cursor_kind,
                ) or {}).get("last_key")
            ),
            processed_rows=0,
            status="completed",
        )
        await self._emit_class_progress(
            class_progress_callback,
            [
                {
                    **item,
                    "processed_rows": int(item.get("total_rows") or 0),
                    "failed_rows": failed_by_class.get(name, 0),
                    "status": "completed",
                }
                for name, item in progress_by_class.items()
                if int(item.get("total_rows") or 0) > 0
                and processed_by_class.get(name, 0) >= int(item.get("total_rows") or 0)
            ],
        )
        return total


__all__ = [
    "PipelineOrchestrator",
    "PipelineQualityBlocked",
    "PipelineResourceLimitExceeded",
    "PipelineScopeContractError",
]







