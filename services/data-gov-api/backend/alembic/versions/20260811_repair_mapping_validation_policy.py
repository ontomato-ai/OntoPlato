"""Recompute persisted mapping Dry Run policies with the current risk contract."""

from __future__ import annotations

from copy import deepcopy
import json
from typing import Any

from alembic import op
import sqlalchemy as sa

revision = "20260811_repair_mapping_validation_policy"
down_revision = "20260808_ontology_attribute_visibility"
branch_labels = None
depends_on = None


_RISK_BY_STEP = {
    "direct": "low",
    "identity": "low",
    "field_ignore": "low",
    "relationship_only": "low",
    "clean": "low",
    "null_normalize": "medium",
    "type_cast": "medium",
    "date_format": "medium",
    "concat": "medium",
    "coalesce": "medium",
    "split": "medium",
    "enum_map": "medium",
    "lookup_map": "high",
    "regex_extract": "high",
    "expression": "high",
    "llm_structuring": "high",
}
_RISK_ORDER = {"low": 0, "medium": 1, "high": 2}


def mapping_ir_requires_dry_run(mapping_ir: Any) -> bool:
    contract = mapping_ir if isinstance(mapping_ir, dict) else {}
    mapping_type = str(contract.get("mapping_type") or "unknown").strip().lower()
    execution_plan = (
        contract.get("execution_plan")
        if isinstance(contract.get("execution_plan"), list)
        else []
    )
    if (
        mapping_type == "identity"
        and len(execution_plan) == 1
        and isinstance(execution_plan[0], dict)
        and str(
            execution_plan[0].get("type")
            or execution_plan[0].get("node_subtype")
            or execution_plan[0].get("step_type")
            or ""
        ).strip().lower()
        in {"type_cast", "cast"}
        and str(
            (execution_plan[0].get("params") or {}).get("target_type")
            or (execution_plan[0].get("params") or {}).get("targetType")
            or ""
        ).strip().lower()
        in {"string", "str", "varchar", "text"}
    ):
        return False
    step_risks = [
        _RISK_BY_STEP.get(
            str(
                step.get("type")
                or step.get("node_subtype")
                or step.get("step_type")
                or ""
            ).strip().lower(),
            "medium",
        )
        for step in execution_plan
        if isinstance(step, dict)
    ]
    risk = max(
        step_risks or [_RISK_BY_STEP.get(mapping_type, "medium")],
        key=lambda item: _RISK_ORDER.get(item, 1),
    )
    return risk in {"medium", "high"}


def rewrite_mapping_validation_policy(
    ir_snapshot: Any,
    *,
    mapping_type: Any = None,
) -> tuple[Any, bool]:
    if not isinstance(ir_snapshot, dict):
        return ir_snapshot, False
    mapping_ir = ir_snapshot.get("mapping_ir")
    if not isinstance(mapping_ir, dict):
        return ir_snapshot, False

    execution_plan = (
        mapping_ir.get("execution_plan")
        if isinstance(mapping_ir.get("execution_plan"), list)
        else []
    )
    required_before_publish = mapping_ir_requires_dry_run(
        {
            "mapping_type": mapping_type or mapping_ir.get("mapping_type"),
            "execution_plan": execution_plan,
        }
    )
    validation_policy = (
        mapping_ir.get("validation_policy")
        if isinstance(mapping_ir.get("validation_policy"), dict)
        else {}
    )
    if validation_policy.get("required_before_publish") is required_before_publish:
        return ir_snapshot, False

    rewritten = deepcopy(ir_snapshot)
    rewritten_mapping_ir = rewritten["mapping_ir"]
    rewritten_policy = dict(validation_policy)
    rewritten_policy["required_before_publish"] = required_before_publish
    rewritten_mapping_ir["validation_policy"] = rewritten_policy
    return rewritten, True


def upgrade() -> None:
    bind = op.get_bind()
    rows = bind.execute(
        sa.text(
            """
            SELECT id, mapping_type, ir_snapshot
            FROM ontology_mapping_rule_versions
            ORDER BY id
            """
        )
    ).mappings().all()

    for row in rows:
        rewritten, changed = rewrite_mapping_validation_policy(
            row["ir_snapshot"],
            mapping_type=row["mapping_type"],
        )
        if not changed:
            continue
        bind.execute(
            sa.text(
                """
                UPDATE ontology_mapping_rule_versions
                SET ir_snapshot = jsonb_set(
                    ir_snapshot::jsonb,
                    '{mapping_ir,validation_policy}',
                    CAST(:validation_policy AS jsonb),
                    true
                )::json
                WHERE id = :rule_version_id
                  AND ir_snapshot::jsonb = CAST(:original_ir_snapshot AS jsonb)
                """
            ),
            {
                "rule_version_id": row["id"],
                "validation_policy": json.dumps(
                    rewritten["mapping_ir"]["validation_policy"],
                    ensure_ascii=False,
                ),
                "original_ir_snapshot": json.dumps(
                    row["ir_snapshot"], ensure_ascii=False
                ),
            },
        )


def downgrade() -> None:
    raise RuntimeError(
        "20260811_repair_mapping_validation_policy is irreversible because "
        "the previous persisted risk policy may have been stale"
    )


__all__ = ["rewrite_mapping_validation_policy"]
