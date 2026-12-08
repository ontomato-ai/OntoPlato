"""State machine and persistence boundary for source-change proposals."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Mapping

from services.source_change_impact_service import classify_change_impact
from services.source_change_lock import acquire_source_change_lock
from services.source_change_policy import decide_policy, resolve_policy
from services.source_schema_contract import stable_source_event_id


class ProposalStateError(ValueError):
    """A source-change proposal cannot advance under its current facts."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "proposal_state_error",
        details: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = str(code or "proposal_state_error")
        self.details = dict(details or {})


def _stale_proposal(message: str, **details: Any) -> ProposalStateError:
    return ProposalStateError(
        message,
        code="change_proposal_stale",
        details=details,
    )


def _column_name_from_value(value: Any) -> str:
    if isinstance(value, Mapping):
        return str(
            value.get("name")
            or value.get("column_name")
            or value.get("field_name")
            or ""
        ).strip()
    return str(value or "").strip()


def _column_value_mapping(value: Any, fallback_name: str) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    return {"name": _column_name_from_value(value) or str(fallback_name or "").strip()}


def _snapshot_table_for_rename(snapshot: Any, table_name: str, *, label: str) -> Mapping[str, Any]:
    if str(getattr(snapshot, "completeness", "") or "").strip().lower() != "complete":
        raise ProposalStateError(f"{label} Schema Revision 不完整，不能确认字段重命名")
    content = getattr(snapshot, "content", None)
    if not isinstance(content, Mapping):
        raise ProposalStateError(f"{label} Schema Revision 缺少可验证的结构内容")
    wanted = str(table_name or "").strip().casefold()
    matches = [
        table
        for table in content.get("tables") or []
        if isinstance(table, Mapping)
        and str(table.get("table_ref") or table.get("table_name") or "").strip().casefold() == wanted
    ]
    if len(matches) != 1:
        raise ProposalStateError(f"{label} Schema Revision 未找到唯一的来源表")
    return matches[0]


def _snapshot_columns_for_table(snapshot: Any, table_name: str, *, label: str) -> set[str]:
    table = _snapshot_table_for_rename(snapshot, table_name, label=label)
    return {
        str(column.get("name") or "").strip().casefold()
        for column in table.get("columns") or []
        if isinstance(column, Mapping) and str(column.get("name") or "").strip()
    }


def _snapshot_column_for_rename(
    snapshot: Any,
    table_name: str,
    column_name: str,
    *,
    label: str,
) -> Mapping[str, Any]:
    table = _snapshot_table_for_rename(snapshot, table_name, label=label)
    wanted = str(column_name or "").strip().casefold()
    matches = [
        column
        for column in table.get("columns") or []
        if isinstance(column, Mapping)
        and str(column.get("name") or "").strip().casefold() == wanted
    ]
    if len(matches) != 1:
        raise ProposalStateError(f"{label} Schema Revision 未找到唯一的字段结构")
    return matches[0]


def _rename_column_contract(column: Mapping[str, Any]) -> dict[str, Any]:
    """Fields that must remain equivalent for a pure rename binding."""

    keys = (
        "type",
        "normalized_type",
        "source_type",
        "nullable",
        "default",
        "length",
        "precision",
        "scale",
        "is_primary_key",
        "is_foreign_key",
    )
    return {key: column.get(key) for key in keys}


