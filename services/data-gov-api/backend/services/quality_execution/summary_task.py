"""Non-authoritative lightweight summary for deterministic quality facts."""

from __future__ import annotations

import json
import asyncio
from pathlib import Path
from typing import Any, Mapping

from services.model_gateway import ModelGateway
from services.ai_runtime.asset_contracts import AssetManifestError
from services.ai_runtime.prompt_assets import PromptAssetNotFoundError, load_builtin_prompt


SUMMARY_PROMPT_KEY = "data_quality_assessment.quality_run_summary"


def is_auditable_quality_model_summary(summary: Mapping[str, Any] | None) -> bool:
    """Return whether a saved summary came from the governed model path.

    Older runs stored a prose ``model_summary`` without a traceable gateway
    metadata record.  That text must not be represented as a verified model
    invocation in the quality modal or reused when a report artifact is
    refreshed.
    """

    source = summary if isinstance(summary, Mapping) else {}
    model_summary = source.get("model_summary")
    model_meta = source.get("model_summary_meta")
    return bool(
        isinstance(model_summary, Mapping)
        and isinstance(model_meta, Mapping)
        and str(model_meta.get("observability") or "").strip()
        == "model_gateway_metadata"
        and all(
            str(model_meta.get(key) or "").strip()
            for key in ("root_trace_id", "agent_run_id", "usage_id")
        )
    )


def enqueue_quality_summary(run_id: str) -> str | None:
    """Queue a bounded report-facts summary outside the Harness request."""

    from app.config import settings
    from services.tasks.celery_app import celery_app

    if celery_app is None:
        return None
    result = celery_app.send_task(
        "datagov.quality.summarize",
        args=[str(run_id)],
        queue=settings.QUALITY_PROFILE_QUEUE,
    )
    return str(getattr(result, "id", "") or "") or None


