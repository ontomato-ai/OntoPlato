"""Versioned deterministic checks for ontology release validation."""

from __future__ import annotations

import inspect
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable, Iterable

import yaml


CheckCallable = Callable[[Any, dict[str, Any]], Awaitable[list[dict[str, Any]]] | list[dict[str, Any]]]


@dataclass(frozen=True)
class ReleaseValidationContext:
    project_id: int
    ontology_id: int
    candidate_id: int
    semantic_revision: Any
    mapping_bundle: Any
    mapping_rule_versions: tuple[Any, ...]
    candidate: Any
    publication_plan: dict[str, Any]
    preview: dict[str, Any]
    target_context: dict[str, Any]
    source_context: dict[str, Any]
    bundle: dict[str, Any]


@dataclass(frozen=True)
class ReleaseCheckDefinition:
    check_key: str
    category: str
    severity: str
    waivable: bool
    blocks_version_publish: bool
    blocks_data_sync: bool
    principle_code: str
    principle_title: str
    principle_description: str
    check_version: str = "v1"


def _default_policy_path() -> Path:
    return (
        Path(__file__).resolve().parents[1]
        / "release_validation_policies"
        / "ontology-release"
        / "v1.yaml"
    )


def load_release_validation_policy(path: str | Path | None = None) -> dict[str, Any]:
    policy_path = Path(path) if path is not None else _default_policy_path()
    with policy_path.open("r", encoding="utf-8") as handle:
        loaded = yaml.safe_load(handle) or {}
    if not isinstance(loaded, dict):
        raise ValueError("本体发布校验策略必须是对象")
    checks = loaded.get("checks")
    if not isinstance(checks, list) or not checks:
        raise ValueError("本体发布校验策略必须包含非空 checks")
    if not str(loaded.get("policy_key") or "").strip():
        raise ValueError("本体发布校验策略缺少 policy_key")
    if not str(loaded.get("policy_version") or "").strip():
        raise ValueError("本体发布校验策略缺少 policy_version")
    return loaded