def validate_explicit_column_rename_binding(
    *,
    added_change: Any,
    removed_change: Any,
    before_snapshot: Any,
    after_snapshot: Any,
) -> dict[str, Any]:
    """Validate a user-declared rename without inferring identity from names.

    Connectors such as MySQL may not expose a stable column physical ID.  The
    only allowed bridge is an explicit user decision tied to one complete
    before/after schema pair.  The function deliberately validates facts, not
    similarity heuristics.
    """

    if str(getattr(added_change, "change_type", "")).lower() != "column_added":
        raise ProposalStateError("字段重命名绑定必须选择一个新增字段提案")
    if str(getattr(removed_change, "change_type", "")).lower() != "column_removed":
        raise ProposalStateError("字段重命名绑定必须选择一个删除字段提案")

    project_id = int(getattr(added_change, "project_id", 0) or 0)
    datasource_id = int(getattr(added_change, "data_source_id", 0) or 0)
    table_name = str(getattr(added_change, "table_name", "") or "").strip()
    if not project_id or not datasource_id or not table_name:
        raise ProposalStateError("字段重命名绑定缺少项目、数据源或表范围")
    if (
        int(getattr(removed_change, "project_id", 0) or 0) != project_id
        or int(getattr(removed_change, "data_source_id", 0) or 0) != datasource_id
        or str(getattr(removed_change, "table_name", "") or "").strip().casefold() != table_name.casefold()
    ):
        raise ProposalStateError("字段重命名绑定必须位于同一项目、数据源和表")

    before_id = int(getattr(added_change, "snapshot_before_id", 0) or 0)
    after_id = int(getattr(added_change, "snapshot_after_id", 0) or 0)
    if (
        not before_id
        or not after_id
        or int(getattr(removed_change, "snapshot_before_id", 0) or 0) != before_id
        or int(getattr(removed_change, "snapshot_after_id", 0) or 0) != after_id
        or int(getattr(before_snapshot, "id", 0) or 0) != before_id
        or int(getattr(after_snapshot, "id", 0) or 0) != after_id
    ):
        raise ProposalStateError("字段重命名绑定必须引用同一前后 Schema Revision")
    for snapshot, label in ((before_snapshot, "变更前"), (after_snapshot, "变更后")):
        snapshot_datasource_id = getattr(snapshot, "data_source_id", None)
        if snapshot_datasource_id not in (None, "", 0) and int(snapshot_datasource_id) != datasource_id:
            raise ProposalStateError(f"{label} Schema Revision 不属于当前数据源")

    old_column_name = str(getattr(removed_change, "column_name", "") or "").strip()
    new_column_name = str(getattr(added_change, "column_name", "") or "").strip()
    if not old_column_name or not new_column_name or old_column_name.casefold() == new_column_name.casefold():
        raise ProposalStateError("字段重命名绑定必须包含两个不同的字段名")

    before_columns = _snapshot_columns_for_table(before_snapshot, table_name, label="变更前")
    after_columns = _snapshot_columns_for_table(after_snapshot, table_name, label="变更后")
    old_key = old_column_name.casefold()
    new_key = new_column_name.casefold()
    if old_key not in before_columns or new_key in before_columns:
        raise ProposalStateError("变更前 Schema 不支持该字段重命名绑定")
    if new_key not in after_columns or old_key in after_columns:
        raise ProposalStateError("变更后 Schema 不支持该字段重命名绑定")
    old_column = _snapshot_column_for_rename(
        before_snapshot,
        table_name,
        old_column_name,
        label="变更前",
    )
    new_column = _snapshot_column_for_rename(
        after_snapshot,
        table_name,
        new_column_name,
        label="变更后",
    )
    if _rename_column_contract(old_column) != _rename_column_contract(new_column):
        raise ProposalStateError("字段重命名绑定不能同时掩盖其他列结构变化")

    before_fingerprint = str(getattr(added_change, "fingerprint_before", "") or "").strip()
    after_fingerprint = str(getattr(added_change, "fingerprint_after", "") or "").strip()
    for change in (removed_change,):
        if (
            str(getattr(change, "fingerprint_before", "") or "").strip() != before_fingerprint
            or str(getattr(change, "fingerprint_after", "") or "").strip() != after_fingerprint
        ):
            raise ProposalStateError("字段重命名绑定的 Schema fingerprint 不一致")
    if before_fingerprint and str(getattr(before_snapshot, "fingerprint", "") or "").strip() != before_fingerprint:
        raise ProposalStateError("变更前 Schema fingerprint 已过期")
    if after_fingerprint and str(getattr(after_snapshot, "fingerprint", "") or "").strip() != after_fingerprint:
        raise ProposalStateError("变更后 Schema fingerprint 已过期")

    return {
        "project_id": project_id,
        "datasource_id": datasource_id,
        "table_name": table_name,
        "old_column_name": old_column_name,
        "new_column_name": new_column_name,
        "added_change_id": int(getattr(added_change, "id", 0) or 0),
        "removed_change_id": int(getattr(removed_change, "id", 0) or 0),
        "snapshot_before_id": before_id,
        "snapshot_after_id": after_id,
        "fingerprint_before": before_fingerprint or None,
        "fingerprint_after": after_fingerprint or None,
    }


_TRANSITIONS = {
    ("detected", "classify"): "classified",
    ("classified", "approve"): "waiting_approval",
    ("classified", "auto_apply"): "auto_approved",
    ("classified", "reject"): "ignored",
    ("waiting_approval", "confirm"): "auto_approved",
    ("auto_approved", "apply"): "applying",
    ("applying", "success"): "applied",
    ("applying", "failure"): "failed",
    ("classified", "ignore"): "ignored",
    ("waiting_approval", "reject"): "ignored",
    ("blocked", "recheck"): "classified",
    ("failed", "recheck"): "classified",
    ("ignored", "reopen"): "classified",
    ("auto_approved", "reopen"): "classified",
}


def transition_proposal(status: str, action: str) -> str:
    key = (str(status or "").strip().lower(), str(action or "").strip().lower())
    if key not in _TRANSITIONS:
        raise ProposalStateError(f"提案状态 {key[0]} 不允许执行 {key[1]}")
    return _TRANSITIONS[key]


