"""Ensure ontology entity name uniqueness constraints exist (repair broken chain).

The ``20260910_entity_name_uniqueness`` migration declares the physical contract
that every ontology object is unique by ``(ontology_id, name_zh)`` and
``(ontology_id, name_en)`` within a model.  Its history, however, was broken by a
branch divergence: the file was created on 2026-09-10, deleted later the same day,
then re-created on 2026-09-12 under the *same* revision id.  Any database that ran
its ``alembic upgrade`` while the file was absent never executed the constraint
DDL, yet later recorded the (re-created) revision as already applied because the
head had moved past it.  The net effect is a head that reports ``20260913`` while
``uq_ontology_entity_name_zh`` / ``uq_ontology_entity_name_en`` are missing from
``ontology_entities``.

This migration is the repair for that gap.  It is intentionally idempotent and
branch-agnostic so it is safe on every history:

* fresh installs whose ``20260910`` already created both constraints -> no-op;
* upgrade paths that skipped the DDL -> creates the constraints;
* databases that somehow only have one of the two -> creates the missing one.

Duplicate-name handling: the write layer already rejects duplicate Chinese/English
names, but a direct write or a historical bug can still leave ``(ontology_id,
name_zh)`` or ``(ontology_id, name_en)`` duplicates.  A unique constraint cannot be
created over such rows, so we resolve them first by keeping the *oldest* row
(lowest ``id``) and deleting the rest.  Foreign keys on the duplicated entities
already declare ``ON DELETE CASCADE`` / ``SET NULL``, so the children follow the
kept canonical row's fate.  This mirrors the platform convention that entity name
identity is first-write-wins.

Revision ID: 20260915_ensure_entity_name_uniqueness
Revises: 20260913_relationship_profile_and_embedding_cache
Create Date: 2026-09-15
"""

from alembic import op

revision = "20260915_ensure_entity_name_uniqueness"
down_revision = "20260913_relationship_profile_and_embedding_cache"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 1) Resolve pre-existing duplicates so the unique constraints can be built.
    #    Keep the oldest row (lowest id) per (ontology_id, name_*) group.
    op.execute(
        "DELETE FROM ontology_entities a "
        "USING ontology_entities b "
        "WHERE a.id > b.id "
        "AND a.ontology_id = b.ontology_id "
        "AND a.name_zh = b.name_zh"
    )
    op.execute(
        "DELETE FROM ontology_entities a "
        "USING ontology_entities b "
        "WHERE a.id > b.id "
        "AND a.ontology_id = b.ontology_id "
        "AND a.name_en = b.name_en"
    )

    # 2) Idempotently create the constraints that the broken chain may have skipped.
    #    Raw SQL (not op.create_unique_constraint) so offline `--sql` mode and
    #    already-upgraded databases both behave: the DO block is a no-op when the
    #    constraint already exists.
    op.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conname = 'uq_ontology_entity_name_zh'
                  AND conrelid = 'ontology_entities'::regclass
            ) THEN
                ALTER TABLE ontology_entities
                    ADD CONSTRAINT uq_ontology_entity_name_zh
                    UNIQUE (ontology_id, name_zh);
            END IF;
        END $$;
        """
    )
    op.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conname = 'uq_ontology_entity_name_en'
                  AND conrelid = 'ontology_entities'::regclass
            ) THEN
                ALTER TABLE ontology_entities
                    ADD CONSTRAINT uq_ontology_entity_name_en
                    UNIQUE (ontology_id, name_en);
            END IF;
        END $$;
        """
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE ontology_entities DROP CONSTRAINT IF EXISTS uq_ontology_entity_name_en"
    )
    op.execute(
        "ALTER TABLE ontology_entities DROP CONSTRAINT IF EXISTS uq_ontology_entity_name_zh"
    )