class ReleaseValidationRegistry:
    """Load policy metadata and run registered deterministic checks in order."""

    def __init__(
        self,
        *,
        policy: dict[str, Any] | None = None,
        policy_path: str | Path | None = None,
    ) -> None:
        self.policy_document = policy if policy is not None else load_release_validation_policy(policy_path)
        self._checkers: dict[str, CheckCallable] = {}
        self._definitions = {
            str(item.get("check_key")): self._definition(item)
            for item in self.policy_document.get("checks", [])
            if isinstance(item, dict) and str(item.get("check_key") or "").strip()
        }

    def _definition(self, item: dict[str, Any]) -> ReleaseCheckDefinition:
        return ReleaseCheckDefinition(
            check_key=str(item.get("check_key") or "").strip(),
            category=str(item.get("category") or "未分类").strip(),
            severity=str(item.get("severity") or "error").strip().lower(),
            waivable=bool(item.get("waivable", False)),
            blocks_version_publish=bool(item.get("blocks_version_publish", False)),
            blocks_data_sync=bool(item.get("blocks_data_sync", False)),
            principle_code=str(item.get("principle_code") or item.get("check_key") or "").strip(),
            principle_title=str(item.get("principle_title") or item.get("check_key") or "").strip(),
            principle_description=str(item.get("principle_description") or "").strip(),
            check_version=str(item.get("check_version") or self.policy_document.get("policy_version") or "v1").strip(),
        )

    @property
    def policy_key(self) -> str:
        return str(self.policy_document.get("policy_key") or "").strip()

    @property
    def policy_version(self) -> str:
        return str(self.policy_document.get("policy_version") or "").strip()

    def register(self, check_key: str, checker: CheckCallable) -> None:
        key = str(check_key or "").strip()
        if key not in self._definitions:
            raise KeyError(f"校验策略未声明检查项：{key or '<empty>'}")
        self._checkers[key] = checker

    def policy(self, check_key: str) -> ReleaseCheckDefinition:
        key = str(check_key or "").strip()
        try:
            return self._definitions[key]
        except KeyError as exc:
            raise KeyError(f"校验策略未声明检查项：{key or '<empty>'}") from exc

    def definitions(self) -> tuple[ReleaseCheckDefinition, ...]:
        return tuple(
            self._definitions[str(item.get("check_key"))]
            for item in self.policy_document.get("checks", [])
            if isinstance(item, dict) and str(item.get("check_key") or "").strip()
        )

    async def run_all(self, context: Any) -> list[dict[str, Any]]:
        findings: list[dict[str, Any]] = []
        for definition in self.definitions():
            checker = self._checkers.get(definition.check_key)
            if checker is None:
                findings.append(self._normalize(definition, {
                    "status": "skipped",
                    "skip_reason": "该检查尚未注册执行器",
                }))
                continue
            try:
                result = checker(context, self._as_policy_payload(definition))
                if inspect.isawaitable(result):
                    result = await result
                rows = result if isinstance(result, list) else [result]
                if not rows:
                    rows = [{"status": "passed", "actual_result": {"count": 0}}]
                findings.extend(
                    self._normalize(definition, row if isinstance(row, dict) else {})
                    for row in rows
                )
            except Exception as exc:  # pragma: no cover - exercised by integration checks
                findings.append(self._normalize(definition, {
                    "status": "failed",
                    "technical_failure": True,
                    "severity": "fatal",
                    "skip_reason": None,
                    "actual_result": {
                        "error_type": type(exc).__name__,
                        "message": str(exc),
                    },
                    "recommendation": "修复校验执行错误后重新运行发布校验。",
                }))
        return findings

    def _as_policy_payload(self, definition: ReleaseCheckDefinition) -> dict[str, Any]:
        return {
            "check_key": definition.check_key,
            "rule_owner": f"ontology-release/{definition.check_key}",
            "change_basis": f"ontology-release/{self.policy_version}.yaml#{definition.check_key}",
            "check_version": definition.check_version,
            "category": definition.category,
            "severity": definition.severity,
            "waivable": definition.waivable,
            "blocks_version_publish": definition.blocks_version_publish,
            "blocks_data_sync": definition.blocks_data_sync,
            "principle_code": definition.principle_code,
            "principle_title": definition.principle_title,
            "principle_description": definition.principle_description,
        }

    def _normalize(self, definition: ReleaseCheckDefinition, result: dict[str, Any]) -> dict[str, Any]:
        status = str(result.get("status") or "passed").strip().lower()
        if status not in {"passed", "failed", "skipped"}:
            status = "failed"
        severity = str(result.get("severity") or definition.severity).strip().lower()
        if result.get("technical_failure"):
            severity = "fatal"
        normalized = {
            "check_key": definition.check_key,
            "rule_owner": f"ontology-release/{definition.check_key}",
            "change_basis": f"ontology-release/{self.policy_version}.yaml#{definition.check_key}",
            "check_version": definition.check_version,
            "category": definition.category,
            "status": status,
            "severity": severity,
            "principle_code": definition.principle_code,
            "principle_title": definition.principle_title,
            "principle_description": definition.principle_description,
            "target_ref": result.get("target_ref") if isinstance(result.get("target_ref"), dict) else {},
            "evidence_refs": result.get("evidence_refs") if isinstance(result.get("evidence_refs"), list) else [],
            "expected_result": result.get("expected_result") if isinstance(result.get("expected_result"), dict) else {"status": "通过"},
            "actual_result": result.get("actual_result") if isinstance(result.get("actual_result"), dict) else {},
            "impact": str(result.get("impact") or "").strip(),
            "recommendation": str(result.get("recommendation") or "").strip(),
            "action_key": str(result.get("action_key") or "").strip() or None,
            "action_payload": result.get("action_payload") if isinstance(result.get("action_payload"), dict) else {},
            "skip_reason": str(result.get("skip_reason") or "").strip() or None,
            "waivable": bool(result.get("waivable", definition.waivable)),
            "blocks_version_publish": bool(result.get("blocks_version_publish", definition.blocks_version_publish)),
            "blocks_data_sync": bool(result.get("blocks_data_sync", definition.blocks_data_sync)),
        }
        if status == "skipped" and not normalized["skip_reason"]:
            normalized["skip_reason"] = "检查项未满足执行前提"
        return normalized


__all__ = [
    "CheckCallable",
    "ReleaseCheckDefinition",
    "ReleaseValidationContext",
    "ReleaseValidationRegistry",
    "load_release_validation_policy",
]