TERMINAL_PROPOSAL_STATUSES = frozenset({"applied", "ignored", "superseded"})
NON_RECLASSIFIABLE_PROPOSAL_STATUSES = TERMINAL_PROPOSAL_STATUSES | frozenset({
    "auto_approved",
    "applying",
})


def ensure_syncable_schema_change(status: str) -> bool:
    """Require an accepted/applied source fact before release planning."""
    normalized = str(status or "").strip().lower()
    if normalized != "applied":
        raise ProposalStateError("结构变更必须先确认并应用后才能生成增量同步批次")
    return True


class SourceChangeProposalService:
    def __init__(self, db):
        self.db = db

    def _record_transition_audit(
        self,
        change: Any,
        *,
        action: str,
        old_status: str,
        actor_id: int | None = None,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        """Stage an immutable status transition audit row in this transaction."""

        add = getattr(self.db, "add", None)
        if not callable(add):
            # Lightweight unit-test doubles and read-only adapters may not
            # expose an ORM ``add`` method; the state transition still uses
            # the same guarded state machine in those contexts.
            return
        from app.models import AuditLog

        new_value = {
            "status": str(getattr(change, "status", "") or ""),
            "action": str(action or "").strip().lower(),
        }
        if actor_id is not None:
            new_value["actor_id"] = int(actor_id)
        if details:
            new_value.update(dict(details))
        add(AuditLog(
            user_id=int(actor_id) if actor_id is not None else None,
            action=f"source_change.proposal.{str(action or '').strip().lower()}",
            module="data_access",
            resource_type="schema_change",
            resource_id=int(getattr(change, "id", 0) or 0) or None,
            old_value={"status": str(old_status or "")},
            new_value=new_value,
        ))

    async def classify(self, *, change: Any, policy: Mapping[str, Any] | None = None) -> dict[str, Any]:
        impact = classify_change_impact(change.change_type, change.compatibility_class)
        decision = decide_policy(
            policy,
            compatibility_class=change.compatibility_class or "unknown",
            impact_status=impact["impact_status"],
            complete=True,
        )
        return {"impact": impact, "decision": decision}

    async def _locked_change(self, *, project_id: int, change_id: int):
        """Return a proposal row after serializing its datasource lifecycle."""

        from sqlalchemy import select
        from app.models import SchemaChange

        candidate = await self.db.scalar(select(SchemaChange).where(
            SchemaChange.id == int(change_id),
            SchemaChange.project_id == int(project_id),
        ))
        if candidate is None:
            return None
        await acquire_source_change_lock(self.db, getattr(candidate, "data_source_id", None))
        return await self.db.scalar(select(SchemaChange).where(
            SchemaChange.id == int(change_id),
            SchemaChange.project_id == int(project_id),
        ).with_for_update())

    async def bind_explicit_column_rename(
        self,
        *,
        project_id: int,
        change_id: int,
        counterpart_change_id: int,
        actor_id: int,
        confirmation_reason: str = "",
        policy: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Convert a confirmed add/remove pair into one rename proposal.

        The source pair remains immutable audit evidence and is marked
        ``superseded``.  Mapping references are intentionally not rewritten;
        applying the resulting rename proposal only invalidates/reviews them.
        """

        from sqlalchemy import select
        from app.models import SchemaChange, SchemaSnapshot

        if int(change_id) == int(counterpart_change_id):
            raise ProposalStateError("字段重命名绑定需要选择不同的两个提案")
        selected_probe = await self.db.scalar(select(SchemaChange).where(
            SchemaChange.id == int(change_id),
            SchemaChange.project_id == int(project_id),
        ))
        if selected_probe is None:
            raise ProposalStateError("字段重命名绑定的变更提案不存在")
        counterpart_probe = await self.db.scalar(select(SchemaChange).where(
            SchemaChange.id == int(counterpart_change_id),
            SchemaChange.project_id == int(project_id),
        ))
        if counterpart_probe is None:
            raise ProposalStateError("字段重命名绑定的变更提案不存在")
        if int(getattr(selected_probe, "data_source_id", 0) or 0) != int(
            getattr(counterpart_probe, "data_source_id", 0) or 0
        ):
            raise ProposalStateError("字段重命名绑定必须位于同一数据源")
        await acquire_source_change_lock(self.db, getattr(selected_probe, "data_source_id", None))
        selected = await self.db.scalar(select(SchemaChange).where(
            SchemaChange.id == int(change_id),
            SchemaChange.project_id == int(project_id),
        ).with_for_update())
        counterpart = await self.db.scalar(select(SchemaChange).where(
            SchemaChange.id == int(counterpart_change_id),
            SchemaChange.project_id == int(project_id),
        ).with_for_update())
        if selected is None or counterpart is None:
            raise ProposalStateError("字段重命名绑定的变更提案不存在")
        if int(getattr(selected, "data_source_id", 0) or 0) != int(
            getattr(counterpart, "data_source_id", 0) or 0
        ):
            raise ProposalStateError("字段重命名绑定必须位于同一数据源")
        if str(selected.change_type or "").lower() == "column_added":
            added_change, removed_change = selected, counterpart
        elif str(selected.change_type or "").lower() == "column_removed":
            added_change, removed_change = counterpart, selected
        else:
            raise ProposalStateError("只能从新增字段或删除字段提案确认字段重命名")

        before_snapshot = await self.db.scalar(select(SchemaSnapshot).where(
            SchemaSnapshot.id == added_change.snapshot_before_id,
        ).with_for_update())
        after_snapshot = await self.db.scalar(select(SchemaSnapshot).where(
            SchemaSnapshot.id == added_change.snapshot_after_id,
        ).with_for_update())
        if before_snapshot is None or after_snapshot is None:
            raise ProposalStateError("字段重命名绑定缺少前后 Schema Revision")
        facts = validate_explicit_column_rename_binding(
            added_change=added_change,
            removed_change=removed_change,
            before_snapshot=before_snapshot,
            after_snapshot=after_snapshot,
        )
        binding_event_id = stable_source_event_id(
            datasource_id=facts["datasource_id"],
            resource_ref=(
                f"{facts['datasource_id']}:{facts['table_name']}:"
                f"{facts['old_column_name']}->{facts['new_column_name']}"
            ),
            operation="column_renamed:explicit_binding",
            before=str(facts["fingerprint_before"] or ""),
            after=str(facts["fingerprint_after"] or ""),
            source_position={
                "added_change_id": facts["added_change_id"],
                "removed_change_id": facts["removed_change_id"],
            },
        )
        existing = await self.db.scalar(select(SchemaChange).where(
            SchemaChange.idempotency_key == binding_event_id,
        ).with_for_update())
        if existing is not None:
            return {
                "change": existing,
                "impact": dict(existing.impact_payload or {}),
                "decision": None,
                "superseded_change_ids": [facts["added_change_id"], facts["removed_change_id"]],
                "created": False,
            }
        active_statuses = {"detected", "classified", "waiting_approval", "auto_approved", "applying", "blocked", "failed"}
        if (
            str(added_change.status or "").lower() not in active_statuses
            or str(removed_change.status or "").lower() not in active_statuses
        ):
            raise ProposalStateError("字段重命名绑定的原始提案已被处理，请重新探测")

        now = datetime.utcnow()
        binding_payload = {
            "added_change_id": facts["added_change_id"],
            "removed_change_id": facts["removed_change_id"],
            "old_column_name": facts["old_column_name"],
            "new_column_name": facts["new_column_name"],
            "bound_by": int(actor_id),
            "bound_at": now.isoformat(),
            "confirmation_reason": str(confirmation_reason or "").strip()[:1000],
        }
        rename_change = SchemaChange(
            project_id=int(project_id),
            data_source_id=facts["datasource_id"],
            source_name=added_change.source_name or removed_change.source_name,
            event_id=binding_event_id,
            idempotency_key=binding_event_id,
            change_type="column_renamed",
            table_name=facts["table_name"],
            column_name=facts["new_column_name"],
            description=(
                f"用户确认字段 '{facts['old_column_name']}' 重命名为 "
                f"'{facts['new_column_name']}'"
            ),
            old_value=_column_value_mapping(removed_change.old_value, facts["old_column_name"]),
            new_value=_column_value_mapping(added_change.new_value, facts["new_column_name"]),
            snapshot_before_id=facts["snapshot_before_id"],
            snapshot_after_id=facts["snapshot_after_id"],
            fingerprint_before=facts["fingerprint_before"],
            fingerprint_after=facts["fingerprint_after"],
            compatibility_class="conditional",
            impact_status="pending",
            policy_decision="pending",
            risk_level="medium",
            status="detected",
            ai_suggestion="保留旧字段映射并标记待复核；确认替代字段后重新生成可执行映射规则。",
            approval_payload={"rename_binding": binding_payload},
        )
        self.db.add(rename_change)
        await self.db.flush()
        from services.source_change_impact_service import SourceChangeImpactService

        impact = await SourceChangeImpactService(self.db).calculate(
            project_id=int(project_id),
            datasource_id=facts["datasource_id"],
            change_id=int(rename_change.id),
            change_type="column_renamed",
            table=facts["table_name"],
            field=facts["new_column_name"],
            old_value=rename_change.old_value,
            compatibility_class="conditional",
        )
        decision = decide_policy(
            policy,
            compatibility_class="conditional",
            impact_status=impact["impact_status"],
            complete=True,
        )
        rename_change.impact_payload = {**impact, "rename_binding": binding_payload}
        rename_change.impact_status = impact["impact_status"]
        rename_change.policy_revision = decision.policy_revision
        rename_change.policy_decision = decision.action
        if decision.action == "block":
            rename_change.status = "blocked"
        elif decision.action == "ignore":
            rename_change.status = "ignored"
        else:
            # The binding confirmation is the human review for this
            # conditional semantic assertion.  Applying remains explicit.
            rename_change.status = "auto_approved"
            rename_change.approval_payload = {
                **dict(rename_change.approval_payload or {}),
                "approved_by": int(actor_id),
                "approved_at": now.isoformat(),
            }
        self._record_transition_audit(
            rename_change,
            action="classify",
            old_status="detected",
            actor_id=actor_id,
            details={"policy_decision": decision.action, "rename_binding": binding_payload},
        )
        for original_change in (added_change, removed_change):
            original_status = str(getattr(original_change, "status", "") or "")
            original_change.status = "superseded"
            original_change.approval_payload = {
                **dict(original_change.approval_payload or {}),
                "superseded_by": int(rename_change.id),
                "superseded_at": now.isoformat(),
                "superseded_reason": "explicit_column_rename_binding",
            }
            original_change.impact_payload = {
                **dict(original_change.impact_payload or {}),
                "superseded_by": int(rename_change.id),
            }
            self._record_transition_audit(
                original_change,
                action="supersede",
                old_status=original_status,
                actor_id=actor_id,
                details={"superseded_by": int(rename_change.id)},
            )
        await self.db.commit()
        return {
            "change": rename_change,
            "impact": impact,
            "decision": decision,
            "superseded_change_ids": [facts["added_change_id"], facts["removed_change_id"]],
            "created": True,
        }

    @staticmethod
    def _validate_cas(
        change: Any,
        *,
        expected_snapshot_id: int | None = None,
        expected_fingerprint: str | None = None,
        expected_policy_revision: str | None = None,
        current_policy_revision: str | None = None,
        expected_scope_revision: int | str | None = None,
        current_scope_revision: int | str | None = None,
        observed_fingerprint: str | None = None,
    ) -> None:
        current_snapshot = int(getattr(change, "snapshot_after_id", 0) or 0)
        if expected_snapshot_id is not None and current_snapshot != int(expected_snapshot_id):
            raise _stale_proposal(
                "变更提案引用的 Schema Revision 已过期",
                expected_snapshot_id=int(expected_snapshot_id),
                actual_snapshot_id=current_snapshot,
            )

        expected_fp = str(expected_fingerprint or "").strip()
        if expected_fp:
            actual_source = (
                observed_fingerprint
                if observed_fingerprint is not None
                else getattr(change, "fingerprint_after", "")
            )
            actual_fp = str(actual_source or "").strip()
            if not actual_fp or actual_fp != expected_fp:
                raise _stale_proposal(
                    "变更提案引用的 Schema fingerprint 已过期",
                    expected_fingerprint=expected_fp,
                    actual_fingerprint=actual_fp or None,
                )

        expected_policy = str(expected_policy_revision or "").strip()
        bound_policy = str(getattr(change, "policy_revision", "") or "").strip()
        actual_policy = str(
            current_policy_revision
            if current_policy_revision is not None
            else bound_policy
        ).strip()
        if expected_policy and (
            not bound_policy or bound_policy != expected_policy or actual_policy != expected_policy
        ):
            raise _stale_proposal(
                "变更提案引用的数据源变更策略已过期",
                expected_policy_revision=expected_policy,
                bound_policy_revision=bound_policy or None,
                actual_policy_revision=actual_policy or None,
            )

        if expected_scope_revision is not None:
            expected_scope = str(expected_scope_revision).strip()
            impact_payload = getattr(change, "impact_payload", None)
            impact_payload = impact_payload if isinstance(impact_payload, Mapping) else {}
            bound_scope = impact_payload.get("scope_revision")
            actual_scope = (
                current_scope_revision
                if current_scope_revision is not None
                else bound_scope
            )
            if actual_scope is None or str(actual_scope).strip() != expected_scope:
                raise _stale_proposal(
                    "变更提案引用的本体建模范围已过期",
                    expected_scope_revision=expected_scope,
                    bound_scope_revision=bound_scope,
                    actual_scope_revision=actual_scope,
                )
            if bound_scope is not None and str(bound_scope).strip() != expected_scope:
                raise _stale_proposal(
                    "变更提案绑定的本体建模范围已过期",
                    expected_scope_revision=expected_scope,
                    bound_scope_revision=bound_scope,
                    actual_scope_revision=actual_scope,
                )

    async def transition(
        self,
        *,
        change: Any,
        action: str,
        actor_id: int | None = None,
        expected_snapshot_id: int | None = None,
        expected_fingerprint: str | None = None,
        expected_policy_revision: str | None = None,
        current_policy_revision: str | None = None,
        expected_scope_revision: int | str | None = None,
        current_scope_revision: int | str | None = None,
    ) -> Any:
        self._validate_cas(
            change,
            expected_snapshot_id=expected_snapshot_id,
            expected_fingerprint=expected_fingerprint,
            expected_policy_revision=expected_policy_revision,
            current_policy_revision=current_policy_revision,
            expected_scope_revision=expected_scope_revision,
            current_scope_revision=current_scope_revision,
        )
        next_status = transition_proposal(change.status, action)
        change.status = next_status
        if action in {"confirm", "auto_apply"}:
            change.approval_payload = {"approved_by": actor_id, "approved_at": datetime.utcnow().isoformat()}
        if action == "success":
            change.applied_at = datetime.utcnow()
        if action == "failure":
            change.failed_at = datetime.utcnow()
        await self.db.flush()
        return change

    async def preview_impact(
        self,
        *,
        project_id: int,
        change_id: int,
        policy: Mapping[str, Any] | None = None,
        commit: bool = True,
    ) -> dict[str, Any]:
        from services.source_change_impact_service import SourceChangeImpactService

        change = await self._locked_change(project_id=project_id, change_id=change_id)
        if change is None:
            raise ProposalStateError("变更提案不存在")
        if str(getattr(change, "status", "") or "").strip().lower() in NON_RECLASSIFIABLE_PROPOSAL_STATUSES:
            raise ProposalStateError(f"提案状态 {change.status} 不允许重新分析")
        old_status = str(getattr(change, "status", "") or "")
        impact = await SourceChangeImpactService(self.db).calculate(
            project_id=project_id,
            datasource_id=int(change.data_source_id or 0),
            change_id=change.id,
            change_type=change.change_type,
            table=change.table_name or "",
            field=change.column_name or "",
            old_value=getattr(change, "old_value", None),
            compatibility_class=getattr(change, "compatibility_class", None),
        )
        decision = decide_policy(
            policy,
            # impact 分析里已对「无依赖的破坏性变更」降级 compatibility_class，
            # 策略决策必须用降级后的值，否则无依赖的表删除仍被 breaking→block 阻断。
            compatibility_class=impact.get("compatibility_class") or change.compatibility_class or "unknown",
            impact_status=impact["impact_status"],
            complete=True,
        )
        change.impact_payload = impact
        change.impact_status = impact["impact_status"]
        change.policy_revision = decision.policy_revision
        change.policy_decision = decision.action
        # impact 分析里可能对「无依赖的破坏性变更」降级 compatibility_class，
        # 落库同步，否则 apply 里的 `change.compatibility_class == "breaking"`
        # 破坏性检查仍会误拒无依赖的表删除。
        if impact.get("compatibility_class"):
            change.compatibility_class = impact["compatibility_class"]
        if decision.action == "block":
            change.status = "blocked"
        elif decision.action == "auto_apply":
            # Auto-apply is still a persisted proposal state. The caller may
            # execute it immediately or a scheduler may pick it up; both
            # paths use the same CAS checks in ``apply``.
            change.status = "auto_approved"
        elif decision.action == "ignore":
            change.status = "ignored"
        else:
            change.status = "waiting_approval"
        if old_status != str(getattr(change, "status", "") or ""):
            self._record_transition_audit(
                change,
                action="classify",
                old_status=old_status,
                actor_id=None,
                details={"policy_decision": decision.action},
            )
        if commit:
            await self.db.commit()
        else:
            await self.db.flush()
        return {"change": change, "impact": impact, "decision": decision}

    async def approve(
        self,
        *,
        project_id: int,
        change_id: int,
        actor_id: int,
        expected_snapshot_id: int | None = None,
        expected_fingerprint: str | None = None,
        expected_policy_revision: str | None = None,
        current_policy_revision: str | None = None,
        expected_scope_revision: int | str | None = None,
        current_scope_revision: int | str | None = None,
    ) -> Any:
        from sqlalchemy import select
        from app.models import DataSource, SchemaChange

        change = await self._locked_change(project_id=project_id, change_id=change_id)
        if change is None:
            raise ProposalStateError("变更提案不存在")
        if str(change.policy_decision or "").lower() in {"block", "ignore"}:
            raise ProposalStateError("当前策略不允许确认该变更")
        self._validate_cas(
            change,
            expected_snapshot_id=expected_snapshot_id,
            expected_fingerprint=expected_fingerprint,
            expected_policy_revision=expected_policy_revision,
            current_policy_revision=current_policy_revision,
            expected_scope_revision=expected_scope_revision,
            current_scope_revision=current_scope_revision,
        )
        if expected_snapshot_id is not None:
            datasource = await self.db.scalar(select(DataSource).where(
                DataSource.id == change.data_source_id,
                DataSource.project_id == project_id,
            ))
            current_snapshot_id = getattr(datasource, "current_schema_snapshot_id", None)
            if current_snapshot_id is not None and int(current_snapshot_id) != int(expected_snapshot_id):
                raise _stale_proposal(
                    "数据源已有更新的 Schema Revision，请重新分析变更",
                    expected_snapshot_id=int(expected_snapshot_id),
                    actual_snapshot_id=int(current_snapshot_id),
                )
        if change.status not in {"classified", "waiting_approval"}:
            raise ProposalStateError(f"提案状态 {change.status} 不允许确认")
        old_status = str(change.status or "")
        change.status = "auto_approved"
        change.approval_payload = {"approved_by": int(actor_id), "approved_at": datetime.utcnow().isoformat()}
        self._record_transition_audit(
            change,
            action="confirm",
            old_status=old_status,
            actor_id=actor_id,
        )
        await self.db.commit()
        return change

    async def reject(
        self,
        *,
        project_id: int,
        change_id: int,
        actor_id: int,
        reason: str = "",
        commit: bool = True,
    ) -> Any:
        """Record a user rejection under the same datasource lock as scans."""

        change = await self._locked_change(project_id=project_id, change_id=change_id)
        if change is None:
            raise ProposalStateError("变更提案不存在")
        old_status = str(getattr(change, "status", "") or "")
        change.status = transition_proposal(change.status, "reject")
        change.approval_payload = {
            "rejected_by": int(actor_id),
            "rejected_at": datetime.utcnow().isoformat(),
            "reason": str(reason or "").strip()[:1000],
        }
        self._record_transition_audit(
            change,
            action="reject",
            old_status=old_status,
            actor_id=actor_id,
            details={"reason": str(reason or "").strip()[:1000]},
        )
        if commit:
            await self.db.commit()
        else:
            await self.db.flush()
        return change

    async def ignore(
        self,
        *,
        project_id: int,
        change_id: int,
        actor_id: int,
        reason: str = "",
        commit: bool = True,
    ) -> Any:
        """记录“用户确认忽略”：变更真实存在但确认不参与后续治理。

        与 reject（提案不真实）语义分离，状态同样落为 ignored，但审计动作与
        留痕字段不同，便于后续区分与恢复。
        """

        change = await self._locked_change(project_id=project_id, change_id=change_id)
        if change is None:
            raise ProposalStateError("变更提案不存在")
        old_status = str(getattr(change, "status", "") or "")
        change.status = transition_proposal(change.status, "ignore")
        change.approval_payload = {
            "ignored_by": int(actor_id),
            "ignored_at": datetime.utcnow().isoformat(),
            "reason": str(reason or "").strip()[:1000],
        }
        self._record_transition_audit(
            change,
            action="ignore",
            old_status=old_status,
            actor_id=actor_id,
            details={"reason": str(reason or "").strip()[:1000]},
        )
        if commit:
            await self.db.commit()
        else:
            await self.db.flush()
        return change

    async def reopen(
        self,
        *,
        project_id: int,
        change_id: int,
        actor_id: int,
        reason: str = "",
        commit: bool = True,
    ) -> Any:
        """把已忽略或已确认（尚未应用）的变更重新打开，回到待处理队列。

        已应用（applied）的变更已经改动治理视图，不能用重开回退，
        需要重新扫描或走新的变更提案。
        """

        change = await self._locked_change(project_id=project_id, change_id=change_id)
        if change is None:
            raise ProposalStateError("变更提案不存在")
        if str(getattr(change, "status", "") or "").strip().lower() not in {"ignored", "auto_approved"}:
            raise ProposalStateError("只有已忽略或已确认未应用的变更可以重新打开")
        old_status = str(getattr(change, "status", "") or "")
        change.status = transition_proposal(change.status, "reopen")
        change.approval_payload = {
            **({} if isinstance(getattr(change, "approval_payload", None), dict) else {}),
            "reopened_by": int(actor_id),
            "reopened_at": datetime.utcnow().isoformat(),
            "reopen_reason": str(reason or "").strip()[:1000],
        }
        self._record_transition_audit(
            change,
            action="reopen",
            old_status=old_status,
            actor_id=actor_id,
            details={"reason": str(reason or "").strip()[:1000]},
        )
        if commit:
            await self.db.commit()
        else:
            await self.db.flush()
        return change

    async def apply(
        self,
        *,
        project_id: int,
        change_id: int,
        actor_id: int,
        expected_snapshot_id: int | None = None,
        expected_fingerprint: str | None = None,
        expected_policy_revision: str | None = None,
        current_policy_revision: str | None = None,
        expected_scope_revision: int | str | None = None,
        current_scope_revision: int | str | None = None,
        commit: bool = True,
    ) -> Any:
        from sqlalchemy import select
        from app.models import DataSource, SchemaChange, SchemaSnapshot

        change = await self._locked_change(project_id=project_id, change_id=change_id)
        if change is None:
            raise ProposalStateError("变更提案不存在")
        if change.status != "auto_approved":
            raise ProposalStateError("变更提案必须先确认才能应用")
        self._validate_cas(
            change,
            expected_snapshot_id=expected_snapshot_id,
            expected_fingerprint=expected_fingerprint,
            expected_policy_revision=expected_policy_revision,
            current_policy_revision=current_policy_revision,
            expected_scope_revision=expected_scope_revision,
            current_scope_revision=current_scope_revision,
        )
        # 破坏性检查用 impact 分析降级后的 compatibility_class（无依赖的破坏性变更
        # 会降级为 non_breaking），而不是历史 change.compatibility_class，否则无依赖
        # 的表删除仍被 breaking 误拒、无法应用。
        _impact_check = dict(change.impact_payload or {})
        _effective_impact_status = str(_impact_check.get("impact_status") or change.impact_status or "")
        _effective_compatibility = str(_impact_check.get("compatibility_class") or change.compatibility_class or "")
        if _effective_impact_status == "blocking" or _effective_compatibility == "breaking":
            raise ProposalStateError("破坏性变更不能直接自动应用")
        snapshot = await self.db.scalar(select(SchemaSnapshot).where(SchemaSnapshot.id == change.snapshot_after_id).with_for_update())
        datasource = await self.db.scalar(select(DataSource).where(DataSource.id == change.data_source_id).with_for_update())
        if snapshot is None or datasource is None:
            raise ProposalStateError("变更提案缺少可应用的 Schema Revision")
        if expected_snapshot_id is not None:
            current_snapshot_id = getattr(datasource, "current_schema_snapshot_id", None)
            if current_snapshot_id is not None and int(current_snapshot_id) != int(expected_snapshot_id):
                raise _stale_proposal(
                    "数据源已有更新的 Schema Revision，请重新分析变更",
                    expected_snapshot_id=int(expected_snapshot_id),
                    actual_snapshot_id=int(current_snapshot_id),
                )
        self._validate_cas(
            change,
            expected_fingerprint=expected_fingerprint,
            observed_fingerprint=str(getattr(snapshot, "fingerprint", "") or ""),
        )
        old_status = str(change.status or "")
        change.status = "applying"
        self._record_transition_audit(
            change,
            action="apply",
            old_status=old_status,
            actor_id=actor_id,
        )
        await self.db.flush()
        impact = dict(change.impact_payload or {})
        from services.source_change_impact_service import SourceChangeImpactService
        await SourceChangeImpactService(self.db).apply(change=change, impact=impact)
        from sqlalchemy import select as sa_select
        from app.models import SchemaChange as SchemaChangeModel
        pending_for_snapshot = list((await self.db.execute(sa_select(SchemaChangeModel).where(
            SchemaChangeModel.project_id == int(project_id),
            SchemaChangeModel.snapshot_after_id == int(snapshot.id),
            SchemaChangeModel.id != int(change.id),
            SchemaChangeModel.status.not_in({"applied", "ignored", "superseded"}),
        ))).scalars().all())
        snapshot.status = "accepted" if not pending_for_snapshot else "observed"
        materialization: dict[str, Any] = {}
        # 破坏性检查用 impact 分析降级后的 compatibility_class（无依赖的破坏性变更
        # 会降级为 non_breaking），而不是历史 change.compatibility_class，否则无依赖
        # 的表删除仍被 breaking 误拒、无法物化 TableSchema。
        effective_compatibility = str(
            impact.get("compatibility_class") or change.compatibility_class or ""
        )
        if snapshot.status == "accepted" and change.impact_status != "blocking" and effective_compatibility != "breaking":
            from services.source_schema_materializer import materialize_accepted_snapshot

            materialization = await materialize_accepted_snapshot(
                self.db,
                datasource=datasource,
                snapshot=snapshot,
            )
            change.impact_payload = {
                **dict(change.impact_payload or {}),
                "materialization": materialization,
            }
        datasource.current_schema_snapshot_id = snapshot.id
        if snapshot.status == "accepted":
            datasource.accepted_schema_snapshot_id = snapshot.id
        change.status = "applied"
        change.applied_at = datetime.utcnow()
        change.approval_payload = {
            **dict(change.approval_payload or {}),
            "applied_by": int(actor_id),
            "applied_at": datetime.utcnow().isoformat(),
        }
        self._record_transition_audit(
            change,
            action="success",
            old_status="applying",
            actor_id=actor_id,
            details={"materialization": materialization},
        )
        if commit:
            await self.db.commit()
        else:
            await self.db.flush()
        return change


__all__ = [
    "ProposalStateError",
    "TERMINAL_PROPOSAL_STATUSES",
    "NON_RECLASSIFIABLE_PROPOSAL_STATUSES",
    "SourceChangeProposalService",
    "ensure_syncable_schema_change",
    "transition_proposal",
    "validate_explicit_column_rename_binding",
]
