from pathlib import Path

import asyncio
import pytest


APP_ROOT = Path(__file__).resolve().parents[1] / "app"


def test_api_models_are_not_defined_in_main_module():
    main_source = (APP_ROOT / "main.py").read_text(encoding="utf-8")
    schema_source = (APP_ROOT / "api" / "schemas.py").read_text(encoding="utf-8")

    assert "class BaseResponse" not in main_source
    assert "class ReleaseBatchPayload" not in main_source
    assert "class BaseResponse" in schema_source
    assert "class ReleaseBatchPayload" in schema_source


def test_main_uses_fastapi_lifespan_instead_of_event_decorators():
    main_source = (APP_ROOT / "main.py").read_text(encoding="utf-8")

    assert "@app.on_event" not in main_source
    assert "build_lifespan" in main_source


def test_postgres_runtime_is_owned_by_persistence_module():
    main_source = (APP_ROOT / "main.py").read_text(encoding="utf-8")
    runtime_source = (
        APP_ROOT / "persistence" / "runtime.py"
    ).read_text(encoding="utf-8")

    assert "_POSTGRES_RUNTIME" not in main_source
    assert "def postgres_runtime" not in main_source
    assert "def postgres_runtime" in runtime_source
    assert "PostgresRuntime" in runtime_source


def test_startup_does_not_migrate_legacy_runtime_payloads():
    main_source = (APP_ROOT / "main.py").read_text(encoding="utf-8")

    assert "migrate_publish_target_auth_secrets" not in main_source
    assert "migrate_release_runtime_secrets" not in main_source


def test_publication_pipeline_exposes_only_the_scoped_identity_conflict_policy():
    from inspect import signature

    from app.manual_exports.pipeline import execute_mql_export
    from app.pipeline.orchestrator import PipelineOrchestrator
    from app.release_pipeline import execute_publication_target

    main_source = (APP_ROOT / "main.py").read_text(encoding="utf-8")
    assert "allow_partial_data_sync" not in main_source
    assert "identity_conflict_policy" in main_source
    assert "identity_conflict_policy" in signature(PipelineOrchestrator.execute).parameters
    assert "identity_conflict_policy" in signature(execute_publication_target).parameters
    assert "identity_conflict_policy" in signature(execute_mql_export).parameters


def test_record_decoding_and_target_secrets_are_not_defined_in_main():
    main_source = (APP_ROOT / "main.py").read_text(encoding="utf-8")
    records_source = (
        APP_ROOT / "persistence" / "records.py"
    ).read_text(encoding="utf-8")
    secrets_source = (
        APP_ROOT / "targets" / "secrets.py"
    ).read_text(encoding="utf-8")

    assert "def row_to_dict" not in main_source
    assert "def encrypt_target_auth_config" not in main_source
    assert "def redact_secret_values" not in main_source
    assert "def row_to_dict" in records_source
    assert "def encrypt_target_auth_config" in secrets_source
    assert "def redact_secret_values" in secrets_source


def test_main_does_not_expose_placeholder_success_apis():
    main_source = (APP_ROOT / "main.py").read_text(encoding="utf-8")
    placeholder_paths = (
        "/api/v1/application/changes",
        "/api/v1/application/pending-changes",
        "/api/v1/application/cdc-events",
        "/api/v1/application/data-preview",
        "/api/v1/application/artifact-status",
        "/api/v1/application/preview-sync-sql",
        "/api/v1/application/apis",
        "/api/v1/application/exports",
        "/api/v1/application/subscriptions",
        "/api/v1/application/data-applications",
        "/api/v1/application/ontology-sync/remote/classes",
        "/api/v1/application/ontology-sync/remote/relations",
        "/api/v1/application/m3/data/classes",
        "/api/v1/application/m3/data/relations",
        "/api/v1/application/ontology-sync/jsonrule/clear-preview",
    )

    for path in placeholder_paths:
        assert path not in main_source
    assert "application_not_implemented" not in main_source
    assert "project_not_implemented" not in main_source
    assert "namespace_not_implemented" not in main_source