async def summarize_quality_run(
    facts: Mapping[str, Any],
    *,
    gateway: ModelGateway | None = None,
    observability_context: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    compact = compact_quality_facts(facts)
    governed_context = {
        key: value
        for key, value in dict(observability_context or {}).items()
        if key in {
            "usage_id",
            "root_trace_id",
            "agent_run_id",
            "conversation_id",
            "turn_id",
            "source_message_id",
            "span_id",
            "agent_role",
        }
        and value not in (None, "")
    }
    response = await asyncio.wait_for(
        (gateway or ModelGateway()).invoke_text(
            system_prompt=_load_summary_prompt(),
            user_prompt=json.dumps(compact, ensure_ascii=False, default=str),
            model_scene="lightweight",
            max_tokens=700,
            temperature=0,
            metadata={
                "scene": "quality_run_summary",
                "project_id": facts.get("project_id"),
                "quality_run_id": facts.get("quality_run_id") or facts.get("run_id"),
                "source_revision": facts.get("source_revision"),
                "schema_revision": facts.get("schema_revision"),
                "prompt_asset_key": SUMMARY_PROMPT_KEY,
                **governed_context,
            },
            response_format={"type": "json_object"},
        ),
        timeout=90,
    )
    parsed = _parse_summary(response.content)
    raw_response = getattr(response, "raw", None)
    usage = {}
    try:
        from services.ai_runtime.observability.usage import extract_model_usage

        usage = extract_model_usage(raw_response or response).model_dump()
    except Exception:
        usage = {}
    model_meta = {
        "scene": "lightweight",
        "provider": str(getattr(raw_response, "provider", "") or "").strip() or None,
        "model": str(getattr(raw_response, "model", "") or "").strip() or None,
        "latency_ms": (
            float(getattr(raw_response, "latency_ms"))
            if getattr(raw_response, "latency_ms", None) is not None
            else None
        ),
        "usage": usage,
        "observability": "model_gateway_metadata",
    }
    return {
        "summary": parsed.get("summary") or "",
        "priority_fixes": _string_list(parsed.get("priority_fixes")),
        "explanations": _string_list(parsed.get("explanations")),
        "clarifications_needed": _string_list(parsed.get("clarifications_needed")),
        "model_meta": model_meta,
    }


def compact_quality_facts(facts: Mapping[str, Any]) -> dict[str, Any]:
    findings = facts.get("findings")
    compact_findings = []
    if isinstance(findings, list):
        for finding in findings[:50]:
            if not isinstance(finding, Mapping):
                continue
            compact_findings.append(
                {
                    key: finding.get(key)
                    for key in (
                        "finding_id",
                        "issue_kind",
                        "dimension",
                        "severity",
                        "blocking",
                        "status",
                        "table_name",
                        "field_name",
                        "affected_count",
                        "affected_row_count",
                        "description",
                        "recommendation",
                        "resolution_options",
                    )
                    if finding.get(key) not in (None, "", [], {})
                }
            )
    raw_profiles = facts.get("profiles")
    dimension_facts: dict[str, dict[str, Any]] = {}
    if isinstance(raw_profiles, Mapping):
        allowed_fields = (
            "metric_key",
            "status",
            "score",
            "proxy_score",
            "evidence_basis",
            "basis",
            "scan_scope",
            "execution_mode",
            "denominator",
            "total_rows",
            "checked_values",
            "actual_value",
            "affected_count",
            "affected_percentage",
            "missing_fields",
            "invalid_values",
            "duplicate_rows",
            "duplicate_group_count",
            "table_count",
            "evaluated_table_count",
            "unassessed_table_count",
            "verified_table_count",
            "tables_without_stable_key",
            "healthy_table_count",
            "evidence_gap",
        )
        for dimension, profile in raw_profiles.items():
            if dimension not in {
                "completeness",
                "accuracy",
                "consistency",
                "uniqueness",
                "validity",
                "identifiability",
            } or not isinstance(profile, Mapping):
                continue
            dimension_facts[str(dimension)] = {
                key: profile.get(key)
                for key in allowed_fields
                if profile.get(key) not in (None, "", [], {})
            }
    compact = {
        key: facts.get(key)
        for key in (
            "project_id",
            "datasource_id",
            "quality_run_id",
            "run_id",
            "source_revision",
            "schema_revision",
            "quality_status",
            "governance_status",
            "overall_score",
            "evaluated_score",
            "dimension_scores",
            "dimension_evidence",
            "dimension_confidence",
            "evidence_coverage",
            "authoritative_dimension_count",
            "proxy_dimensions",
            "unknown_dimensions",
            "blocking_issue_count",
            "unassessed_dimensions",
            "recommendations",
        )
        if facts.get(key) not in (None, "", [], {})
    } | {"findings": compact_findings, "dimension_facts": dimension_facts}
    return compact


def merge_summary_with_deterministic_report(
    *,
    deterministic: Mapping[str, Any],
    model: Mapping[str, Any],
) -> dict[str, Any]:
    result = dict(deterministic)
    for key in ("summary", "priority_fixes", "explanations", "clarifications_needed"):
        if key in model:
            result[key] = model[key]
    return result


def build_ai_quality_interpretation(model_summary: Mapping[str, Any] | None) -> dict[str, Any]:
    """Normalize the non-authoritative model output stored with a report.

    The deterministic report remains the source of truth for scores, status and
    findings.  Keeping this small, explicit shape in both ``summary`` and
    ``report_data`` gives the UI and generated artifacts one stable contract,
    while preventing an unbounded/raw model response from being persisted.
    """

    source = model_summary if isinstance(model_summary, Mapping) else {}
    raw_meta = source.get("model_meta")
    model_meta = {
        key: raw_meta.get(key)
        for key in ("scene", "provider", "model", "latency_ms", "usage", "observability")
        if isinstance(raw_meta, Mapping) and raw_meta.get(key) not in (None, "", [], {})
    }
    interpretation = {
        "summary": str(source.get("summary") or "").strip(),
        "priority_fixes": _string_list(source.get("priority_fixes")),
        "explanations": _string_list(source.get("explanations")),
        "clarifications_needed": _string_list(source.get("clarifications_needed")),
        "model_meta": model_meta,
    }
    # Accept the Skill's canonical wording as an input alias while keeping the
    # modal/report contract stable around ``priority_fixes``.
    if not interpretation["priority_fixes"]:
        interpretation["priority_fixes"] = _string_list(
            source.get("recommendations")
        )
    return interpretation


def merge_ai_interpretation_into_quality_report(
    *,
    report_summary: Mapping[str, Any] | None,
    report_data: Mapping[str, Any] | None,
    model_summary: Mapping[str, Any] | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Attach a bounded AI interpretation without changing deterministic facts.

    ``model_summary`` is retained as a compatibility alias in the report
    summary because existing clients read that key.  The canonical key for
    generated HTML/XLSX artifacts is ``ai_interpretation``.
    """

    interpretation = build_ai_quality_interpretation(model_summary)
    summary = dict(report_summary) if isinstance(report_summary, Mapping) else {}
    summary.update(
        {
            "ai_interpretation": interpretation,
            "ai_interpretation_status": "completed",
            "model_summary": interpretation,
            "model_summary_meta": dict(interpretation.get("model_meta") or {}),
        }
    )
    data = dict(report_data) if isinstance(report_data, Mapping) else {}
    data.update(
        {
            "ai_interpretation": interpretation,
            "ai_interpretation_status": "completed",
            "model_summary": interpretation,
        }
    )
    return summary, data


def _load_summary_prompt() -> str:
    try:
        return str(load_builtin_prompt(SUMMARY_PROMPT_KEY)["system_prompt"])
    except (PromptAssetNotFoundError, AssetManifestError):
        # A rolling deployment can have a published prompt index older than
        # the quality package. Read the immutable packaged asset while the
        # index catches up; never embed the prompt text in Python.
        prompt_path = (
            Path(__file__).resolve().parents[2]
            / "prompt_assets"
            / "data-quality-assessment"
            / "quality_run_summary.md"
        )
        if not prompt_path.is_file():
            raise
        return prompt_path.read_text(encoding="utf-8")


def _parse_summary(content: Any) -> dict[str, Any]:
    try:
        parsed = json.loads(str(content or ""))
    except json.JSONDecodeError as exc:
        raise ValueError("质量报告总结模型返回不是合法 JSON") from exc
    if not isinstance(parsed, dict):
        raise ValueError("质量报告总结模型返回必须是 JSON 对象")
    return parsed


def _string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if str(item or "").strip()][:20]


__all__ = [
    "SUMMARY_PROMPT_KEY",
    "enqueue_quality_summary",
    "compact_quality_facts",
    "merge_summary_with_deterministic_report",
    "build_ai_quality_interpretation",
    "merge_ai_interpretation_into_quality_report",
    "is_auditable_quality_model_summary",
    "summarize_quality_run",
]
