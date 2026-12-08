"""Rename legacy harness-draft ontology namespaces to stable project names.

The first structured ontology write created by the Harness agent used
``project_{id}_harness_draft`` as its namespace.  That name leaked the
transient "draft" stage into a stable identity that survives publishing,
so published registries still read ``project_6_harness_draft`` today.
Rename existing rows to the canonical ``project_{id}_ontology`` spelling
used by the manual workspace path, keeping other namespaces untouched.
"""

from alembic import op


revision = "20260826_ontology_namespace_harness_draft_rename"
down_revision = "20260826_mapping_rule_source_binding"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE ontology_models
           SET namespace = regexp_replace(namespace, '_harness_draft$', '_ontology')
         WHERE namespace LIKE '%_harness_draft'
        """
    )


def downgrade() -> None:
    # Intentionally no-op: rows created through the manual workspace path also
    # use the canonical ``project_{id}_ontology`` spelling, so a mechanical
    # reverse rename would corrupt namespaces that never contained the
    # harness-draft suffix.  The forward rename is the authoritative repair.
    pass
