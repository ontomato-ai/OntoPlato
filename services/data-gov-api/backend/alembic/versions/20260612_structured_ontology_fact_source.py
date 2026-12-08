"""Add structured ontology fact source tables.

Revision ID: 20260612_structured_ontology_fact_source
Revises: 20260611_rename_runtime_workflow_fields
Create Date: 2026-06-12
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260612_structured_ontology_fact_source"
down_revision = "20260611_rename_runtime_workflow_fields"
branch_labels = None
depends_on = None


JSON_TYPE = postgresql.JSONB(astext_type=sa.Text())


def upgrade() -> None:
    op.create_table(
        "ontology_domains",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("ontology_id", sa.Integer(), sa.ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("domain_key", sa.String(length=200), nullable=False),
        sa.Column("name_zh", sa.String(length=200), nullable=False),
        sa.Column("name_en", sa.String(length=200), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("color", sa.String(length=32), nullable=True),
        sa.Column("parent_domain_id", sa.Integer(), sa.ForeignKey("ontology_domains.id", ondelete="SET NULL"), nullable=True),
        sa.Column("merge_signature", sa.String(length=255), nullable=True),
        sa.Column("sort_order", sa.Integer(), nullable=True),
        sa.Column("entity_count_cache", sa.Integer(), nullable=True),
        sa.Column("source_refs", JSON_TYPE, nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("ontology_id", "domain_key", name="uq_ontology_domain_key"),
    )
    op.create_index("idx_ontology_domains_project", "ontology_domains", ["project_id"])
    op.create_index("idx_ontology_domains_ontology", "ontology_domains", ["ontology_id"])

    op.create_table(
        "ontology_entities",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("ontology_id", sa.Integer(), sa.ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("entity_key", sa.String(length=200), nullable=False),
        sa.Column("name_zh", sa.String(length=200), nullable=False),
        sa.Column("name_en", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("entity_type", sa.String(length=80), nullable=True),
        sa.Column("domain_id", sa.Integer(), sa.ForeignKey("ontology_domains.id", ondelete="SET NULL"), nullable=True),
        sa.Column("source_refs", JSON_TYPE, nullable=True),
        sa.Column("evidence_refs", JSON_TYPE, nullable=True),
        sa.Column("source_datasource_ids", JSON_TYPE, nullable=True),
        sa.Column("quality_status", sa.String(length=50), nullable=True),
        sa.Column("quality_findings", JSON_TYPE, nullable=True),
        sa.Column("created_by_conversation_id", sa.String(length=100), nullable=True),
        sa.Column("created_by_agent_run_id", sa.String(length=100), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("ontology_id", "entity_key", name="uq_ontology_entity_key"),
    )
    op.create_index("idx_ontology_entities_project", "ontology_entities", ["project_id"])
    op.create_index("idx_ontology_entities_ontology", "ontology_entities", ["ontology_id"])
    op.create_index("idx_ontology_entities_domain", "ontology_entities", ["domain_id"])

    op.create_table(
        "ontology_attributes",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("ontology_id", sa.Integer(), sa.ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False),
        sa.Column("entity_id", sa.Integer(), sa.ForeignKey("ontology_entities.id", ondelete="CASCADE"), nullable=False),
        sa.Column("attr_key", sa.String(length=200), nullable=False),
        sa.Column("name_zh", sa.String(length=200), nullable=False),
        sa.Column("name_en", sa.String(length=200), nullable=False),
        sa.Column("data_type", sa.String(length=80), nullable=True),
        sa.Column("required", sa.Boolean(), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("source_field_refs", JSON_TYPE, nullable=True),
        sa.Column("evidence_refs", JSON_TYPE, nullable=True),
        sa.Column("mapping_status", sa.String(length=50), nullable=True),
        sa.Column("quality_status", sa.String(length=50), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("entity_id", "attr_key", name="uq_ontology_attribute_key"),
    )
    op.create_index("idx_ontology_attributes_ontology", "ontology_attributes", ["ontology_id"])
    op.create_index("idx_ontology_attributes_entity", "ontology_attributes", ["entity_id"])

    op.create_table(
        "ontology_relationships",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("ontology_id", sa.Integer(), sa.ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("relationship_key", sa.String(length=200), nullable=False),
        sa.Column("source_entity_id", sa.Integer(), sa.ForeignKey("ontology_entities.id", ondelete="CASCADE"), nullable=True),
        sa.Column("target_entity_id", sa.Integer(), sa.ForeignKey("ontology_entities.id", ondelete="CASCADE"), nullable=True),
        sa.Column("predicate_zh", sa.String(length=200), nullable=False),
        sa.Column("predicate_en", sa.String(length=200), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("cardinality", sa.String(length=50), nullable=True),
        sa.Column("direction", sa.String(length=50), nullable=True),
        sa.Column("relationship_rule", JSON_TYPE, nullable=True),
        sa.Column("evidence_refs", JSON_TYPE, nullable=True),
        sa.Column("source_field_refs", JSON_TYPE, nullable=True),
        sa.Column("quality_status", sa.String(length=50), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("ontology_id", "relationship_key", name="uq_ontology_relationship_key"),
    )
    op.create_index("idx_ontology_relationships_project", "ontology_relationships", ["project_id"])
    op.create_index("idx_ontology_relationships_ontology", "ontology_relationships", ["ontology_id"])
    op.create_index("idx_ontology_relationships_source", "ontology_relationships", ["source_entity_id"])
    op.create_index("idx_ontology_relationships_target", "ontology_relationships", ["target_entity_id"])

    op.create_table(
        "ontology_field_mappings",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ontology_id", sa.Integer(), sa.ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False),
        sa.Column("datasource_id", sa.Integer(), sa.ForeignKey("data_sources.id", ondelete="SET NULL"), nullable=True),
        sa.Column("table_name", sa.String(length=255), nullable=False),
        sa.Column("field_name", sa.String(length=255), nullable=False),
        sa.Column("entity_id", sa.Integer(), sa.ForeignKey("ontology_entities.id", ondelete="SET NULL"), nullable=True),
        sa.Column("attribute_id", sa.Integer(), sa.ForeignKey("ontology_attributes.id", ondelete="SET NULL"), nullable=True),
        sa.Column("mapping_key", sa.String(length=255), nullable=True),
        sa.Column("mapping_type", sa.String(length=80), nullable=True),
        sa.Column("transform_rule", JSON_TYPE, nullable=True),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("evidence_refs", JSON_TYPE, nullable=True),
        sa.Column("status", sa.String(length=50), nullable=True),
        sa.Column("raw_payload", JSON_TYPE, nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
    )
    op.create_index("idx_ontology_field_mappings_scope", "ontology_field_mappings", ["project_id", "ontology_id", "datasource_id"])
    op.create_index("idx_ontology_field_mappings_source", "ontology_field_mappings", ["project_id", "datasource_id", "table_name", "field_name"])
    op.create_index("idx_ontology_field_mappings_entity", "ontology_field_mappings", ["entity_id"])

    op.create_table(
        "ontology_modeling_reports",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ontology_id", sa.Integer(), sa.ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False),
        sa.Column("conversation_id", sa.String(length=100), nullable=True),
        sa.Column("report_type", sa.String(length=80), nullable=True),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("report_payload", JSON_TYPE, nullable=True),
        sa.Column("evidence_refs", JSON_TYPE, nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
    )
    op.create_index("idx_ontology_modeling_reports_ontology", "ontology_modeling_reports", ["ontology_id"])
    op.create_index("idx_ontology_modeling_reports_conversation", "ontology_modeling_reports", ["conversation_id"])

    op.create_table(
        "ontology_quality_findings",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ontology_id", sa.Integer(), sa.ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False),
        sa.Column("finding_type", sa.String(length=100), nullable=False),
        sa.Column("severity", sa.String(length=30), nullable=True),
        sa.Column("status", sa.String(length=50), nullable=True),
        sa.Column("target_type", sa.String(length=80), nullable=True),
        sa.Column("target_id", sa.Integer(), nullable=True),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("details", JSON_TYPE, nullable=True),
        sa.Column("evidence_refs", JSON_TYPE, nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
    )
    op.create_index("idx_ontology_quality_findings_ontology", "ontology_quality_findings", ["ontology_id", "severity", "status"])
    op.create_index("idx_ontology_quality_findings_target", "ontology_quality_findings", ["target_type", "target_id"])

    op.create_table(
        "ontology_change_sets",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ontology_id", sa.Integer(), sa.ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False),
        sa.Column("conversation_id", sa.String(length=100), nullable=True),
        sa.Column("agent_run_id", sa.String(length=100), nullable=True),
        sa.Column("change_type", sa.String(length=80), nullable=True),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("change_payload", JSON_TYPE, nullable=True),
        sa.Column("evidence_refs", JSON_TYPE, nullable=True),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
    )
    op.create_index("idx_ontology_change_sets_ontology", "ontology_change_sets", ["ontology_id", "created_at"])
    op.create_index("idx_ontology_change_sets_conversation", "ontology_change_sets", ["conversation_id"])


def downgrade() -> None:
    op.drop_index("idx_ontology_change_sets_conversation", table_name="ontology_change_sets")
    op.drop_index("idx_ontology_change_sets_ontology", table_name="ontology_change_sets")
    op.drop_table("ontology_change_sets")
    op.drop_index("idx_ontology_quality_findings_target", table_name="ontology_quality_findings")
    op.drop_index("idx_ontology_quality_findings_ontology", table_name="ontology_quality_findings")
    op.drop_table("ontology_quality_findings")
    op.drop_index("idx_ontology_modeling_reports_conversation", table_name="ontology_modeling_reports")
    op.drop_index("idx_ontology_modeling_reports_ontology", table_name="ontology_modeling_reports")
    op.drop_table("ontology_modeling_reports")
    op.drop_index("idx_ontology_field_mappings_entity", table_name="ontology_field_mappings")
    op.drop_index("idx_ontology_field_mappings_source", table_name="ontology_field_mappings")
    op.drop_index("idx_ontology_field_mappings_scope", table_name="ontology_field_mappings")
    op.drop_table("ontology_field_mappings")
    op.drop_index("idx_ontology_relationships_target", table_name="ontology_relationships")
    op.drop_index("idx_ontology_relationships_source", table_name="ontology_relationships")
    op.drop_index("idx_ontology_relationships_ontology", table_name="ontology_relationships")
    op.drop_index("idx_ontology_relationships_project", table_name="ontology_relationships")
    op.drop_table("ontology_relationships")
    op.drop_index("idx_ontology_attributes_entity", table_name="ontology_attributes")
    op.drop_index("idx_ontology_attributes_ontology", table_name="ontology_attributes")
    op.drop_table("ontology_attributes")
    op.drop_index("idx_ontology_entities_domain", table_name="ontology_entities")
    op.drop_index("idx_ontology_entities_ontology", table_name="ontology_entities")
    op.drop_index("idx_ontology_entities_project", table_name="ontology_entities")
    op.drop_table("ontology_entities")
    op.drop_index("idx_ontology_domains_ontology", table_name="ontology_domains")
    op.drop_index("idx_ontology_domains_project", table_name="ontology_domains")
    op.drop_table("ontology_domains")
