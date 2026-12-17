"""Retire incomparable legacy scores on report rows; leave frozen release bundles alone."""

from alembic import op
import sqlalchemy as sa

revision = "20261130_principle_history"
down_revision = "20261130_ontology_layer_tags"
branch_labels = None
depends_on = None


def upgrade():
    from services.ontology_principle_history import retire_legacy_score

    db = op.get_bind()
    reports = sa.table(
        "ontology_modeling_reports",
        sa.column("id", sa.Integer),
        sa.column("report_payload", sa.JSON),
    )
    last_id = 0
    while True:
        batch = db.execute(
            sa.select(reports.c.id, reports.c.report_payload)
            .where(reports.c.id > last_id)
            .order_by(reports.c.id)
            .limit(200)
        ).all()
        if not batch:
            break
        for row_id, old in batch:
            new = retire_legacy_score(old)
            if new is not old:
                db.execute(
                    reports.update()
                    .where(reports.c.id == row_id)
                    .values(report_payload=new)
                )
            last_id = row_id


def downgrade():
    # Observations and historical scores must not silently regain authority on rollback.
    # The original assessment is retained in legacy_principle_assessment.
    pass
