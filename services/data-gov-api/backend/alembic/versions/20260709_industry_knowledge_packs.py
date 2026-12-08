"""add industry knowledge packs

Revision ID: 20260709_industry_knowledge_packs
Revises: 20260709_ontology_modeling_evidence_analyses
Create Date: 2026-07-09 00:00:01.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "20260709_industry_knowledge_packs"
down_revision = "20260709_ontology_modeling_evidence_analyses"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "industry_knowledge_packs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("pack_key", sa.String(length=100), nullable=False),
        sa.Column("industry_id", sa.String(length=100), nullable=True),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("version", sa.String(length=50), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("license_type", sa.String(length=100), nullable=True),
        sa.Column("license_summary", sa.Text(), nullable=True),
        sa.Column("source_summary", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("tags", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("published_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("pack_key", "version", name="uq_industry_knowledge_pack_key_version"),
    )
    op.create_index("idx_industry_knowledge_pack_status", "industry_knowledge_packs", ["status", "industry_id"])
    op.create_index(op.f("ix_industry_knowledge_packs_industry_id"), "industry_knowledge_packs", ["industry_id"])
    op.create_index(op.f("ix_industry_knowledge_packs_status"), "industry_knowledge_packs", ["status"])

    op.create_table(
        "industry_knowledge_assets",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("pack_id", sa.Integer(), nullable=False),
        sa.Column("asset_key", sa.String(length=160), nullable=False),
        sa.Column("asset_type", sa.String(length=50), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("canonical_name", sa.String(length=255), nullable=True),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("payload_json", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("evidence_refs_json", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("source_kind", sa.String(length=64), nullable=True),
        sa.Column("source_ref", sa.String(length=500), nullable=True),
        sa.Column("license_ref", sa.String(length=200), nullable=True),
        sa.Column("tags", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["pack_id"], ["industry_knowledge_packs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("pack_id", "asset_key", name="uq_industry_knowledge_asset_key"),
    )
    op.create_index("idx_industry_knowledge_asset_type_name", "industry_knowledge_assets", ["asset_type", "canonical_name"])
    op.create_index(op.f("ix_industry_knowledge_assets_asset_type"), "industry_knowledge_assets", ["asset_type"])
    op.create_index(op.f("ix_industry_knowledge_assets_canonical_name"), "industry_knowledge_assets", ["canonical_name"])
    op.create_index(op.f("ix_industry_knowledge_assets_pack_id"), "industry_knowledge_assets", ["pack_id"])
    op.create_index(op.f("ix_industry_knowledge_assets_status"), "industry_knowledge_assets", ["status"])

    op.create_table(
        "project_industry_pack_bindings",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("pack_id", sa.Integer(), nullable=False),
        sa.Column("pack_version", sa.String(length=50), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("binding_reason", sa.Text(), nullable=True),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["pack_id"], ["industry_knowledge_packs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id", "pack_id", name="uq_project_industry_pack_binding"),
    )
    op.create_index("idx_project_industry_pack_enabled", "project_industry_pack_bindings", ["project_id", "enabled", "priority"])
    op.create_index(op.f("ix_project_industry_pack_bindings_enabled"), "project_industry_pack_bindings", ["enabled"])
    op.create_index(op.f("ix_project_industry_pack_bindings_pack_id"), "project_industry_pack_bindings", ["pack_id"])
    op.create_index(op.f("ix_project_industry_pack_bindings_project_id"), "project_industry_pack_bindings", ["project_id"])

    op.create_table(
        "project_industry_asset_adoptions",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("pack_asset_id", sa.Integer(), nullable=False),
        sa.Column("project_knowledge_type", sa.String(length=50), nullable=False),
        sa.Column("project_knowledge_id", sa.Integer(), nullable=True),
        sa.Column("adoption_status", sa.String(length=32), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("metadata_json", sa.JSON(), nullable=False, server_default="{}"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["pack_asset_id"], ["industry_knowledge_assets.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id", "pack_asset_id", name="uq_project_industry_asset_adoption"),
    )
    op.create_index("idx_project_industry_asset_adoption_project", "project_industry_asset_adoptions", ["project_id", "adoption_status"])
    op.create_index(op.f("ix_project_industry_asset_adoptions_adoption_status"), "project_industry_asset_adoptions", ["adoption_status"])
    op.create_index(op.f("ix_project_industry_asset_adoptions_pack_asset_id"), "project_industry_asset_adoptions", ["pack_asset_id"])
    op.create_index(op.f("ix_project_industry_asset_adoptions_project_id"), "project_industry_asset_adoptions", ["project_id"])

    op.create_table(
        "industry_knowledge_generation_jobs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("job_key", sa.String(length=100), nullable=False),
        sa.Column("pack_id", sa.Integer(), nullable=True),
        sa.Column("industry_id", sa.String(length=100), nullable=True),
        sa.Column("industry_name", sa.String(length=200), nullable=False),
        sa.Column("scenario", sa.String(length=200), nullable=True),
        sa.Column("depth", sa.String(length=32), nullable=False),
        sa.Column("source_policy", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("pipeline_steps", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("result_summary", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("risk_flags", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["pack_id"], ["industry_knowledge_packs.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_industry_knowledge_generation_status", "industry_knowledge_generation_jobs", ["status", "industry_id"])
    op.create_index(op.f("ix_industry_knowledge_generation_jobs_industry_id"), "industry_knowledge_generation_jobs", ["industry_id"])
    op.create_index(op.f("ix_industry_knowledge_generation_jobs_job_key"), "industry_knowledge_generation_jobs", ["job_key"], unique=True)
    op.create_index(op.f("ix_industry_knowledge_generation_jobs_pack_id"), "industry_knowledge_generation_jobs", ["pack_id"])
    op.create_index(op.f("ix_industry_knowledge_generation_jobs_status"), "industry_knowledge_generation_jobs", ["status"])


def downgrade() -> None:
    op.drop_index(op.f("ix_industry_knowledge_generation_jobs_status"), table_name="industry_knowledge_generation_jobs")
    op.drop_index(op.f("ix_industry_knowledge_generation_jobs_pack_id"), table_name="industry_knowledge_generation_jobs")
    op.drop_index(op.f("ix_industry_knowledge_generation_jobs_job_key"), table_name="industry_knowledge_generation_jobs")
    op.drop_index(op.f("ix_industry_knowledge_generation_jobs_industry_id"), table_name="industry_knowledge_generation_jobs")
    op.drop_index("idx_industry_knowledge_generation_status", table_name="industry_knowledge_generation_jobs")
    op.drop_table("industry_knowledge_generation_jobs")

    op.drop_index(op.f("ix_project_industry_asset_adoptions_project_id"), table_name="project_industry_asset_adoptions")
    op.drop_index(op.f("ix_project_industry_asset_adoptions_pack_asset_id"), table_name="project_industry_asset_adoptions")
    op.drop_index(op.f("ix_project_industry_asset_adoptions_adoption_status"), table_name="project_industry_asset_adoptions")
    op.drop_index("idx_project_industry_asset_adoption_project", table_name="project_industry_asset_adoptions")
    op.drop_table("project_industry_asset_adoptions")

    op.drop_index(op.f("ix_project_industry_pack_bindings_project_id"), table_name="project_industry_pack_bindings")
    op.drop_index(op.f("ix_project_industry_pack_bindings_pack_id"), table_name="project_industry_pack_bindings")
    op.drop_index(op.f("ix_project_industry_pack_bindings_enabled"), table_name="project_industry_pack_bindings")
    op.drop_index("idx_project_industry_pack_enabled", table_name="project_industry_pack_bindings")
    op.drop_table("project_industry_pack_bindings")

    op.drop_index(op.f("ix_industry_knowledge_assets_status"), table_name="industry_knowledge_assets")
    op.drop_index(op.f("ix_industry_knowledge_assets_pack_id"), table_name="industry_knowledge_assets")
    op.drop_index(op.f("ix_industry_knowledge_assets_canonical_name"), table_name="industry_knowledge_assets")
    op.drop_index(op.f("ix_industry_knowledge_assets_asset_type"), table_name="industry_knowledge_assets")
    op.drop_index("idx_industry_knowledge_asset_type_name", table_name="industry_knowledge_assets")
    op.drop_table("industry_knowledge_assets")

    op.drop_index(op.f("ix_industry_knowledge_packs_status"), table_name="industry_knowledge_packs")
    op.drop_index(op.f("ix_industry_knowledge_packs_industry_id"), table_name="industry_knowledge_packs")
    op.drop_index("idx_industry_knowledge_pack_status", table_name="industry_knowledge_packs")
    op.drop_table("industry_knowledge_packs")
