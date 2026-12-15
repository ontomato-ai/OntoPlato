"""Enforce ontology entity name uniqueness within a model.

Ontology objects were only guarded by ``uq_ontology_entity_key`` on
``(ontology_id, entity_key)``.  The tool adapter already rejects duplicate
Chinese/English names at write time, but a direct write or a bug could still
persist two objects with the same ``name_zh`` or the same ``name_en`` under
different ``entity_key`` — which surfaces later as confusing "two 合同 objects"
in the UI and M3.  Add DB-level unique constraints so the physical contract
matches the write-side validation.

English-name case folding is handled at the write layer (``casefold()``), so the
DB constraint here is case-sensitive and only blocks exact duplicates.

Revision ID: 20260910_entity_name_uniqueness
Revises: 20260910_add_goal_stage
Create Date: 2026-09-10
"""

import sqlalchemy as sa
from alembic import op

revision = "20260910_entity_name_uniqueness"
down_revision = "20260910_add_goal_stage"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_unique_constraint(
        "uq_ontology_entity_name_zh",
        "ontology_entities",
        ["ontology_id", "name_zh"],
    )
    op.create_unique_constraint(
        "uq_ontology_entity_name_en",
        "ontology_entities",
        ["ontology_id", "name_en"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "uq_ontology_entity_name_en", "ontology_entities", type_="unique"
    )
    op.drop_constraint(
        "uq_ontology_entity_name_zh", "ontology_entities", type_="unique"
    )
