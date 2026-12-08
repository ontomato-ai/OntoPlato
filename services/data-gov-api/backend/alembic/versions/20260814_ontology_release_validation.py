"""Add immutable ontology release validation evidence and waiver records."""

from alembic import op
import sqlalchemy as sa


revision = "20260814_ontology_release_validation"
down_revision = "20260813_ontology_release_kind_semantics"
branch_labels = None
depends_on = None


def _json_default() -> sa.TextClause:
    return sa.text("'{}'::jsonb")


def _json_list_default() -> sa.TextClause:
    return sa.text("'[]'::jsonb")


def upgrade() -> None:
    op.create_table(
        "ontology_release_validation_snapshots",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ontology_id", sa.Integer(), sa.ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False),
        sa.Column("candidate_id", sa.Integer(), sa.ForeignKey("ontology_release_candidates.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ontology_version_id", sa.Integer(), sa.ForeignKey("ontology_versions.id", ondelete="SET NULL"), nullable=True),
        sa.Column("validation_no", sa.Integer(), nullable=False),
        sa.Column("policy_key", sa.String(length=128), nullable=False),
        sa.Column("policy_version", sa.String(length=32), nullable=False),
        sa.Column("release_content_hash", sa.String(length=128), nullable=False),
        sa.Column("input_fingerprint", sa.String(length=128), nullable=False),
        sa.Column("source_context_hash", sa.String(length=128), nullable=False),
        sa.Column("target_context_hash", sa.String(length=128), nullable=False),
        sa.Column("llm_runtime_fingerprint", sa.String(length=128), nullable=False),
        sa.Column("preview_snapshot_id", sa.Integer(), sa.ForeignKey("ontology_data_preview_snapshots.id", ondelete="SET NULL"), nullable=True),
        sa.Column("publication_plan_checksum", sa.String(length=128), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="completed"),
        sa.Column("quality_status", sa.String(length=32), nullable=False, server_default="blocked"),
        sa.Column("summary", sa.JSON(), nullable=False, server_default=_json_default()),
        sa.Column("snapshot_hash", sa.String(length=128), nullable=False),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.Column("error_details", sa.JSON(), nullable=False, server_default=_json_default()),
        sa.UniqueConstraint("candidate_id", "validation_no", name="uq_release_validation_snapshot_no"),
        sa.UniqueConstraint("snapshot_hash", name="uq_release_validation_snapshot_hash"),
    )
    op.create_index("ix_release_validation_snapshots_project_id", "ontology_release_validation_snapshots", ["project_id"])
    op.create_index("ix_release_validation_snapshots_ontology_id", "ontology_release_validation_snapshots", ["ontology_id"])
    op.create_index("ix_release_validation_snapshots_candidate_id", "ontology_release_validation_snapshots", ["candidate_id"])
    op.create_index("ix_release_validation_snapshots_ontology_version_id", "ontology_release_validation_snapshots", ["ontology_version_id"])
    op.create_index("ix_release_validation_snapshots_input_fingerprint", "ontology_release_validation_snapshots", ["input_fingerprint"])
    op.create_index("ix_release_validation_snapshots_status", "ontology_release_validation_snapshots", ["status"])
    op.create_index(
        "idx_release_validation_snapshot_lookup",
        "ontology_release_validation_snapshots",
        ["project_id", "ontology_id", "input_fingerprint", "created_at"],
    )

    op.create_table(
        "ontology_release_validation_findings",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("snapshot_id", sa.Integer(), sa.ForeignKey("ontology_release_validation_snapshots.id", ondelete="CASCADE"), nullable=False),
        sa.Column("check_key", sa.String(length=128), nullable=False),
        sa.Column("check_version", sa.String(length=32), nullable=False),
        sa.Column("category", sa.String(length=128), nullable=False),
        sa.Column("target_ref", sa.JSON(), nullable=False, server_default=_json_default()),
        sa.Column("target_ref_hash", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("severity", sa.String(length=16), nullable=False),
        sa.Column("principle_code", sa.String(length=128), nullable=False),
        sa.Column("principle_title", sa.String(length=255), nullable=False),
        sa.Column("principle_description", sa.Text(), nullable=False, server_default=""),
        sa.Column("evidence_refs", sa.JSON(), nullable=False, server_default=_json_list_default()),
        sa.Column("expected_result", sa.JSON(), nullable=False, server_default=_json_default()),
        sa.Column("actual_result", sa.JSON(), nullable=False, server_default=_json_default()),
        sa.Column("impact", sa.Text(), nullable=False, server_default=""),
        sa.Column("recommendation", sa.Text(), nullable=False, server_default=""),
        sa.Column("action_key", sa.String(length=128), nullable=True),
        sa.Column("action_payload", sa.JSON(), nullable=False, server_default=_json_default()),
        sa.Column("skip_reason", sa.Text(), nullable=True),
        sa.Column("waivable", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("blocks_version_publish", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("blocks_data_sync", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("finding_hash", sa.String(length=128), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.UniqueConstraint("snapshot_id", "check_key", "target_ref_hash", name="uq_release_validation_finding_target"),
    )
    op.create_index("ix_release_validation_findings_snapshot_id", "ontology_release_validation_findings", ["snapshot_id"])
    op.create_index("ix_release_validation_findings_category", "ontology_release_validation_findings", ["category"])
    op.create_index("ix_release_validation_findings_status", "ontology_release_validation_findings", ["status"])
    op.create_index("ix_release_validation_findings_severity", "ontology_release_validation_findings", ["severity"])
    op.create_index("ix_release_validation_findings_finding_hash", "ontology_release_validation_findings", ["finding_hash"])
    op.create_index(
        "idx_release_validation_finding_snapshot_severity",
        "ontology_release_validation_findings",
        ["snapshot_id", "severity", "status"],
    )

    op.create_table(
        "ontology_release_waiver_decisions",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ontology_id", sa.Integer(), sa.ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False),
        sa.Column("candidate_id", sa.Integer(), sa.ForeignKey("ontology_release_candidates.id", ondelete="CASCADE"), nullable=False),
        sa.Column("validation_snapshot_id", sa.Integer(), sa.ForeignKey("ontology_release_validation_snapshots.id", ondelete="CASCADE"), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="submitted"),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("business_impact", sa.Text(), nullable=False),
        sa.Column("accepted_risk", sa.Text(), nullable=False),
        sa.Column("follow_up_owner", sa.String(length=255), nullable=False),
        sa.Column("due_at", sa.DateTime(), nullable=True),
        sa.Column("requested_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("requested_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("reviewed_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(), nullable=True),
        sa.Column("review_comment", sa.Text(), nullable=True),
        sa.Column("decision_hash", sa.String(length=128), nullable=False),
        sa.UniqueConstraint("decision_hash", name="uq_release_waiver_decision_hash"),
    )
    op.create_index("ix_release_waiver_decisions_project_id", "ontology_release_waiver_decisions", ["project_id"])
    op.create_index("ix_release_waiver_decisions_ontology_id", "ontology_release_waiver_decisions", ["ontology_id"])
    op.create_index("ix_release_waiver_decisions_candidate_id", "ontology_release_waiver_decisions", ["candidate_id"])
    op.create_index("ix_release_waiver_decisions_validation_snapshot_id", "ontology_release_waiver_decisions", ["validation_snapshot_id"])
    op.create_index("ix_release_waiver_decisions_status", "ontology_release_waiver_decisions", ["status"])
    op.create_index("idx_release_waiver_candidate_status", "ontology_release_waiver_decisions", ["candidate_id", "status"])

    op.create_table(
        "ontology_release_waiver_items",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("decision_id", sa.Integer(), sa.ForeignKey("ontology_release_waiver_decisions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("finding_id", sa.Integer(), sa.ForeignKey("ontology_release_validation_findings.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("finding_hash", sa.String(length=128), nullable=False),
        sa.Column("accepted_risk", sa.Text(), nullable=False),
        sa.UniqueConstraint("decision_id", "finding_id", name="uq_release_waiver_item_finding"),
    )
    op.create_index("ix_release_waiver_items_decision_id", "ontology_release_waiver_items", ["decision_id"])
    op.create_index("ix_release_waiver_items_finding_id", "ontology_release_waiver_items", ["finding_id"])

    op.add_column("ontology_release_candidates", sa.Column("release_content_hash", sa.String(length=128), nullable=True))
    op.add_column(
        "ontology_release_candidates",
        sa.Column("active_validation_snapshot_id", sa.Integer(), sa.ForeignKey("ontology_release_validation_snapshots.id", ondelete="SET NULL"), nullable=True),
    )
    op.add_column("ontology_release_candidates", sa.Column("validation_status", sa.String(length=32), nullable=False, server_default="completed"))
    op.add_column("ontology_release_candidates", sa.Column("release_quality_status", sa.String(length=32), nullable=False, server_default="blocked"))
    op.add_column(
        "ontology_release_candidates",
        sa.Column("waiver_decision_id", sa.Integer(), sa.ForeignKey("ontology_release_waiver_decisions.id", ondelete="SET NULL"), nullable=True),
    )
    op.create_index("ix_ontology_release_candidates_release_content_hash", "ontology_release_candidates", ["release_content_hash"])
    op.create_index("ix_ontology_release_candidates_active_validation_snapshot_id", "ontology_release_candidates", ["active_validation_snapshot_id"])
    op.create_index("ix_ontology_release_candidates_validation_status", "ontology_release_candidates", ["validation_status"])
    op.create_index("ix_ontology_release_candidates_release_quality_status", "ontology_release_candidates", ["release_quality_status"])
    op.create_index("ix_ontology_release_candidates_waiver_decision_id", "ontology_release_candidates", ["waiver_decision_id"])

    op.add_column(
        "ontology_versions",
        sa.Column("release_validation_snapshot_id", sa.Integer(), sa.ForeignKey("ontology_release_validation_snapshots.id", ondelete="SET NULL"), nullable=True),
    )
    op.add_column("ontology_versions", sa.Column("release_quality_status", sa.String(length=32), nullable=False, server_default="legacy_unverified"))
    op.add_column(
        "ontology_versions",
        sa.Column("waiver_decision_id", sa.Integer(), sa.ForeignKey("ontology_release_waiver_decisions.id", ondelete="SET NULL"), nullable=True),
    )
    op.add_column("ontology_versions", sa.Column("known_defect_count", sa.Integer(), nullable=False, server_default="0"))
    op.create_index("ix_ontology_versions_release_validation_snapshot_id", "ontology_versions", ["release_validation_snapshot_id"])
    op.create_index("ix_ontology_versions_release_quality_status", "ontology_versions", ["release_quality_status"])
    op.create_index("ix_ontology_versions_waiver_decision_id", "ontology_versions", ["waiver_decision_id"])
    op.create_index("ix_ontology_versions_known_defect_count", "ontology_versions", ["known_defect_count"])

    op.execute(
        """
        UPDATE ontology_release_candidates
        SET release_content_hash = candidate_hash
        WHERE release_content_hash IS NULL
        """
    )
def downgrade() -> None:
    for name in (
        "ix_ontology_versions_known_defect_count",
        "ix_ontology_versions_waiver_decision_id",
        "ix_ontology_versions_release_quality_status",
        "ix_ontology_versions_release_validation_snapshot_id",
    ):
        op.drop_index(name, table_name="ontology_versions")
    for column in ("known_defect_count", "waiver_decision_id", "release_quality_status", "release_validation_snapshot_id"):
        op.drop_column("ontology_versions", column)

    for name in (
        "ix_ontology_release_candidates_waiver_decision_id",
        "ix_ontology_release_candidates_release_quality_status",
        "ix_ontology_release_candidates_validation_status",
        "ix_ontology_release_candidates_active_validation_snapshot_id",
        "ix_ontology_release_candidates_release_content_hash",
    ):
        op.drop_index(name, table_name="ontology_release_candidates")
    for column in ("waiver_decision_id", "release_quality_status", "validation_status", "active_validation_snapshot_id", "release_content_hash"):
        op.drop_column("ontology_release_candidates", column)

    for name in ("ix_release_waiver_items_finding_id", "ix_release_waiver_items_decision_id"):
        op.drop_index(name, table_name="ontology_release_waiver_items")
    op.drop_table("ontology_release_waiver_items")

    for name in (
        "idx_release_waiver_candidate_status",
        "ix_release_waiver_decisions_status",
        "ix_release_waiver_decisions_validation_snapshot_id",
        "ix_release_waiver_decisions_candidate_id",
        "ix_release_waiver_decisions_ontology_id",
        "ix_release_waiver_decisions_project_id",
    ):
        op.drop_index(name, table_name="ontology_release_waiver_decisions")
    op.drop_table("ontology_release_waiver_decisions")

    for name in (
        "idx_release_validation_finding_snapshot_severity",
        "ix_release_validation_findings_finding_hash",
        "ix_release_validation_findings_severity",
        "ix_release_validation_findings_status",
        "ix_release_validation_findings_category",
        "ix_release_validation_findings_snapshot_id",
    ):
        op.drop_index(name, table_name="ontology_release_validation_findings")
    op.drop_table("ontology_release_validation_findings")

    for name in (
        "idx_release_validation_snapshot_lookup",
        "ix_release_validation_snapshots_status",
        "ix_release_validation_snapshots_input_fingerprint",
        "ix_release_validation_snapshots_ontology_version_id",
        "ix_release_validation_snapshots_candidate_id",
        "ix_release_validation_snapshots_ontology_id",
        "ix_release_validation_snapshots_project_id",
    ):
        op.drop_index(name, table_name="ontology_release_validation_snapshots")
    op.drop_table("ontology_release_validation_snapshots")
