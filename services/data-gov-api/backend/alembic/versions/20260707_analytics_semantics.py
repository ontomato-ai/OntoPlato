"""add analytics semantic assets

Revision ID: 20260707_analytics_semantics
Revises: 20260706_training_invitations
Create Date: 2026-07-07 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "20260707_analytics_semantics"
down_revision = "20260706_training_invitations"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "analytics_semantic_assets",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("asset_type", sa.String(length=50), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("aliases", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("expression", sa.Text(), nullable=True),
        sa.Column("conditions", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("ontology_refs", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("field_refs", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("question_refs", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("evidence_refs", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("status", sa.String(length=50), nullable=False, server_default="draft"),
        sa.Column("confidence", sa.Float(), nullable=False, server_default="0"),
        sa.Column("created_by_agent_run_id", sa.String(length=100), nullable=True),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("metadata_json", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint("asset_type in ('term', 'rule')", name="ck_analytics_semantic_asset_type"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_analytics_semantic_assets_project_id", "analytics_semantic_assets", ["project_id"])
    op.create_index("ix_analytics_semantic_assets_asset_type", "analytics_semantic_assets", ["asset_type"])
    op.create_index("ix_analytics_semantic_assets_status", "analytics_semantic_assets", ["status"])
    op.create_index("idx_analytics_semantic_project_type", "analytics_semantic_assets", ["project_id", "asset_type"])
    op.create_index("idx_analytics_semantic_project_name", "analytics_semantic_assets", ["project_id", "name"])

    op.create_table(
        "analytics_semantic_question_refs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("asset_id", sa.Integer(), nullable=False),
        sa.Column("question_id", sa.Integer(), nullable=True),
        sa.Column("question_key", sa.String(length=200), nullable=True),
        sa.Column("role", sa.String(length=50), nullable=False, server_default="supports"),
        sa.Column("confidence", sa.Float(), nullable=False, server_default="0"),
        sa.Column("metadata_json", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["asset_id"], ["analytics_semantic_assets.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["question_id"], ["business_questions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_analytics_semantic_question_refs_project_id", "analytics_semantic_question_refs", ["project_id"])
    op.create_index("ix_analytics_semantic_question_refs_asset_id", "analytics_semantic_question_refs", ["asset_id"])
    op.create_index("ix_analytics_semantic_question_refs_question_id", "analytics_semantic_question_refs", ["question_id"])
    op.create_index("idx_analytics_semantic_question_asset", "analytics_semantic_question_refs", ["asset_id", "question_id"])

    op.create_table(
        "analytics_semantic_ontology_refs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("asset_id", sa.Integer(), nullable=False),
        sa.Column("target_type", sa.String(length=50), nullable=False),
        sa.Column("target_key", sa.String(length=255), nullable=False),
        sa.Column("role", sa.String(length=50), nullable=False, server_default="explains"),
        sa.Column("confidence", sa.Float(), nullable=False, server_default="0"),
        sa.Column("metadata_json", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["asset_id"], ["analytics_semantic_assets.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_analytics_semantic_ontology_refs_project_id", "analytics_semantic_ontology_refs", ["project_id"])
    op.create_index("ix_analytics_semantic_ontology_refs_asset_id", "analytics_semantic_ontology_refs", ["asset_id"])
    op.create_index("ix_analytics_semantic_ontology_refs_target_type", "analytics_semantic_ontology_refs", ["target_type"])
    op.create_index("idx_analytics_semantic_ontology_target", "analytics_semantic_ontology_refs", ["project_id", "target_type", "target_key"])

    op.create_table(
        "analytics_semantic_evidence_refs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("asset_id", sa.Integer(), nullable=False),
        sa.Column("evidence_type", sa.String(length=50), nullable=False),
        sa.Column("evidence_ref", sa.String(length=500), nullable=False),
        sa.Column("excerpt", sa.Text(), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=False, server_default="0"),
        sa.Column("metadata_json", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["asset_id"], ["analytics_semantic_assets.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_analytics_semantic_evidence_refs_project_id", "analytics_semantic_evidence_refs", ["project_id"])
    op.create_index("ix_analytics_semantic_evidence_refs_asset_id", "analytics_semantic_evidence_refs", ["asset_id"])
    op.create_index("ix_analytics_semantic_evidence_refs_evidence_type", "analytics_semantic_evidence_refs", ["evidence_type"])
    op.create_index("idx_analytics_semantic_evidence_ref", "analytics_semantic_evidence_refs", ["project_id", "evidence_type", "evidence_ref"])

    op.create_table(
        "analytics_semantic_packages",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("package_key", sa.String(length=100), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("status", sa.String(length=50), nullable=False, server_default="draft"),
        sa.Column("asset_ids", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("payload", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("summary", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("created_by_agent_run_id", sa.String(length=100), nullable=True),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("package_key", name="uq_analytics_semantic_packages_package_key"),
    )
    op.create_index("ix_analytics_semantic_packages_project_id", "analytics_semantic_packages", ["project_id"])
    op.create_index("ix_analytics_semantic_packages_package_key", "analytics_semantic_packages", ["package_key"])
    op.create_index("ix_analytics_semantic_packages_status", "analytics_semantic_packages", ["status"])
    op.create_index("idx_analytics_semantic_package_project_status", "analytics_semantic_packages", ["project_id", "status"])


def downgrade() -> None:
    op.drop_index("idx_analytics_semantic_package_project_status", table_name="analytics_semantic_packages")
    op.drop_index("ix_analytics_semantic_packages_status", table_name="analytics_semantic_packages")
    op.drop_index("ix_analytics_semantic_packages_package_key", table_name="analytics_semantic_packages")
    op.drop_index("ix_analytics_semantic_packages_project_id", table_name="analytics_semantic_packages")
    op.drop_table("analytics_semantic_packages")
    op.drop_index("idx_analytics_semantic_evidence_ref", table_name="analytics_semantic_evidence_refs")
    op.drop_index("ix_analytics_semantic_evidence_refs_evidence_type", table_name="analytics_semantic_evidence_refs")
    op.drop_index("ix_analytics_semantic_evidence_refs_asset_id", table_name="analytics_semantic_evidence_refs")
    op.drop_index("ix_analytics_semantic_evidence_refs_project_id", table_name="analytics_semantic_evidence_refs")
    op.drop_table("analytics_semantic_evidence_refs")
    op.drop_index("idx_analytics_semantic_ontology_target", table_name="analytics_semantic_ontology_refs")
    op.drop_index("ix_analytics_semantic_ontology_refs_target_type", table_name="analytics_semantic_ontology_refs")
    op.drop_index("ix_analytics_semantic_ontology_refs_asset_id", table_name="analytics_semantic_ontology_refs")
    op.drop_index("ix_analytics_semantic_ontology_refs_project_id", table_name="analytics_semantic_ontology_refs")
    op.drop_table("analytics_semantic_ontology_refs")
    op.drop_index("idx_analytics_semantic_question_asset", table_name="analytics_semantic_question_refs")
    op.drop_index("ix_analytics_semantic_question_refs_question_id", table_name="analytics_semantic_question_refs")
    op.drop_index("ix_analytics_semantic_question_refs_asset_id", table_name="analytics_semantic_question_refs")
    op.drop_index("ix_analytics_semantic_question_refs_project_id", table_name="analytics_semantic_question_refs")
    op.drop_table("analytics_semantic_question_refs")
    op.drop_index("idx_analytics_semantic_project_name", table_name="analytics_semantic_assets")
    op.drop_index("idx_analytics_semantic_project_type", table_name="analytics_semantic_assets")
    op.drop_index("ix_analytics_semantic_assets_status", table_name="analytics_semantic_assets")
    op.drop_index("ix_analytics_semantic_assets_asset_type", table_name="analytics_semantic_assets")
    op.drop_index("ix_analytics_semantic_assets_project_id", table_name="analytics_semantic_assets")
    op.drop_table("analytics_semantic_assets")
