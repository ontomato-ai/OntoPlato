"""Cover model-declared single-column indexes omitted by earlier migrations."""

from alembic import op


revision = "20260820_schema_index_contract"
down_revision = "20260820_ontology_manager_control_plane"
branch_labels = None
depends_on = None


INDEXES = (
    ("ix_ontology_application_bindings_ontology_version_id", "ontology_application_bindings", ("ontology_version_id",)),
    ("ix_ontology_application_bindings_status", "ontology_application_bindings", ("status",)),
    ("ix_ontology_application_binding_audits_ontology_version_id", "ontology_application_binding_audits", ("ontology_version_id",)),
    ("ix_ontology_app_blueprints_status", "ontology_app_blueprints", ("status",)),
    ("ix_ontology_app_blueprint_versions_status", "ontology_app_blueprint_versions", ("status",)),
    ("ix_ontology_capability_invocations_conversation_id", "ontology_capability_invocations", ("conversation_id",)),
    ("ix_ontology_function_versions_project_id", "ontology_function_versions", ("project_id",)),
    ("ix_ontology_function_versions_ontology_id", "ontology_function_versions", ("ontology_id",)),
    ("ix_ontology_function_versions_entity_id", "ontology_function_versions", ("entity_id",)),
    ("ix_ontology_function_versions_restored_from_version_id", "ontology_function_versions", ("restored_from_version_id",)),
    ("ix_ontology_function_codegen_jobs_function_id", "ontology_function_codegen_jobs", ("function_id",)),
    ("ix_ontology_function_codegen_jobs_project_id", "ontology_function_codegen_jobs", ("project_id",)),
    ("ix_ontology_function_codegen_jobs_ontology_id", "ontology_function_codegen_jobs", ("ontology_id",)),
    ("ix_ontology_function_codegen_jobs_entity_id", "ontology_function_codegen_jobs", ("entity_id",)),
    ("ix_ontology_function_codegen_jobs_ontology_revision_id", "ontology_function_codegen_jobs", ("ontology_revision_id",)),
    ("ix_ontology_function_codegen_jobs_result_version_id", "ontology_function_codegen_jobs", ("result_version_id",)),
    ("ix_ontology_function_codegen_jobs_celery_task_id", "ontology_function_codegen_jobs", ("celery_task_id",)),
)


def upgrade() -> None:
    for index_name, table_name, columns in INDEXES:
        op.create_index(index_name, table_name, list(columns))


def downgrade() -> None:
    for index_name, table_name, _columns in reversed(INDEXES):
        op.drop_index(index_name, table_name=table_name)

