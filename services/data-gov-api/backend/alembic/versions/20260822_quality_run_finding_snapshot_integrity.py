"""Keep immutable run finding snapshots independent from current findings."""

from alembic import op


revision = "20260822_quality_run_finding_snapshot_integrity"
down_revision = "20260822_quality_run_finding_history"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The original history table was released with an implicit PostgreSQL
    # foreign-key name. Drop it by column/reference rather than relying on a
    # generated name so upgrades work across PostgreSQL versions.
    op.execute(
        """
        DO $$
        DECLARE constraint_name text;
        BEGIN
          SELECT c.conname INTO constraint_name
          FROM pg_constraint c
          JOIN pg_class t ON t.oid = c.conrelid
          JOIN pg_namespace n ON n.oid = t.relnamespace
          WHERE n.nspname = 'public'
            AND t.relname = 'quality_run_findings'
            AND c.contype = 'f'
            AND pg_get_constraintdef(c.oid) LIKE '%governance_quality_findings%';
          IF constraint_name IS NOT NULL THEN
            EXECUTE format(
              'ALTER TABLE public.quality_run_findings DROP CONSTRAINT %I',
              constraint_name
            );
          END IF;
        END $$;
        """
    )


def downgrade() -> None:
    op.create_foreign_key(
        "fk_quality_run_findings_finding",
        "quality_run_findings",
        "governance_quality_findings",
        ["finding_id"],
        ["finding_id"],
        ondelete="CASCADE",
    )
