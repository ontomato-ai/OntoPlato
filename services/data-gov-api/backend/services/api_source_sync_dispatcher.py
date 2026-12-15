"""Scheduled API source dispatch contracts and database dispatcher."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, Mapping

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import DataSource, OntologyReleaseCandidate
from app.models.api_source_sync import (
    ApiSourceCheckpoint,
    ApiSourceResourceBinding,
    ApiSourceSyncDispatch,
    ApiSourceSyncPolicy,
)
from app.time_utils import utc_now
from services.api_source_sync_service import (
    bind_dispatch_plan_checksum,
    calculate_next_run,
)
from services.api_source_control_service import ApiSourceControlService, binding_certification_stale_reason
from services.data_sync_plugin_client import (
    DataSyncPluginClient,
    DataSyncPluginError,
    data_sync_plugin_client,
)


def _as_utc(value: datetime | str) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    else:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _iso_z(value: datetime) -> str:
    return value.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def dispatch_key(policy_id: int, scheduled_for: datetime) -> str:
    stamp = _as_utc(scheduled_for).strftime("%Y%m%dT%H%M%SZ")
    return f"api-policy-{int(policy_id)}-{stamp}"


def build_dispatch_window(
    *,
    scheduled_for: datetime,
    committed_cursor: Mapping[str, Any],
    overlap_seconds: int,
    safety_delay_seconds: int,
) -> dict[str, Any]:
    upper = _as_utc(scheduled_for) - timedelta(seconds=max(0, int(safety_delay_seconds)))
    cursor = dict(committed_cursor or {})
    raw_lower = cursor.get("updated_at")
    if raw_lower:
        lower = _as_utc(str(raw_lower)) - timedelta(seconds=max(0, int(overlap_seconds)))
    else:
        lower = None
    return {
        "lower_bound": _iso_z(lower) if lower else None,
        "upper_bound": _iso_z(upper),
        "committed_cursor": cursor,
    }


def build_release_payload(
    *,
    policy_id: int,
    policy_name: str,
    binding_id: int,
    resource_id: str | None = None,
    bindings: list[Mapping[str, Any]] | None = None,
    checkpoint_version: int,
    scheduled_for: datetime,
    read_mode: str,
    window: Mapping[str, Any],
    target_ids: list[int],
    namespace_id: int | None,
    namespace_name: str | None = None,
    trigger_type: str = "api_manual",
    release_candidate_id: int | None = None,
    release_content_hash: str | None = None,
) -> dict[str, Any]:
    normalized_read_mode = str(read_mode or "incremental").strip().lower()
    normalized_bindings = [
        {
            "binding_id": int(item.get("binding_id") or item.get("id") or 0),
            "resource_id": str(item.get("resource_id") or item.get("remote_resource_id") or ""),
        }
        for item in (bindings or [])
        if int(item.get("binding_id") or item.get("id") or 0) > 0
    ]
    if not normalized_bindings:
        normalized_bindings = [{
            "binding_id": int(binding_id),
            "resource_id": str(resource_id or ""),
        }]
    binding_ids = [item["binding_id"] for item in normalized_bindings]
    resource_ids = [item["resource_id"] for item in normalized_bindings if item["resource_id"]]
    normalized_window = dict(window)
    if normalized_read_mode == "full":
        # 全量快照不依赖更新时间游标。否则派发契约会同时出现
        # read_mode=full 和上一次增量留下的 lower_bound，既误导界面，
        # 也让“无更新时间字段也能手动同步”看起来仍被增量条件拦住。
        normalized_window["lower_bound"] = None
    return {
        "name": f"{policy_name} {_iso_z(_as_utc(scheduled_for))}",
        "source_type": "data_sync",
        "scope_type": "full",
        "scope_config": {
            "api_source_dispatch_key": dispatch_key(policy_id, scheduled_for),
            "trigger_type": str(trigger_type or "api_manual"),
            # API 源手动/定时同步与 ONN 一键同步采用同一冲突策略：明确冲突对象
            # 跳过并留痕，不让少量脏数据把整批可用数据全部阻断。
            "identity_conflict_policy": "exclude_conflicting_objects",
            "api_source_sync": {
                "policy_id": int(policy_id),
                "resource_binding_id": int(binding_ids[0]),
                "resource_binding_ids": binding_ids,
                # 当前绑定对应的 API 资源表。data-sync 用它只选出真正由这张表
                # 物化的对象，避免同项目其它 API 表被一起纳入后读出 0 个对象。
                **({"resource_id": resource_ids[0]} if resource_ids else {}),
                **({"resource_ids": resource_ids} if resource_ids else {}),
                "resources": normalized_bindings,
                "checkpoint_version": int(checkpoint_version),
                "read_mode": normalized_read_mode,
                "trigger_type": str(trigger_type or "api_manual"),
                "window": normalized_window,
            },
            # 显式透传命名空间名，避免 publish_namespace 回退到本体命名空间
            # 而与批次目标命名空间不一致（publish_namespace_mismatch）。
            **({"namespace": str(namespace_name)} if namespace_name else {}),
            "release_candidate_id": int(release_candidate_id) if release_candidate_id is not None else None,
            "release_content_hash": str(release_content_hash or ""),
        },
        "target_ids": [int(value) for value in target_ids],
        "namespace_id": int(namespace_id) if namespace_id is not None else None,
    }


class ApiSourceSyncDispatcher:
    ACTIVE_RELEASE_STATUSES = frozenset({"draft", "pending", "queued", "running"})
    RECOVERABLE_DISPATCH_STATUSES = frozenset({"pending", "queued", "running"})
    LEASE_SECONDS = 300
    RETRY_DELAY_SECONDS = 60
    MAX_ATTEMPTS = 3

    def __init__(
        self,
        db: AsyncSession,
        *,
        plugin_client: DataSyncPluginClient = data_sync_plugin_client,
    ) -> None:
        self.db = db
        self.plugin_client = plugin_client

    async def dispatch_due(self, *, now: datetime | None = None, limit: int = 20) -> dict[str, int]:
        current = now or utc_now()
        bounded_limit = max(1, min(int(limit), 100))
        claimed = await self._claim_recoverable(current=current, limit=bounded_limit)
        # 真机缺陷（2026-10-10，项目 359 策略 6）：上一轮因源侧合同错误失败的派发已经**释放租约**
        # 且批次早已终态，但 `_claim_due` 的"在途派发"判定看到的仍是它 ⇒ 本轮到点的调度被
        # 误判为 coalesced（release_batch_id=None、不会真正派发），**一个调度槽被静默吞掉**。
        # 本次调用里已经被 `_claim_recoverable` 认领的派发就是"正在收口"的，必须从在途集合里排除。
        superseded_dispatch_ids = {int(item["dispatch_id"]) for item in claimed}
        remaining = bounded_limit - len(claimed)
        if remaining > 0:
            claimed.extend(await self._claim_due(
                current=current,
                limit=remaining,
                superseded_dispatch_ids=superseded_dispatch_ids,
            ))
        await self.db.commit()
        return await self._execute_claimed(claimed, current=current)

    async def _continue_initialization(self, item, current):
        dispatch = await self.db.scalar(select(ApiSourceSyncDispatch).where(
            ApiSourceSyncDispatch.id == int(item["dispatch_id"])).with_for_update())
        window = dict(dispatch.window or {})
        setup = window.get("initialization")
        if not setup or setup.get("applied"):
            return True
        project = int(dispatch.project_id)
        batch = await self.plugin_client.get_release_batch(project_id=project, batch_id=setup["batch_id"])
        status = batch.get("status")
        if status in {"failed", "cancelled", "paused"}:
            raise ValueError(f"目标初始化批次 #{setup['batch_id']} 已停止，请在批次详情查看原因。")
        if status != "completed":
            dispatch.lease_until = current + timedelta(seconds=self.RETRY_DELAY_SECONDS)
            # Polling a live child is not a failed dispatch attempt.
            dispatch.attempt_count = max(0, (dispatch.attempt_count or 1) - 1)
            await self.db.commit()
            return False
        key = setup["generation"] + ":" + setup["fingerprint"]
        if not any(a.get("artifact_type") == "identity_rebuild_completed" and a.get("artifact_key") == key
                   for a in batch.get("artifacts") or []):
            raise ValueError("初始化批次缺少此目标的完整对象和关系回执，请查看批次中的跳过项。")
        policy = await self.db.scalar(select(ApiSourceSyncPolicy).where(
            ApiSourceSyncPolicy.id == dispatch.policy_id, ApiSourceSyncPolicy.project_id == project).with_for_update())
        checkpoint = await self.db.scalar(select(ApiSourceCheckpoint).where(
            ApiSourceCheckpoint.policy_id == dispatch.policy_id).with_for_update())
        payload = dict(dispatch.release_payload)
        scope = dict(payload["scope_config"])
        api = dict(scope["api_source_sync"])
        if (not checkpoint or not policy or checkpoint.committed_version != api["checkpoint_version"]
            or policy.target_ids != payload["target_ids"] or policy.namespace_id != payload.get("namespace_id")):
            raise ValueError("初始化期间策略范围或游标已改变，请从当前策略重新派发。")
        _, locations, selected_namespace = await self._destination_window(policy, checkpoint, "full", scope["release_content_hash"])
        if (locations != scope.get("api_destination_fingerprints")
                or (selected_namespace and selected_namespace != scope.get("namespace"))):
            raise ValueError("初始化期间目标连接已改变，请重新派发。")
        destination = await self.plugin_client.get_rebuild_target_scope(
            project_id=project, target_id=setup["target_id"], candidate_id=scope["release_candidate_id"],
            namespace_id=setup.get("namespace_id"))
        if (destination.get("destination_fingerprint") != setup["fingerprint"]
                or destination.get("identity_generation") != setup["generation"]
                or destination.get("initialization_state") != "initialized"):
            raise ValueError("初始化回执与当前目标空间不一致，请重新检查目标。")
        ids = [setup["target_id"] if t == setup["source_target_id"] else t for t in payload["target_ids"]]
        if setup.get("namespace_id") and setup["namespace_id"] != policy.namespace_id and len(ids) != 1:
            raise ValueError("此派发有多个目标，M3 命名空间需为每个目标单独选择。")
        ns_id = setup.get("namespace_id") or policy.namespace_id
        await ApiSourceControlService(self.db).update_policy(project_id=project, policy_id=policy.id,
            values={"target_ids": ids, "namespace_id": ns_id})
        _, new_locations, _ = await self._destination_window(policy, checkpoint, "full", scope["release_content_hash"])
        if setup.get("publish_namespace"):
            scope["namespace"] = setup["publish_namespace"]
        api.update(checkpoint_version=checkpoint.committed_version, read_mode="full",
                   window={**api["window"], "lower_bound": None})
        scope.update(api_source_sync=api, api_destination_fingerprints=new_locations)
        payload.update(scope_config=scope, target_ids=ids, namespace_id=ns_id)
        dispatch.release_payload = item["payload"] = payload
        dispatch.window = {**window, "checkpoint_version": checkpoint.committed_version,
            "lower_bound": None, "initialization": {**setup, "applied": True}, "target_issue": None}
        dispatch.error_message = None
        await self.db.commit()
        return True

    async def _execute_claimed(
        self,
        claimed: list[dict[str, Any]],
        *,
        current: datetime,
    ) -> dict[str, int]:
        counts = {"claimed": len(claimed), "dispatched": 0, "coalesced": 0, "failed": 0, "finalized": 0}
        for item in claimed:
            dispatch_id = int(item["dispatch_id"])
            if item["coalesced"]:
                counts["coalesced"] += 1
                continue
            try:
                batch_id = item.get("release_batch_id")
                if batch_id is None and not self._dispatch_has_fixed_release(item.get("payload")):
                    raise DataSyncPluginError(
                        "旧派发缺少固定的已发布本体版本，未自动漂移；请从同步策略点‘立即同步一次’创建新派发恢复。",
                        status_code=409,
                        code="dispatch_release_version_unbound",
                        retryable=False,
                    )
                if batch_id is None:
                    if item.get("initialization") and not await self._continue_initialization(item, current):
                        continue
                    try:
                        created = await self.plugin_client.create_release_batch(
                            project_id=int(item["project_id"]), payload=dict(item["payload"]))
                    except DataSyncPluginError as error:
                        scope = dict(item["payload"].get("scope_config") or {})
                        api = dict(scope.get("api_source_sync") or {})
                        if error.code != "destination_scope_full_required" or api.get("read_mode") != "incremental":
                            raise
                        api.update(read_mode="full", window={**(api.get("window") or {}), "lower_bound": None})
                        scope["api_source_sync"] = api
                        item["payload"] = {**item["payload"], "scope_config": scope}
                        dispatch = await self.db.get(ApiSourceSyncDispatch, dispatch_id)
                        dispatch.release_payload = item["payload"]
                        dispatch.window = {**(dispatch.window or {}), "lower_bound": None, "read_mode": "full"}
                        await self.db.commit()
                        created = await self.plugin_client.create_release_batch(
                            project_id=int(item["project_id"]), payload=item["payload"])
                    batch_id = int(created["id"])
                    dispatch = await self.db.get(ApiSourceSyncDispatch, dispatch_id)
                    if dispatch is None:
                        raise LookupError("API source dispatch disappeared before release creation")
                    dispatch.release_batch_id = batch_id
                    dispatch.status = "queued"
                    await self.db.commit()
                elif await self._finalize_terminal_release(
                    dispatch_id=dispatch_id,
                    project_id=int(item["project_id"]),
                    batch_id=int(batch_id),
                    current=current,
                ):
                    counts["finalized"] += 1
                    continue
                started = await self.plugin_client.run_release_batch(
                    project_id=int(item["project_id"]),
                    batch_id=int(batch_id),
                )
                dispatch = await self.db.get(ApiSourceSyncDispatch, dispatch_id)
                if dispatch is not None:
                    await self.db.refresh(dispatch, attribute_names=["release_payload"])
                    payload, _bound = bind_dispatch_plan_checksum(
                        dispatch.release_payload if isinstance(dispatch.release_payload, dict) else {},
                        supplied_checksum=str(started.get("plan_checksum") or ""),
                        allow_initial_bind=True,
                    )
                    dispatch.release_payload = payload
                    dispatch.status = "running"
                    dispatch.lease_until = current + timedelta(seconds=self.LEASE_SECONDS)
                await self.db.commit()
                counts["dispatched"] += 1
            except Exception as exc:
                await self.db.rollback()
                dispatch = await self.db.get(ApiSourceSyncDispatch, dispatch_id)
                if dispatch is not None:
                    retryable = (
                        exc.retryable
                        if isinstance(exc, DataSyncPluginError)
                        else not isinstance(exc, (ValueError, LookupError))
                    )
                    exhausted = int(dispatch.attempt_count or 0) >= self.MAX_ATTEMPTS
                    dispatch.status = (
                        ("queued" if dispatch.release_batch_id is not None else "pending")
                        if retryable and not exhausted
                        else "failed"
                    )
                    dispatch.lease_until = (
                        current + timedelta(seconds=self.RETRY_DELAY_SECONDS)
                        if retryable and not exhausted
                        else None
                    )
                    dispatch.error_message = str(exc)[:2000]
                    if isinstance(exc, DataSyncPluginError) and exc.detail:
                        dispatch.window = {**(dispatch.window or {}), "target_issue": {"code": exc.code, **exc.detail}}
                await self.db.commit()
                counts["failed"] += 1
        return counts

    @staticmethod
    def _dispatch_has_fixed_release(payload: Any) -> bool:
        scope = payload.get("scope_config") if isinstance(payload, dict) else None
        if not isinstance(scope, dict):
            return False
        candidate_id = scope.get("release_candidate_id")
        release_hash = str(scope.get("release_content_hash") or "").strip()
        return bool(candidate_id and release_hash)

    async def _resolve_policy_release(self, *, project_id: int, policy: ApiSourceSyncPolicy) -> tuple[int, str]:
        candidate_id = int(policy.mapping_release_candidate_id or 0)
        if candidate_id:
            candidate = await self.db.scalar(select(OntologyReleaseCandidate).where(
                OntologyReleaseCandidate.id == candidate_id,
                OntologyReleaseCandidate.project_id == int(project_id),
            ))
            if candidate is None or str(candidate.status or "").lower() not in {"published", "superseded"} or not candidate.published_at:
                raise ValueError("策略指定的本体候选不存在、未曾发布或不属于当前项目；请更新策略版本后重试。")
        else:
            candidate = await self.db.scalar(
                select(OntologyReleaseCandidate)
                .where(
                    OntologyReleaseCandidate.project_id == int(project_id),
                    OntologyReleaseCandidate.status == "published",
                    OntologyReleaseCandidate.published_at.is_not(None),
                )
                .order_by(OntologyReleaseCandidate.published_at.desc(), OntologyReleaseCandidate.id.desc())
                .limit(1)
            )
        if candidate is None:
            raise ValueError("当前项目没有曾正式发布的本体版本，不能创建 API 同步派发。")
        release_hash = str(candidate.release_content_hash or "").strip()
        if not release_hash:
            raise ValueError("所选已发布本体版本缺少 release_content_hash，拒绝创建未绑定版本的同步派发。")
        return int(candidate.id), release_hash

    async def _destination_window(self, policy, checkpoint, read_mode, release_hash):
        """Only a receipt for the same target locations and mapping can seed an API window."""
        current = await self.plugin_client.list_targets(project_id=int(policy.project_id), include_namespace=True,
                                                       namespace_id=policy.namespace_id)
        namespace = current.get("selected_namespace") or {}
        namespace_name = namespace.get("name")
        ids = {int(value) for value in policy.target_ids or []}
        locations = {str(t["id"]): t.get("destination_fingerprint") for t in current.get("items", [])
                     if t.get("is_active", True) and int(t["id"]) in ids}
        if len(locations) != len(ids) or not all(locations.values()):
            raise ValueError("策略目标缺失或无法确认实际位置，请核对同步目标。")
        if not checkpoint.committed_batch_id or not checkpoint.committed_cursor:
            return "full", locations, namespace_name
        if read_mode == "full":
            return read_mode, locations, namespace_name
        previous = await self.plugin_client.get_release_batch(project_id=int(policy.project_id),
                                                               batch_id=int(checkpoint.committed_batch_id))
        scope = previous.get("scope_config") or {}
        old = {str(t["id"]): t.get("destination_fingerprint") for t in previous.get("target_summary") or []}
        same = old == locations and previous.get("namespace_id") == namespace.get("id", policy.namespace_id)
        same = same and scope.get("namespace") == namespace_name
        same = same and scope.get("release_content_hash") == release_hash
        return (read_mode if same else "full"), locations, namespace_name

    async def dispatch_now(self, *, project_id: int, policy_id: int, row_limit: int | None = None) -> dict[str, Any]:
        """立即派发一次（用户点「立即同步一次」）。

        与定时调度共用同一套契约：生成**不可变 window**（无 checkpoint 时下界为空=全量），
        然后立即创建 ReleaseBatch 并执行。不修改 `next_run_at`，不影响后续 Cron。
        """
        current = utc_now()
        row = (await self.db.execute(
            select(ApiSourceSyncPolicy, ApiSourceCheckpoint)
            .join(ApiSourceCheckpoint, ApiSourceCheckpoint.policy_id == ApiSourceSyncPolicy.id)
            .where(
                ApiSourceSyncPolicy.id == int(policy_id),
                ApiSourceSyncPolicy.project_id == int(project_id),
            )
            .with_for_update(of=ApiSourceSyncPolicy)
        )).first()
        if row is None:
            raise LookupError("API source sync policy was not found")
        policy, checkpoint = row
        binding_ids = [
            int(value)
            for value in (policy.resource_binding_ids or [policy.resource_binding_id])
            if value is not None
        ]
        bindings = (await self.db.execute(
            select(ApiSourceResourceBinding).where(
                ApiSourceResourceBinding.id.in_(binding_ids),
                ApiSourceResourceBinding.project_id == int(project_id),
            )
        )).scalars().all()
        if len(bindings) != len(binding_ids):
            raise ValueError("同步策略包含已删除或不可用的 API 表，请编辑策略后重试")
        if row_limit is not None:
            if type(row_limit) is not int or not 1 <= row_limit <= 10_000 or len(bindings) != 1:
                raise ValueError("限量试同步仅支持单张 API 表，行数须为 1–10000 的整数")
            active = await self.db.scalar(select(ApiSourceSyncDispatch.id).where(
                ApiSourceSyncDispatch.policy_id == policy.id,
                ApiSourceSyncDispatch.status.in_(self.RECOVERABLE_DISPATCH_STATUSES),
            ).limit(1))
            if active:
                raise ValueError("该策略已有同步任务进行中，请等任务结束后再限量试同步")
        bindings.sort(key=lambda item: binding_ids.index(int(item.id)))
        datasources = (await self.db.execute(
            select(DataSource).where(DataSource.id.in_({int(item.datasource_id) for item in bindings}))
        )).scalars().all()
        datasource_by_id = {int(item.id): item for item in datasources}
        stale_reasons: list[str] = []
        for binding in bindings:
            datasource = datasource_by_id.get(int(binding.datasource_id))
            if datasource is None:
                stale_reasons.append(f"{binding.resource_name}:数据源不存在")
                continue
            stale_reason = await binding_certification_stale_reason(
                self.db,
                datasource=datasource,
                binding=binding,
            )
            if stale_reason:
                stale_reasons.append(f"{binding.resource_name}:{stale_reason}")
        # 2026-10-24（用户真机）：认证只约束「定时增量」；手动「立即同步一次」应该能完成**首次全量**。
        # 明道等接口没有 updated_at/稳定排序 → 增量认证必然失败，如果这里也拒绝，
        # 用户就永远无法做第一次同步。这里未认证时强制 read_mode=full（窗口下界为空，全量读）。
        read_mode = str(policy.read_mode or "incremental")
        if stale_reasons:
            read_mode = "full"
        scheduled_for = current.replace(microsecond=0)
        window = build_dispatch_window(
            scheduled_for=scheduled_for,
            committed_cursor=dict(checkpoint.committed_cursor or {}),
            overlap_seconds=policy.overlap_seconds,
            safety_delay_seconds=policy.safety_delay_seconds,
        )
        release_candidate_id, release_content_hash = await self._resolve_policy_release(
            project_id=int(project_id), policy=policy,
        )
        read_mode, locations, namespace_name = await self._destination_window(policy, checkpoint, read_mode, release_content_hash)
        payload = build_release_payload(
            policy_id=policy.id,
            policy_name=policy.name,
            binding_id=int(bindings[0].id),
            resource_id=bindings[0].remote_resource_id,
            bindings=[
                {"binding_id": item.id, "resource_id": item.remote_resource_id}
                for item in bindings
            ],
            checkpoint_version=checkpoint.committed_version,
            scheduled_for=scheduled_for,
            read_mode=read_mode,
            window=window,
            target_ids=list(policy.target_ids or []),
            namespace_id=policy.namespace_id,
            namespace_name=namespace_name,
            trigger_type="api_manual",
            release_candidate_id=release_candidate_id,
            release_content_hash=release_content_hash,
        )
        payload["scope_config"]["api_destination_fingerprints"] = locations
        if row_limit is not None:
            # 样本从当前资源开头读，不消费正式增量水位。
            payload['name'] = f"{payload['name']} · 限量试同步（最多 {row_limit} 行）"
            payload['scope_config']['api_source_sync'].update(
                row_limit=row_limit, read_mode='full',
                window={**window, 'lower_bound': None, 'committed_cursor': {}},
            )
            window = payload['scope_config']['api_source_sync']['window']
        dispatch = ApiSourceSyncDispatch(
            project_id=policy.project_id,
            policy_id=policy.id,
            scheduled_for=scheduled_for,
            status="pending",
            release_batch_id=None,
            window={
                **window,
                "checkpoint_version": int(checkpoint.committed_version),
                "resource_binding_id": int(bindings[0].id),
                "resource_binding_ids": binding_ids,
                "dispatch_key": dispatch_key(policy.id, scheduled_for),
            },
            release_payload=payload,
            attempt_count=1,
            lease_until=current + timedelta(seconds=self.LEASE_SECONDS),
        )
        self.db.add(dispatch)
        await self.db.flush()
        await self.db.commit()
        counts = await self._execute_claimed(
            [{
                "dispatch_id": dispatch.id,
                "project_id": policy.project_id,
                "payload": payload,
                "release_batch_id": None,
                "coalesced": False,
            }],
            current=current,
        )
        refreshed = await self.db.get(ApiSourceSyncDispatch, dispatch.id)
        return {
            "dispatch_id": int(dispatch.id),
            "release_batch_id": int(refreshed.release_batch_id) if refreshed and refreshed.release_batch_id else None,
            "status": str(refreshed.status if refreshed else "pending"),
            "error_message": str(refreshed.error_message or "") if refreshed else "",
            "counts": counts,
            **({'row_limit': row_limit} if row_limit is not None else {}),
        }

    async def _finalize_terminal_release(
        self,
        *,
        dispatch_id: int,
        project_id: int,
        batch_id: int,
        current: datetime,
    ) -> bool:
        """回读发布批次终态并收口该派发；返回 True 表示已收口、本次不再重跑。

        真机缺陷（2026-09-20，项目 33 批次 70）：ack 丢失后 `_claim_recoverable` 会**永久**重试
        （`api_source_sync_dispatches.attempt_count` 实测 3919），而每次重跑都把 data-sync 侧已失败的
        批次重新置成 `running(5%)` 并清空错误 → 表现就是"批次挂在 running 18 天"。
        这里先回读批次状态：`completed` → 派发收口为 completed（ack 丢了）；`failed`/`cancelled`
        → 收口为 failed 并保留批次错误，不再重试（下一个调度周期会按策略生成新批次）。
        """

        try:
            batch = await self.plugin_client.get_release_batch(
                project_id=int(project_id), batch_id=int(batch_id)
            )
        except Exception:
            # 回读失败不改变原有行为：交给下面的 run/异常分支处理。
            return False
        status = str((batch or {}).get("status") or "").strip().lower()
        if status not in {"completed", "failed", "cancelled"}:
            return False
        dispatch = await self.db.get(ApiSourceSyncDispatch, int(dispatch_id))
        if dispatch is None:
            return False
        dispatch.status = status
        dispatch.lease_until = None
        dispatch.error_message = (
            None
            if status == "completed"
            else f"release batch {batch_id} {status}: {str((batch or {}).get('error_message') or '')[:500]}"
        )
        await self.db.commit()
        return True

    async def _claim_recoverable(self, *, current: datetime, limit: int) -> list[dict[str, Any]]:
        rows = (await self.db.execute(
            select(ApiSourceSyncDispatch)
            .where(
                ApiSourceSyncDispatch.status.in_(self.RECOVERABLE_DISPATCH_STATUSES),
                ApiSourceSyncDispatch.lease_until.is_not(None),
                ApiSourceSyncDispatch.lease_until <= current,
            )
            .order_by(ApiSourceSyncDispatch.lease_until, ApiSourceSyncDispatch.id)
            .limit(max(1, min(int(limit), 100)))
            .with_for_update(skip_locked=True)
        )).scalars().all()
        claimed: list[dict[str, Any]] = []
        for dispatch in rows:
            payload = dict(dispatch.release_payload or {})
            if not payload:
                dispatch.status = "failed"
                dispatch.lease_until = None
                dispatch.error_message = "API source dispatch is missing its persisted release payload"
                continue
            if not self._dispatch_has_fixed_release(payload):
                dispatch.status = "failed"
                dispatch.lease_until = None
                dispatch.error_message = (
                    "旧派发缺少固定的已发布本体版本，未自动漂移；请从同步策略点‘立即同步一次’创建新派发恢复。"
                )
                continue
            if int(dispatch.attempt_count or 0) >= self.MAX_ATTEMPTS:
                dispatch.status = "failed"
                dispatch.lease_until = None
                dispatch.error_message = dispatch.error_message or "API source dispatch retry limit reached"
                continue
            dispatch.attempt_count = int(dispatch.attempt_count or 0) + 1
            dispatch.lease_until = current + timedelta(seconds=self.LEASE_SECONDS)
            claimed.append({
                "dispatch_id": dispatch.id,
                "project_id": dispatch.project_id,
                "payload": payload,
                "initialization": (dispatch.window or {}).get("initialization"),
                "release_batch_id": dispatch.release_batch_id,
                "coalesced": False,
            })
        return claimed

    async def _claim_due(
        self,
        *,
        current: datetime,
        limit: int,
        superseded_dispatch_ids: set[int] | None = None,
    ) -> list[dict[str, Any]]:
        rows = (await self.db.execute(
            select(ApiSourceSyncPolicy, ApiSourceCheckpoint)
            .join(ApiSourceCheckpoint, ApiSourceCheckpoint.policy_id == ApiSourceSyncPolicy.id)
            .where(
                ApiSourceSyncPolicy.status == "enabled",
                ApiSourceSyncPolicy.next_run_at.is_not(None),
                ApiSourceSyncPolicy.next_run_at <= current,
            )
            .order_by(ApiSourceSyncPolicy.next_run_at, ApiSourceSyncPolicy.id)
            .limit(max(1, min(int(limit), 100)))
            .with_for_update(of=ApiSourceSyncPolicy, skip_locked=True)
        )).all()
        claimed: list[dict[str, Any]] = []
        for policy, checkpoint in rows:
            binding_ids = [
                int(value)
                for value in (policy.resource_binding_ids or [policy.resource_binding_id])
                if value is not None
            ]
            bindings = (await self.db.execute(
                select(ApiSourceResourceBinding).where(
                    ApiSourceResourceBinding.id.in_(binding_ids),
                    ApiSourceResourceBinding.project_id == int(policy.project_id),
                )
            )).scalars().all()
            if len(bindings) != len(binding_ids):
                policy.status = "blocked"
                policy.blocked_reason = "策略包含已删除或不可用的 API 表"
                continue
            bindings.sort(key=lambda item: binding_ids.index(int(item.id)))
            datasources = (await self.db.execute(
                select(DataSource).where(
                    DataSource.id.in_({int(item.datasource_id) for item in bindings})
                )
            )).scalars().all()
            datasource_by_id = {int(item.id): item for item in datasources}
            stale_reasons: list[str] = []
            for binding in bindings:
                datasource = datasource_by_id.get(int(binding.datasource_id))
                if datasource is None:
                    stale_reasons.append(f"{binding.resource_name}:数据源不存在")
                    continue
                stale_reason = await binding_certification_stale_reason(
                    self.db,
                    datasource=datasource,
                    binding=binding,
                )
                if stale_reason:
                    stale_reasons.append(f"{binding.resource_name}:{stale_reason}")
            if stale_reasons:
                policy.status = "blocked"
                policy.blocked_reason = "; ".join(stale_reasons)
                continue
            scheduled_for = policy.next_run_at
            existing = await self.db.scalar(select(ApiSourceSyncDispatch).where(
                ApiSourceSyncDispatch.policy_id == policy.id,
                ApiSourceSyncDispatch.scheduled_for == scheduled_for,
            ))
            if existing is not None:
                policy.next_run_at = calculate_next_run(
                    policy.cron_expression, policy.timezone, scheduled_for,
                )
                continue
            active_dispatch_query = select(ApiSourceSyncDispatch).where(
                ApiSourceSyncDispatch.policy_id == policy.id,
                ApiSourceSyncDispatch.status.in_(self.RECOVERABLE_DISPATCH_STATUSES),
            )
            if superseded_dispatch_ids:
                # 本轮正在收口的派发不算"在途"（见 dispatch_due 的说明）
                active_dispatch_query = active_dispatch_query.where(
                    ApiSourceSyncDispatch.id.notin_(superseded_dispatch_ids)
                )
            active_dispatch = await self.db.scalar(
                active_dispatch_query
                .order_by(ApiSourceSyncDispatch.id.desc())
                .limit(1)
            )
            window = build_dispatch_window(
                scheduled_for=scheduled_for,
                committed_cursor=dict(checkpoint.committed_cursor or {}),
                overlap_seconds=policy.overlap_seconds,
                safety_delay_seconds=policy.safety_delay_seconds,
            )
            try:
                release_candidate_id, release_content_hash = await self._resolve_policy_release(
                    project_id=int(policy.project_id), policy=policy,
                )
                read_mode, locations, namespace_name = await self._destination_window(
                    policy, checkpoint, policy.read_mode, release_content_hash)
            except (ValueError, DataSyncPluginError) as exc:
                # 该时点没有可执行发布版本时，不把同一无效调度点反复 claim。
                dispatch = ApiSourceSyncDispatch(
                    project_id=policy.project_id,
                    policy_id=policy.id,
                    scheduled_for=scheduled_for,
                    status="failed",
                    release_batch_id=None,
                    window={"dispatch_key": dispatch_key(policy.id, scheduled_for)},
                    release_payload={},
                    attempt_count=1,
                    lease_until=None,
                    error_message=str(exc)[:2000],
                )
                self.db.add(dispatch)
                await self.db.flush()
                policy.next_run_at = calculate_next_run(policy.cron_expression, policy.timezone, scheduled_for)
                continue
            payload = build_release_payload(
                policy_id=policy.id,
                policy_name=policy.name,
                binding_id=int(bindings[0].id),
                resource_id=bindings[0].remote_resource_id,
                bindings=[
                    {"binding_id": item.id, "resource_id": item.remote_resource_id}
                    for item in bindings
                ],
                checkpoint_version=checkpoint.committed_version,
                scheduled_for=scheduled_for,
                read_mode=read_mode,
                window=window,
                target_ids=list(policy.target_ids or []),
                namespace_id=policy.namespace_id,
                namespace_name=namespace_name,
                trigger_type="api_scheduled",
                release_candidate_id=release_candidate_id,
                release_content_hash=release_content_hash,
            )
            payload["scope_config"]["api_destination_fingerprints"] = locations
            dispatch = ApiSourceSyncDispatch(
                project_id=policy.project_id,
                policy_id=policy.id,
                scheduled_for=scheduled_for,
                status="coalesced" if active_dispatch is not None else "pending",
                release_batch_id=None,
                window={
                    **window,
                    "checkpoint_version": int(checkpoint.committed_version),
                    "resource_binding_id": int(bindings[0].id),
                    "resource_binding_ids": binding_ids,
                    "dispatch_key": dispatch_key(policy.id, scheduled_for),
                },
                release_payload=payload,
                attempt_count=0 if active_dispatch is not None else 1,
                lease_until=(
                    None
                    if active_dispatch is not None
                    else current + timedelta(seconds=self.LEASE_SECONDS)
                ),
            )
            self.db.add(dispatch)
            await self.db.flush()
            policy.next_run_at = calculate_next_run(
                policy.cron_expression, policy.timezone, scheduled_for,
            )
            claimed.append({
                "dispatch_id": dispatch.id,
                "project_id": policy.project_id,
                "payload": payload,
                "coalesced": active_dispatch is not None,
            })
        return claimed


__all__ = [
    "ApiSourceSyncDispatcher",
    "build_dispatch_window",
    "build_release_payload",
    "dispatch_key",
]
