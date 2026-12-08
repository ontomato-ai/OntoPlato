"""Bounded, project-scoped identity migration plans and their source-row proofs."""

import sqlalchemy as sa
from alembic import op

revision = "20261128_identity_migrations"
down_revision = "20261128_platform_identity_uid"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "ontology_identity_migrations",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column(
            "project_id",
            sa.Integer,
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "ontology_id",
            sa.Integer,
            sa.ForeignKey("ontology_models.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "baseline_id",
            sa.Integer,
            sa.ForeignKey("ontology_versions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "revision_id",
            sa.Integer,
            sa.ForeignKey("ontology_revisions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "requested_by", sa.Integer, sa.ForeignKey("users.id", ondelete="SET NULL")
        ),
        sa.Column("fingerprint", sa.String(64), nullable=False, unique=True),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("sources", sa.JSON, nullable=False),
        sa.Column("report", sa.JSON, nullable=False),
        sa.Column("updated_at", sa.DateTime, nullable=False),
    )
    op.create_table(
        "ontology_identity_migration_rows",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column(
            "migration_id",
            sa.Integer,
            sa.ForeignKey("ontology_identity_migrations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("entity", sa.String(255), nullable=False),
        sa.Column("source_row_id", sa.BigInteger, nullable=False),
        sa.Column("old_id", sa.Text),
        sa.Column("new_id", sa.Text),
        sa.Column("old_hash", sa.String(64)),
        sa.Column("new_hash", sa.String(64)),
    )
    for suffix, columns in [
        ("page", ["id"]),
        ("old", ["entity", "old_hash", "new_hash"]),
        ("new", ["entity", "new_hash", "old_hash"]),
    ]:
        op.create_index(
            "ix_identity_migration_" + suffix,
            "ontology_identity_migration_rows",
            ["migration_id", *columns],
        )


def downgrade():
    op.drop_table("ontology_identity_migration_rows")
    op.drop_table("ontology_identity_migrations")
