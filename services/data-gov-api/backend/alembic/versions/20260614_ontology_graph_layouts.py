"""Add structured ontology graph layout projection.

Revision ID: 20260614_ontology_graph_layouts
Revises: 20260612_ontology_validation_fields
Create Date: 2026-06-14
"""

from alembic import context, op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260614_ontology_graph_layouts"
down_revision = "20260612_ontology_validation_fields"
branch_labels = None
depends_on = None


JSON_TYPE = postgresql.JSONB(astext_type=sa.Text())


def upgrade() -> None:
    if context.is_offline_mode():
        op.execute(
            """
CREATE TABLE IF NOT EXISTS ontology_graph_layouts (
    id SERIAL PRIMARY KEY,
    ontology_id INTEGER NOT NULL REFERENCES ontology_models(id) ON DELETE CASCADE,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    view_key VARCHAR(100) NOT NULL DEFAULT 'default',
    node_positions JSONB DEFAULT '{}'::jsonb,
    viewport JSONB DEFAULT '{}'::jsonb,
    created_at TIMESTAMP,
    updated_at TIMESTAMP,
    CONSTRAINT uq_ontology_graph_layout_view UNIQUE (ontology_id, view_key)
);
CREATE INDEX IF NOT EXISTS idx_ontology_graph_layouts_project ON ontology_graph_layouts (project_id);
CREATE INDEX IF NOT EXISTS idx_ontology_graph_layouts_ontology ON ontology_graph_layouts (ontology_id);
            """
        )
        return
    inspector = sa.inspect(op.get_bind())
    if "ontology_graph_layouts" in inspector.get_table_names():
        return

    op.create_table(
        "ontology_graph_layouts",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("ontology_id", sa.Integer(), sa.ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("view_key", sa.String(length=100), nullable=False, server_default="default"),
        sa.Column("node_positions", JSON_TYPE, nullable=True, server_default=sa.text("'{}'::jsonb")),
        sa.Column("viewport", JSON_TYPE, nullable=True, server_default=sa.text("'{}'::jsonb")),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("ontology_id", "view_key", name="uq_ontology_graph_layout_view"),
    )
    op.create_index("idx_ontology_graph_layouts_project", "ontology_graph_layouts", ["project_id"])
    op.create_index("idx_ontology_graph_layouts_ontology", "ontology_graph_layouts", ["ontology_id"])


def downgrade() -> None:
    if context.is_offline_mode():
        op.execute("DROP TABLE IF EXISTS ontology_graph_layouts;")
        return
    inspector = sa.inspect(op.get_bind())
    if "ontology_graph_layouts" not in inspector.get_table_names():
        return
    op.drop_index("idx_ontology_graph_layouts_ontology", table_name="ontology_graph_layouts")
    op.drop_index("idx_ontology_graph_layouts_project", table_name="ontology_graph_layouts")
    op.drop_table("ontology_graph_layouts")
