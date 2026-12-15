"""Audit logging for rule engine evaluations.

Provides structured, immutable audit trails for every rule evaluation
through the RuleEngine, stored as TraceEvents.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy.ext.asyncio import AsyncSession

from app.log_config import get_logger
from app.models.ai_runtime import TraceEvent

logger = get_logger(__name__)


class RuleAuditLogger:
    """Governed audit logger for rule evaluations.

    Every call to RuleEngine.evaluate() or evaluate_rule() generates
    an audit trail including:
    - Which rules were evaluated
    - Whether each condition was met
    - What actions were triggered
    - Duration and outcome of each rule
    """

    EVENT_RULE_EVALUATION = "rule.evaluation"
    EVENT_RULE_BATCH = "rule.batch_evaluation"
    EVENT_RULE_ACTION = "rule.action"
    EVENT_RULE_BLOCK = "rule.block"

    async def record_evaluation(
        self,
        db: AsyncSession,
        *,
        rule_id: str,
        rule_name: str,
        rule_type: str,
        condition_met: bool,
        executed: bool,
        success: bool,
        action_result: Optional[Any] = None,
        error: Optional[str] = None,
        duration_ms: Optional[float] = None,
        context_summary: Optional[Dict[str, Any]] = None,
        conversation_id: Optional[str] = None,
        project_id: Optional[int] = None,
        session_id: Optional[str] = None,
        stage: Optional[str] = None,
        caller_user_id: Optional[int] = None,
    ) -> TraceEvent:
        """Record a single rule evaluation as an immutable trace event.

        Args:
            db: Active database session
            rule_id: Unique rule identifier
            rule_name: Human-readable rule name
            rule_type: Rule type (hard/soft/gate)
            condition_met: Whether the DSL condition evaluated to True
            executed: Whether the rule's action was actually triggered
            success: Whether the action completed successfully
            action_result: Optional result payload from the action
            error: Error message if the action failed
            duration_ms: Wall-clock evaluation time in ms
            context_summary: Compact representation of RuleContext
            conversation_id: Parent conversation ID
            project_id: Owning project ID
            session_id: Execution session ID
            stage: Pipeline stage
            caller_user_id: User who triggered the evaluation

        Returns:
            The persisted TraceEvent
        """
        event_type = self.EVENT_RULE_EVALUATION
        if not condition_met:
            # Rule did not fire
            pass
        elif not success:
            event_type = self.EVENT_RULE_BLOCK

        summary = (
            f"rule={rule_name} type={rule_type} "
            f"matched={condition_met} executed={executed} success={success}"
        )
        if error:
            summary += f" error={error[:80]}"

        event = TraceEvent(
            event_id=f"evt_{uuid.uuid4().hex[:16]}",
            event_type=event_type,
            project_id=project_id,
            conversation_id=conversation_id,
            session_id=session_id,
            stage=stage,
            entity_type="rule_evaluation",
            entity_id=rule_id,
            summary=summary,
            payload={
                "rule": {
                    "rule_id": rule_id,
                    "rule_name": rule_name,
                    "rule_type": rule_type,
                },
                "outcome": {
                    "condition_met": condition_met,
                    "executed": executed,
                    "success": success,
                    "error": error,
                },
                "action_result": self._safe_serialize(action_result),
                "context": context_summary or {},
                "caller": {"user_id": caller_user_id},
                "metrics": {
                    "duration_ms": duration_ms,
                    "recorded_at": datetime.now().isoformat(),
                },
            },
        )
        db.add(event)
        logger.debug(
            f"Rule audit recorded: {rule_name} matched={condition_met} success={success}"
        )
        return event

    async def record_batch_evaluation(
        self,
        db: AsyncSession,
        *,
        rule_results: List[Dict[str, Any]],
        total_rules: int,
        matched_rules: int,
        executed_rules: int,
        successful_rules: int,
        blocked_rules: int,
        total_duration_ms: Optional[float] = None,
        conversation_id: Optional[str] = None,
        project_id: Optional[int] = None,
        session_id: Optional[str] = None,
        stage: Optional[str] = None,
    ) -> TraceEvent:
        """Record a batch rule evaluation summary.

        This is the aggregate audit record for a full evaluate() call
        with multiple rules.

        Args:
            db: Active database session
            rule_results: Individual rule result summaries
            total_rules: Total number of rules in the batch
            matched_rules: Number of rules whose condition was met
            executed_rules: Number whose action was executed
            successful_rules: Number whose action succeeded
            blocked_rules: Number that blocked execution
            total_duration_ms: Total batch evaluation time
            conversation_id: Parent conversation ID
            project_id: Owning project ID
            session_id: Execution session ID
            stage: Pipeline stage

        Returns:
            The persisted TraceEvent
        """
        summary = (
            f"Rule batch: {total_rules} rules evaluated, "
            f"{matched_rules} matched, {blocked_rules} blocked"
        )
        event = TraceEvent(
            event_id=f"evt_{uuid.uuid4().hex[:16]}",
            event_type=self.EVENT_RULE_BATCH,
            project_id=project_id,
            conversation_id=conversation_id,
            session_id=session_id,
            stage=stage,
            entity_type="rule_batch",
            entity_id="batch",
            summary=summary,
            payload={
                "batch_stats": {
                    "total_rules": total_rules,
                    "matched_rules": matched_rules,
                    "executed_rules": executed_rules,
                    "successful_rules": successful_rules,
                    "blocked_rules": blocked_rules,
                },
                "individual_results": rule_results,
                "metrics": {
                    "total_duration_ms": total_duration_ms,
                    "recorded_at": datetime.now().isoformat(),
                },
            },
        )
        db.add(event)
        logger.info(summary)
        return event

    @staticmethod
    def _safe_serialize(value: Any) -> Any:
        """Safely serialize action results for trace storage."""
        if value is None:
            return None
        if isinstance(value, (str, int, float, bool)):
            return value
        if isinstance(value, dict):
            return {k: RuleAuditLogger._safe_serialize(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [RuleAuditLogger._safe_serialize(v) for v in value]
        try:
            return str(value)[:1000]
        except Exception:
            return "[unserializable]"


# Global singleton
rule_audit_logger = RuleAuditLogger()