def test_manual_export_http_and_worker_lifecycle_are_owned_by_the_manual_export_package():
    main_source = (APP_ROOT / "main.py").read_text(encoding="utf-8")
    service_source = (
        APP_ROOT / "manual_exports" / "service.py"
    ).read_text(encoding="utf-8")
    router_source = (
        APP_ROOT / "manual_exports" / "router.py"
    ).read_text(encoding="utf-8")

    assert "def manual_export_worker" not in main_source
    assert "def recover_interrupted_manual_exports" not in main_source
    assert '@app.get("/api/v1/application/manual-export/history")' not in main_source
    assert '@app.post("/api/v1/application/manual-export/generate"' not in main_source
    assert "async def manual_export_worker" in service_source
    assert "def recover_interrupted_manual_exports" in service_source
    assert 'router.get("/history")' in router_source
    assert 'router.post("/generate"' in router_source
    assert 'router.get("/{record_id}")' not in router_source
    assert "async def manual_export_download(record_id: int, file_key: str, project_id: int)" in router_source
    assert "async def manual_export_archive(record_id: int, project_id: int)" in router_source
    assert "async def manual_export_archive_head(record_id: int, project_id: int)" in router_source
    assert "build_manual_export_archive" in service_source
    # The filesystem-artifact migration removed the old encrypted request columns.
    # Failure/cancel paths must use the current manual_export_records contract.
    assert "auth_header_encrypted" not in service_source
    assert "auth_header_encrypted" not in router_source


def test_m3_protocol_compilers_are_not_defined_in_main_module():
    main_source = (APP_ROOT / "main.py").read_text(encoding="utf-8")
    schema_source = (
        APP_ROOT / "targets" / "m3" / "schema.py"
    ).read_text(encoding="utf-8")
    preview_source = (
        APP_ROOT / "targets" / "m3" / "preview.py"
    ).read_text(encoding="utf-8")

    schema_functions = (
        "build_schema_ddl",
        "render_schema_mql",
        "build_create_namespace_mql",
        "build_create_class_mql",
        "build_add_class_field_mql",
        "build_create_edge_mql",
    )
    preview_functions = (
        "build_m3_relation_match_mql",
        "extract_relation_sample_from_mql",
        "m3_relation_edge_matches_payload",
    )

    for function_name in (*schema_functions, *preview_functions):
        assert f"def {function_name}(" not in main_source
    for function_name in schema_functions:
        assert f"def {function_name}(" in schema_source
    for function_name in preview_functions:
        assert f"def {function_name}(" in preview_source


def test_smartqa_jsonrule_protocol_is_not_defined_in_main_module():
    main_source = (APP_ROOT / "main.py").read_text(encoding="utf-8")
    jsonrule_source = (
        APP_ROOT / "targets" / "smartqa" / "jsonrule.py"
    ).read_text(encoding="utf-8")

    assert "def build_jsonrule_from_snapshot(" not in main_source
    assert "def build_jsonrule_from_snapshot(" in jsonrule_source


def test_passthrough_artifact_protocol_is_fully_removed():
    """透传模式已下线（2026-10-10）：源库产物拉取链路（SmartQAArtifactClient）
    与命名空间绑定/产物身份校验函数一并删除，不再有第二个产物协议入口。"""
    main_source = (APP_ROOT / "main.py").read_text(encoding="utf-8")
    jsonrule_source = (
        APP_ROOT / "targets" / "smartqa" / "jsonrule.py"
    ).read_text(encoding="utf-8")

    assert "SmartQAArtifactClient" not in main_source
    assert "HostArtifactClient" not in main_source
    assert not (APP_ROOT / "targets" / "smartqa" / "artifacts.py").exists()
    assert "bind_passthrough_jsonrule_namespace" not in jsonrule_source
    assert "validate_passthrough_artifact_identity" not in jsonrule_source


def test_smartqa_semantic_protocol_is_not_defined_in_main_module():
    main_source = (APP_ROOT / "main.py").read_text(encoding="utf-8")
    semantics_source = (
        APP_ROOT / "targets" / "smartqa" / "semantics.py"
    ).read_text(encoding="utf-8")

    for function_name in (
        "smartqa_semantic_contract",
        "compile_smartqa_semantic_payload",
        "compare_semantics_with_smartqa",
        "publish_semantics_to_smartqa",
        "pull_semantics_from_smartqa",
    ):
        assert f"def {function_name}(" not in main_source
        assert f"def {function_name}(" in semantics_source or f"async def {function_name}(" in semantics_source
    assert "get_project_smartqa_target(" not in semantics_source
    assert "app.main" not in semantics_source


@pytest.mark.asyncio
async def test_lifespan_initializes_recovers_and_cancels_workers():
    from app.lifecycle import build_lifespan

    events: list[str] = []
    started = asyncio.Event()

    async def worker() -> None:
        events.append("worker_started")
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            events.append("worker_stopped")

    lifespan = build_lifespan(
        initialize=lambda: events.append("initialized"),
        recoveries=(lambda: events.append("recovered"),),
        worker_factories=lambda: (worker,),
    )

    async with lifespan(None):
        await asyncio.wait_for(started.wait(), timeout=1)
        assert events == ["initialized", "recovered", "worker_started"]

    assert events[-1] == "worker_stopped"
