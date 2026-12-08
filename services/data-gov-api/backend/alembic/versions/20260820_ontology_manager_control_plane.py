"""Add ontology manager consumer, blueprint and invocation control-plane facts."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260820_ontology_manager_control_plane"
down_revision = "20260820_function_version_hash_lifecycle"
branch_labels = None
depends_on = None

JSON_TYPE = postgresql.JSONB(astext_type=sa.Text())


def _json_default(value: str) -> sa.TextClause:
    return sa.text(f"'{value}'::jsonb")


def upgrade() -> None:
    # The two blueprint pointers form a cycle with blueprint_versions.  Create
    # the tables first, then add both foreign keys once both sides exist.
    op.create_table(
        "ontology_application_bindings",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ontology_id", sa.Integer(), sa.ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ontology_version_id", sa.Integer(), sa.ForeignKey("ontology_versions.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("mapping_bundle_id", sa.Integer(), sa.ForeignKey("ontology_mapping_bundles.id", ondelete="SET NULL"), nullable=True),
        sa.Column("consumer_key", sa.String(length=200), nullable=False),
        sa.Column("display_name", sa.String(length=200), nullable=False),
        sa.Column("consumer_type", sa.String(length=64), nullable=False, server_default="application"),
        sa.Column("environment_key", sa.String(length=100), nullable=False, server_default="default"),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="active"),
        sa.Column("metadata_json", JSON_TYPE, nullable=False, server_default=_json_default("{}")),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("updated_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("project_id", "consumer_key", "environment_key", name="uq_ontology_application_binding_identity"),
    )
    op.create_index("idx_ontology_application_bindings_project", "ontology_application_bindings", ["project_id"])
    op.create_index("idx_ontology_application_bindings_ontology", "ontology_application_bindings", ["ontology_id"])
    op.create_index("idx_ontology_application_bindings_version", "ontology_application_bindings", ["ontology_version_id", "status"])
    op.create_index("idx_ontology_application_bindings_mapping", "ontology_application_bindings", ["mapping_bundle_id"])

    op.create_table(
        "ontology_application_binding_audits",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("binding_id", sa.Integer(), sa.ForeignKey("ontology_application_bindings.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ontology_id", sa.Integer(), sa.ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ontology_version_id", sa.Integer(), sa.ForeignKey("ontology_versions.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        sa.Column("details", JSON_TYPE, nullable=False, server_default=_json_default("{}")),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("idx_ontology_application_binding_audits_binding", "ontology_application_binding_audits", ["binding_id"])
    op.create_index("idx_ontology_application_binding_audits_project", "ontology_application_binding_audits", ["project_id"])
    op.create_index("idx_ontology_application_binding_audits_ontology", "ontology_application_binding_audits", ["ontology_id"])
    op.create_index("idx_ontology_binding_audit_version", "ontology_application_binding_audits", ["ontology_version_id", "created_at"])

    op.create_table(
        "ontology_app_blueprints",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ontology_id", sa.Integer(), sa.ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False),
        sa.Column("blueprint_key", sa.String(length=200), nullable=False),
        sa.Column("display_name", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="draft"),
        sa.Column("draft_version_id", sa.Integer(), nullable=True),
        sa.Column("published_version_id", sa.Integer(), nullable=True),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("updated_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("project_id", "blueprint_key", name="uq_ontology_app_blueprint_key"),
    )
    op.create_index("idx_ontology_app_blueprints_project", "ontology_app_blueprints", ["project_id"])
    op.create_index("idx_ontology_app_blueprints_ontology", "ontology_app_blueprints", ["ontology_id"])
    op.create_index("idx_ontology_app_blueprint_scope", "ontology_app_blueprints", ["project_id", "ontology_id", "status"])

    op.create_table(
        "ontology_app_blueprint_versions",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("blueprint_id", sa.Integer(), sa.ForeignKey("ontology_app_blueprints.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ontology_id", sa.Integer(), sa.ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ontology_version_id", sa.Integer(), sa.ForeignKey("ontology_versions.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("definition", JSON_TYPE, nullable=False, server_default=_json_default("{}")),
        sa.Column("content_hash", sa.String(length=128), nullable=False),
        sa.Column("change_summary", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="draft"),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("published_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("published_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("blueprint_id", "version_no", name="uq_ontology_app_blueprint_version_no"),
    )
    op.create_index("idx_ontology_app_blueprint_versions_blueprint", "ontology_app_blueprint_versions", ["blueprint_id"])
    op.create_index("idx_ontology_app_blueprint_versions_project", "ontology_app_blueprint_versions", ["project_id"])
    op.create_index("idx_ontology_app_blueprint_versions_ontology", "ontology_app_blueprint_versions", ["ontology_id"])
    op.create_index("idx_ontology_app_blueprint_versions_version", "ontology_app_blueprint_versions", ["ontology_version_id"])
    op.create_index("idx_ontology_app_blueprint_versions_scope", "ontology_app_blueprint_versions", ["project_id", "ontology_id", "ontology_version_id"])
    op.create_foreign_key(
        "fk_ontology_app_blueprints_draft_version",
        "ontology_app_blueprints",
        "ontology_app_blueprint_versions",
        ["draft_version_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_ontology_app_blueprints_published_version",
        "ontology_app_blueprints",
        "ontology_app_blueprint_versions",
        ["published_version_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("idx_ontology_app_blueprints_draft_version", "ontology_app_blueprints", ["draft_version_id"])
    op.create_index("idx_ontology_app_blueprints_published_version", "ontology_app_blueprints", ["published_version_id"])

    op.create_table(
        "ontology_capability_invocations",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ontology_id", sa.Integer(), sa.ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ontology_version_id", sa.Integer(), sa.ForeignKey("ontology_versions.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("entity_id", sa.Integer(), sa.ForeignKey("ontology_entities.id", ondelete="SET NULL"), nullable=True),
        sa.Column("capability_kind", sa.String(length=32), nullable=False),
        sa.Column("capability_key", sa.String(length=200), nullable=False),
        sa.Column("source_consumer_key", sa.String(length=200), nullable=True),
        sa.Column("execution_id", sa.String(length=160), nullable=True),
        sa.Column("idempotency_key", sa.String(length=256), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("success", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("request_summary", JSON_TYPE, nullable=False, server_default=_json_default("{}")),
        sa.Column("result_summary", JSON_TYPE, nullable=False, server_default=_json_default("{}")),
        sa.Column("error_code", sa.String(length=100), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("conversation_id", sa.String(length=100), nullable=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("idx_ontology_capability_invocations_project", "ontology_capability_invocations", ["project_id"])
    op.create_index("idx_ontology_capability_invocations_ontology", "ontology_capability_invocations", ["ontology_id"])
    op.create_index("idx_ontology_capability_invocations_version", "ontology_capability_invocations", ["ontology_version_id"])
    op.create_index("idx_ontology_capability_invocations_entity", "ontology_capability_invocations", ["entity_id"])
    op.create_index("idx_ontology_capability_invocations_consumer", "ontology_capability_invocations", ["source_consumer_key"])
    op.create_index("idx_ontology_capability_invocations_execution", "ontology_capability_invocations", ["execution_id"])
    op.create_index("idx_ontology_capability_invocations_idempotency", "ontology_capability_invocations", ["idempotency_key"])
    op.create_index("idx_ontology_capability_invocations_status", "ontology_capability_invocations", ["status"])
    op.create_index("idx_ontology_capability_invocation_lookup", "ontology_capability_invocations", ["project_id", "ontology_id", "ontology_version_id", "created_at"])
    op.create_index("idx_ontology_capability_invocation_capability", "ontology_capability_invocations", ["ontology_id", "capability_kind", "capability_key", "created_at"])


def downgrade() -> None:
    op.drop_index("idx_ontology_capability_invocation_capability", table_name="ontology_capability_invocations")
    op.drop_index("idx_ontology_capability_invocation_lookup", table_name="ontology_capability_invocations")
    for name in (
        "idx_ontology_capability_invocations_status",
        "idx_ontology_capability_invocations_idempotency",
        "idx_ontology_capability_invocations_execution",
        "idx_ontology_capability_invocations_consumer",
        "idx_ontology_capability_invocations_entity",
        "idx_ontology_capability_invocations_version",
        "idx_ontology_capability_invocations_ontology",
        "idx_ontology_capability_invocations_project",
    ):
        op.drop_index(name, table_name="ontology_capability_invocations")
    op.drop_table("ontology_capability_invocations")
    op.drop_index("idx_ontology_app_blueprints_published_version", table_name="ontology_app_blueprints")
    op.drop_index("idx_ontology_app_blueprints_draft_version", table_name="ontology_app_blueprints")
    op.drop_constraint("fk_ontology_app_blueprints_published_version", "ontology_app_blueprints", type_="foreignkey")
    op.drop_constraint("fk_ontology_app_blueprints_draft_version", "ontology_app_blueprints", type_="foreignkey")
    for name in (
        "idx_ontology_app_blueprint_versions_scope",
        "idx_ontology_app_blueprint_versions_version",
        "idx_ontology_app_blueprint_versions_ontology",
        "idx_ontology_app_blueprint_versions_project",
        "idx_ontology_app_blueprint_versions_blueprint",
    ):
        op.drop_index(name, table_name="ontology_app_blueprint_versions")
    op.drop_table("ontology_app_blueprint_versions")
    op.drop_index("idx_ontology_app_blueprint_scope", table_name="ontology_app_blueprints")
    op.drop_index("idx_ontology_app_blueprints_ontology", table_name="ontology_app_blueprints")
    op.drop_index("idx_ontology_app_blueprints_project", table_name="ontology_app_blueprints")
    op.drop_table("ontology_app_blueprints")
    for name in (
        "idx_ontology_binding_audit_version",
        "idx_ontology_application_binding_audits_ontology",
        "idx_ontology_application_binding_audits_project",
        "idx_ontology_application_binding_audits_binding",
    ):
        op.drop_index(name, table_name="ontology_application_binding_audits")
    op.drop_table("ontology_application_binding_audits")
    for name in (
        "idx_ontology_application_bindings_mapping",
        "idx_ontology_application_bindings_version",
        "idx_ontology_application_bindings_ontology",
        "idx_ontology_application_bindings_project",
    ):
        op.drop_index(name, table_name="ontology_application_bindings")
    op.drop_table("ontology_application_bindings")
