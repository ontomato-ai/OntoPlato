"""Turn-scoped policy for repeated Tool invocations."""

from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from services.tools.tool_result import ToolResultV2


@dataclass(frozen=True)
class _AttemptKey:
    tool_key: str
    args_digest: str
    fact_revision: int


@dataclass(frozen=True)
class _FailureRecord:
    error_code: str
    retryable: bool
    deterministic: bool


class ToolAttemptLedger:
    """Prevent exact retry loops without disabling a Tool for the whole turn."""

    def __init__(self, *, max_identical_retryable_attempts: int = 3) -> None:
        self.max_identical_retryable_attempts = max(
            1, int(max_identical_retryable_attempts)
        )
        self.fact_revision = 0
        self._failures: dict[_AttemptKey, list[_FailureRecord]] = {}
        self._attempts: list[dict[str, Any]] = []

    def preflight(self, *, tool_key: str, args: dict[str, Any]) -> ToolResultV2 | None:
        key = self._key(tool_key=tool_key, args=args)
        failures = self._failures.get(key, [])
        deterministic = next(
            (item for item in reversed(failures) if item.deterministic),
            None,
        )
        if deterministic is not None:
            return ToolResultV2(
                tool_key=tool_key,
                status="blocked",
                success=False,
                summary="相同参数在当前业务事实下已被明确拒绝，请修改参数、补充事实或改用其他工具。",
                data={
                    "recovery_required": True,
                    "fact_revision": self.fact_revision,
                },
                error={
                    "code": "deterministic_tool_rejection_repeated",
                    "message": "相同参数在当前业务事实下已被明确拒绝。",
                    "rejected_error_code": deterministic.error_code,
                    "deterministic": True,
                },
                retryable=False,
            )

        retryable_attempts = sum(1 for item in failures if item.retryable)
        if retryable_attempts >= self.max_identical_retryable_attempts:
            previous_error_code = failures[-1].error_code if failures else "tool_failed"
            return ToolResultV2(
                tool_key=tool_key,
                status="blocked",
                success=False,
                summary="相同工具参数已连续尝试 3 次，请改用其他方式继续。",
                data={
                    "recovery_required": True,
                    "fact_revision": self.fact_revision,
                    "attempts": retryable_attempts,
                },
                error={
                    "code": "tool_retry_exhausted",
                    "message": "相同工具参数已达到本轮重试上限。",
                    "previous_error_code": previous_error_code,
                },
                retryable=False,
            )
        return None

    def record(
        self,
        *,
        tool_key: str,
        args: dict[str, Any],
        result: ToolResultV2,
        mutates_business_state: bool,
    ) -> None:
        key = self._key(tool_key=tool_key, args=args)
        error = result.error if isinstance(result.error, dict) else {}
        attempt: dict[str, Any] = {
            "tool_key": str(tool_key or "").strip(),
            "success": bool(result.success),
            "status": str(result.status or ""),
            "error_code": str(error.get("code") or "").strip(),
        }
        if isinstance(result.data, dict):
            for field in (
                "submitted_counts",
                "persisted_counts",
                "created_counts",
                "updated_counts",
            ):
                if field in result.data:
                    attempt[field] = deepcopy(result.data[field])
        self._attempts.append(attempt)
        if result.success:
            if mutates_business_state and str(result.status).strip().lower() in {
                "success",
                "completed",
                "ok",
            }:
                self.fact_revision += 1
            return

        self._failures.setdefault(key, []).append(
            _FailureRecord(
                error_code=str(error.get("code") or "tool_failed").strip(),
                retryable=bool(result.retryable),
                deterministic=(
                    result.retryable is False and error.get("deterministic") is True
                ),
            )
        )

    def attempts(self) -> list[dict[str, Any]]:
        """Return compact invocation facts for adapters enforcing turn contracts."""

        return deepcopy(self._attempts)

    def snapshot(self) -> dict[str, Any]:
        return {
            "fact_revision": self.fact_revision,
            "failure_groups": sum(bool(items) for items in self._failures.values()),
        }

    def _key(self, *, tool_key: str, args: dict[str, Any]) -> _AttemptKey:
        canonical = json.dumps(
            deepcopy(args),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        )
        return _AttemptKey(
            tool_key=str(tool_key or "").strip(),
            args_digest=hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
            fact_revision=self.fact_revision,
        )
