"""Add structured mapping rule canvas fact source.

Revision ID: 20260623_mapping_rule_canvas_structured_source
Revises: 20260614_ontology_graph_layouts
Create Date: 2026-06-23
"""

from alembic import context, op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260623_mapping_rule_canvas_structured_source"
down_revision = "20260614_ontology_graph_layouts"
branch_labels = None
depends_on = None


JSON_TYPE = postgresql.JSONB(astext_type=sa.Text())


def upgrade() -> None:
    if context.is_offline_mode():
        op.execute(
            """
CREATE TABLE IF NOT EXISTS ontology_mapping_rule_versions (
    id SERIAL PRIMARY KEY,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    ontology_id INTEGER NOT NULL REFERENCES ontology_models(id) ON DELETE CASCADE,
    mapping_definition_id VARCHAR(255) NOT NULL,
    version_no INTEGER NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'draft',
    summary TEXT,
    mapping_type VARCHAR(80),
    graph_snapshot JSONB NOT NULL DEFAULT '{}'::jsonb,
    ir_snapshot JSONB NOT NULL DEFAULT '{}'::jsonb,
    validation_summary JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_by VARCHAR(100),
    created_at TIMESTAMP NOT NULL,
    updated_at TIMESTAMP NOT NULL,
    published_at TIMESTAMP,
    CONSTRAINT uq_mapping_rule_version_no UNIQUE (ontology_id, mapping_definition_id, version_no)
);
CREATE INDEX IF NOT EXISTS idx_mapping_rule_version_project ON ontology_mapping_rule_versions (project_id);
CREATE INDEX IF NOT EXISTS idx_mapping_rule_version_ontology ON ontology_mapping_rule_versions (ontology_id);
CREATE INDEX IF NOT EXISTS idx_mapping_rule_version_mapping ON ontology_mapping_rule_versions (mapping_definition_id);
CREATE INDEX IF NOT EXISTS idx_mapping_rule_version_lookup ON ontology_mapping_rule_versions (project_id, ontology_id, mapping_definition_id, status);

CREATE TABLE IF NOT EXISTS ontology_mapping_rule_nodes (
    id SERIAL PRIMARY KEY,
    rule_version_id INTEGER NOT NULL REFERENCES ontology_mapping_rule_versions(id) ON DELETE CASCADE,
    node_key VARCHAR(255) NOT NULL,
    node_type VARCHAR(64) NOT NULL,
    node_subtype VARCHAR(80),
    title VARCHAR(255),
    description TEXT,
    order_index INTEGER NOT NULL DEFAULT 0,
    source_ref JSONB NOT NULL DEFAULT '{}'::jsonb,
    target_ref JSONB NOT NULL DEFAULT '{}'::jsonb,
    params JSONB NOT NULL DEFAULT '{}'::jsonb,
    enabled BOOLEAN NOT NULL DEFAULT true,
    created_at TIMESTAMP NOT NULL,
    CONSTRAINT uq_mapping_rule_node_key UNIQUE (rule_version_id, node_key)
);
CREATE INDEX IF NOT EXISTS idx_mapping_rule_node_version ON ontology_mapping_rule_nodes (rule_version_id);
CREATE INDEX IF NOT EXISTS idx_mapping_rule_node_type ON ontology_mapping_rule_nodes (node_type);
CREATE INDEX IF NOT EXISTS idx_mapping_rule_node_subtype ON ontology_mapping_rule_nodes (node_subtype);
CREATE INDEX IF NOT EXISTS idx_mapping_rule_node_version_order ON ontology_mapping_rule_nodes (rule_version_id, order_index);

CREATE TABLE IF NOT EXISTS ontology_mapping_rule_edges (
    id SERIAL PRIMARY KEY,
    rule_version_id INTEGER NOT NULL REFERENCES ontology_mapping_rule_versions(id) ON DELETE CASCADE,
    edge_key VARCHAR(255) NOT NULL,
    source_node_key VARCHAR(255) NOT NULL,
    target_node_key VARCHAR(255) NOT NULL,
    edge_type VARCHAR(64) NOT NULL DEFAULT 'main',
    condition_ref JSONB NOT NULL DEFAULT '{}'::jsonb,
    order_index INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMP NOT NULL,
    CONSTRAINT uq_mapping_rule_edge_key UNIQUE (rule_version_id, edge_key)
);
CREATE INDEX IF NOT EXISTS idx_mapping_rule_edge_version ON ontology_mapping_rule_edges (rule_version_id);
CREATE INDEX IF NOT EXISTS idx_mapping_rule_edge_type ON ontology_mapping_rule_edges (edge_type);
CREATE INDEX IF NOT EXISTS idx_mapping_rule_edge_version_order ON ontology_mapping_rule_edges (rule_version_id, order_index);

CREATE TABLE IF NOT EXISTS ontology_mapping_rule_validation_runs (
    id SERIAL PRIMARY KEY,
    rule_version_id INTEGER NOT NULL REFERENCES ontology_mapping_rule_versions(id) ON DELETE CASCADE,
    run_id VARCHAR(100) NOT NULL,
    run_type VARCHAR(32) NOT NULL DEFAULT 'validation',
    status VARCHAR(32) NOT NULL DEFAULT 'completed',
    sample_scope JSONB NOT NULL DEFAULT '{}'::jsonb,
    summary JSONB NOT NULL DEFAULT '{}'::jsonb,
    error_message TEXT,
    created_at TIMESTAMP NOT NULL,
    CONSTRAINT uq_mapping_rule_validation_run_id UNIQUE (run_id)
);
CREATE INDEX IF NOT EXISTS idx_mapping_rule_validation_version ON ontology_mapping_rule_validation_runs (rule_version_id);
CREATE INDEX IF NOT EXISTS idx_mapping_rule_validation_status ON ontology_mapping_rule_validation_runs (status);

CREATE TABLE IF NOT EXISTS ontology_mapping_rule_validation_results (
    id SERIAL PRIMARY KEY,
    run_id VARCHAR(100) NOT NULL REFERENCES ontology_mapping_rule_validation_runs(run_id) ON DELETE CASCADE,
    row_index INTEGER NOT NULL DEFAULT 0,
    source_snapshot JSONB NOT NULL DEFAULT '{}'::jsonb,
    step_outputs JSONB NOT NULL DEFAULT '[]'::jsonb,
    final_value JSONB,
    status VARCHAR(32) NOT NULL DEFAULT 'passed',
    failed_node_key VARCHAR(255),
    message TEXT,
    created_at TIMESTAMP NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_mapping_rule_validation_result_run ON ontology_mapping_rule_validation_results (run_id);
CREATE INDEX IF NOT EXISTS idx_mapping_rule_validation_result_status ON ontology_mapping_rule_validation_results (status);
            """
        )
        return
    inspector = sa.inspect(op.get_bind())
    if "ontology_mapping_rule_versions" in inspector.get_table_names():
        return

    op.create_table(
        "ontology_mapping_rule_versions",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ontology_id", sa.Integer(), sa.ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False),
        sa.Column("mapping_definition_id", sa.String(length=255), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="draft"),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("mapping_type", sa.String(length=80), nullable=True),
        sa.Column("graph_snapshot", JSON_TYPE, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("ir_snapshot", JSON_TYPE, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("validation_summary", JSON_TYPE, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("created_by", sa.String(length=100), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("published_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("ontology_id", "mapping_definition_id", "version_no", name="uq_mapping_rule_version_no"),
    )
    op.create_index("idx_mapping_rule_version_project", "ontology_mapping_rule_versions", ["project_id"])
    op.create_index("idx_mapping_rule_version_ontology", "ontology_mapping_rule_versions", ["ontology_id"])
    op.create_index("idx_mapping_rule_version_mapping", "ontology_mapping_rule_versions", ["mapping_definition_id"])
    op.create_index(
        "idx_mapping_rule_version_lookup",
        "ontology_mapping_rule_versions",
        ["project_id", "ontology_id", "mapping_definition_id", "status"],
    )

    op.create_table(
        "ontology_mapping_rule_nodes",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("rule_version_id", sa.Integer(), sa.ForeignKey("ontology_mapping_rule_versions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("node_key", sa.String(length=255), nullable=False),
        sa.Column("node_type", sa.String(length=64), nullable=False),
        sa.Column("node_subtype", sa.String(length=80), nullable=True),
        sa.Column("title", sa.String(length=255), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("order_index", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("source_ref", JSON_TYPE, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("target_ref", JSON_TYPE, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("params", JSON_TYPE, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("rule_version_id", "node_key", name="uq_mapping_rule_node_key"),
    )
    op.create_index("idx_mapping_rule_node_version", "ontology_mapping_rule_nodes", ["rule_version_id"])
    op.create_index("idx_mapping_rule_node_type", "ontology_mapping_rule_nodes", ["node_type"])
    op.create_index("idx_mapping_rule_node_subtype", "ontology_mapping_rule_nodes", ["node_subtype"])
    op.create_index("idx_mapping_rule_node_version_order", "ontology_mapping_rule_nodes", ["rule_version_id", "order_index"])

    op.create_table(
        "ontology_mapping_rule_edges",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("rule_version_id", sa.Integer(), sa.ForeignKey("ontology_mapping_rule_versions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("edge_key", sa.String(length=255), nullable=False),
        sa.Column("source_node_key", sa.String(length=255), nullable=False),
        sa.Column("target_node_key", sa.String(length=255), nullable=False),
        sa.Column("edge_type", sa.String(length=64), nullable=False, server_default="main"),
        sa.Column("condition_ref", JSON_TYPE, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("order_index", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("rule_version_id", "edge_key", name="uq_mapping_rule_edge_key"),
    )
    op.create_index("idx_mapping_rule_edge_version", "ontology_mapping_rule_edges", ["rule_version_id"])
    op.create_index("idx_mapping_rule_edge_type", "ontology_mapping_rule_edges", ["edge_type"])
    op.create_index("idx_mapping_rule_edge_version_order", "ontology_mapping_rule_edges", ["rule_version_id", "order_index"])

    op.create_table(
        "ontology_mapping_rule_validation_runs",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("rule_version_id", sa.Integer(), sa.ForeignKey("ontology_mapping_rule_versions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("run_id", sa.String(length=100), nullable=False),
        sa.Column("run_type", sa.String(length=32), nullable=False, server_default="validation"),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="completed"),
        sa.Column("sample_scope", JSON_TYPE, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("summary", JSON_TYPE, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("run_id", name="uq_mapping_rule_validation_run_id"),
    )
    op.create_index("idx_mapping_rule_validation_version", "ontology_mapping_rule_validation_runs", ["rule_version_id"])
    op.create_index("idx_mapping_rule_validation_status", "ontology_mapping_rule_validation_runs", ["status"])

    op.create_table(
        "ontology_mapping_rule_validation_results",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("run_id", sa.String(length=100), sa.ForeignKey("ontology_mapping_rule_validation_runs.run_id", ondelete="CASCADE"), nullable=False),
        sa.Column("row_index", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("source_snapshot", JSON_TYPE, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("step_outputs", JSON_TYPE, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("final_value", JSON_TYPE, nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="passed"),
        sa.Column("failed_node_key", sa.String(length=255), nullable=True),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("idx_mapping_rule_validation_result_run", "ontology_mapping_rule_validation_results", ["run_id"])
    op.create_index("idx_mapping_rule_validation_result_status", "ontology_mapping_rule_validation_results", ["status"])


def downgrade() -> None:
    if context.is_offline_mode():
        op.execute("DROP TABLE IF EXISTS ontology_mapping_rule_validation_results;")
        op.execute("DROP TABLE IF EXISTS ontology_mapping_rule_validation_runs;")
        op.execute("DROP TABLE IF EXISTS ontology_mapping_rule_edges;")
        op.execute("DROP TABLE IF EXISTS ontology_mapping_rule_nodes;")
        op.execute("DROP TABLE IF EXISTS ontology_mapping_rule_versions;")
        return
    op.drop_index("idx_mapping_rule_validation_result_status", table_name="ontology_mapping_rule_validation_results")
    op.drop_index("idx_mapping_rule_validation_result_run", table_name="ontology_mapping_rule_validation_results")
    op.drop_table("ontology_mapping_rule_validation_results")
    op.drop_index("idx_mapping_rule_validation_status", table_name="ontology_mapping_rule_validation_runs")
    op.drop_index("idx_mapping_rule_validation_version", table_name="ontology_mapping_rule_validation_runs")
    op.drop_table("ontology_mapping_rule_validation_runs")
    op.drop_index("idx_mapping_rule_edge_version_order", table_name="ontology_mapping_rule_edges")
    op.drop_index("idx_mapping_rule_edge_type", table_name="ontology_mapping_rule_edges")
    op.drop_index("idx_mapping_rule_edge_version", table_name="ontology_mapping_rule_edges")
    op.drop_table("ontology_mapping_rule_edges")
    op.drop_index("idx_mapping_rule_node_version_order", table_name="ontology_mapping_rule_nodes")
    op.drop_index("idx_mapping_rule_node_subtype", table_name="ontology_mapping_rule_nodes")
    op.drop_index("idx_mapping_rule_node_type", table_name="ontology_mapping_rule_nodes")
    op.drop_index("idx_mapping_rule_node_version", table_name="ontology_mapping_rule_nodes")
    op.drop_table("ontology_mapping_rule_nodes")
    op.drop_index("idx_mapping_rule_version_lookup", table_name="ontology_mapping_rule_versions")
    op.drop_index("idx_mapping_rule_version_mapping", table_name="ontology_mapping_rule_versions")
    op.drop_index("idx_mapping_rule_version_ontology", table_name="ontology_mapping_rule_versions")
    op.drop_index("idx_mapping_rule_version_project", table_name="ontology_mapping_rule_versions")
    op.drop_table("ontology_mapping_rule_versions")
