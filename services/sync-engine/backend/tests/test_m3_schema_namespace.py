import pytest
from fastapi import HTTPException

from app import main
from app.publication.contracts import recompute_publication_plan_checksum
from app.targets.m3.mql import M3MQLContract


def _plan():
    return recompute_publication_plan_checksum({
        "contract": "data-sync-plan/v1",
        "project_id": 42,
        "release_scope": {"scope_type": "full"},
        "ontology": {
            "ontology_id": 9,
            "publish_namespace": "TX-zhangyj",
            "classes": [{
                "class_name": "terminal_model",
                "attributes": [{
                    "attr_key": "model_code",
                    "field_name": "model_code",
                    "data_type": "bigint",
                }],
            }],
            "relationships": [],
        },
        "mapping": {"contract": "mapping-ir-bundle/v1", "rules": []},
        "sources": [],
        "quality_policy": {},
    })


@pytest.fixture(autouse=True)
def _target(monkeypatch):
    monkeypatch.setattr(main, "get_target_detail", lambda *_args: {"id": 8})


@pytest.mark.asyncio
async def test_structure_preview_reads_the_write_namespace_and_detects_existing_type(monkeypatch):
    plan = _plan()
    namespace = M3MQLContract(plan).namespace

    async def read_schema(target, path, params):
        assert params == {"id": f"/{namespace}"}
        return {"status": "ok", "message": [{
            "name": f"/{namespace}/terminal_model",
            "fieldsObj": [
                {"name": "id", "ftype": "varchar"},
                {"name": "model_code", "ftype": "varchar"},
            ],
        }]}

    monkeypatch.setattr(main, "m3_get_json", read_schema)
    preview = await main.build_ontology_preview(42, publication_plan=plan, target_id=8)

    assert preview["namespace"] == namespace
    assert preview["summary"]["added_class_count"] == 0
    assert preview["type_mismatches"][0]["field_name"] == "model_code"
    assert preview["type_mismatches"][0]["local_type"] == "bigint"
    assert preview["type_mismatches"][0]["remote_type"] == "varchar"
    with pytest.raises(HTTPException) as caught:
        await main.execute_ontology_structure_sync(42, target_id=8, publication_plan=plan)
    assert caught.value.detail["code"] == "m3_schema_type_mismatch"


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [
    "M3 请求超时",
    "HTTP 403 permission denied",
    "class /unrelated not exists",
])
async def test_schema_read_errors_do_not_become_an_empty_target(monkeypatch, error):
    async def read_schema(*_args, **_kwargs):
        raise RuntimeError(error)

    monkeypatch.setattr(main, "m3_get_json", read_schema)
    with pytest.raises(HTTPException) as caught:
        await main.fetch_remote_schema(42, "TX-zhangyj", target_id=8)
    assert caught.value.status_code == 502
    assert caught.value.detail["code"] == "m3_schema_read_failed"


@pytest.mark.asyncio
@pytest.mark.parametrize("root_names, root_error, blocked", [
    (["/other_namespace"], None, False),
    (["/tx_zhangyj"], None, True),
    ([], "HTTP 403 permission denied", True),
])
async def test_missing_namespace_is_only_new_when_root_listing_confirms_absence(
    monkeypatch, root_names, root_error, blocked,
):
    calls = []

    async def read_schema(target, path, params):
        calls.append(params["id"])
        if params["id"] != "/":
            raise RuntimeError("HTTP 500 [QueryDo]: class /tx_zhangyj not exists .")
        if root_error:
            raise RuntimeError(root_error)
        return {"status": "ok", "message": [{"name": name} for name in root_names]}

    monkeypatch.setattr(main, "m3_get_json", read_schema)
    if blocked:
        with pytest.raises(HTTPException) as caught:
            await main.fetch_remote_schema(42, "TX-zhangyj", target_id=8)
        assert caught.value.status_code == 502
    else:
        assert await main.fetch_remote_schema(42, "TX-zhangyj", target_id=8) == ([], [])
    assert calls == ["/tx_zhangyj", "/"]


@pytest.mark.asyncio
async def test_relation_readback_uses_the_normalized_namespace(monkeypatch):
    async def read_schema(target, path, params):
        assert params == {"id": "/tx_zhangyj"}
        return {"status": "ok", "message": [{
            "name": "/tx_zhangyj/terminal",
            "relation": {"connects": {}},
        }]}

    monkeypatch.setattr(main, "m3_get_json", read_schema)
    result = await main.validate_remote_relation_types_after_structure_sync(
        "http://m3.test", "unused", "TX-zhangyj", ["connects"], target={"id": 8},
    )
    assert result["verified"] is True
    assert result["matched"] == 1


@pytest.mark.asyncio
async def test_malformed_root_listing_cannot_confirm_a_new_namespace(monkeypatch):
    async def read_schema(target, path, params):
        if params["id"] == "/":
            return {"status": "ok"}
        raise RuntimeError("class /tx_zhangyj not exists .")

    monkeypatch.setattr(main, "m3_get_json", read_schema)
    with pytest.raises(HTTPException) as caught:
        await main.fetch_remote_schema(42, "TX-zhangyj", target_id=8)
    assert caught.value.status_code == 502


@pytest.mark.asyncio
async def test_class_preview_queries_the_physical_namespace(monkeypatch):
    monkeypatch.setattr(main, "get_project_m3_target", lambda *_args: {"id": 8})
    monkeypatch.setattr(main, "resolve_preview_namespace", lambda *_args, **_kwargs: {"name": "TX-zhangyj"})

    async def read_schema(target, path, params):
        assert params == {"id": "/tx_zhangyj"}
        return {"status": "ok", "message": []}

    monkeypatch.setattr(main, "m3_get_json", read_schema)
    result = await main.m3_preview_classes(42, namespace_id=3)
    assert "error" not in result.data
    assert result.data["namespace"] == "tx_zhangyj"


@pytest.mark.asyncio
async def test_structure_sync_cannot_report_completed_after_failed_readback(monkeypatch):
    async def preview(*_args, **_kwargs):
        return {
            "namespace": "tx_zhangyj", "summary": {}, "content": {
                "namespace": "create class if not exists /tx_zhangyj()",
                "class_creates": [], "relationships": [],
                "relationship_types": ["connects"],
            },
        }

    async def resolve(*_args, **_kwargs):
        return True, "ok", "unused", "http://m3.test"

    async def write(*_args, **_kwargs):
        return {"status": "ok"}

    async def verify(*_args, **_kwargs):
        return {"verified": False, "checked": 1, "matched": 0, "missing": ["connects"]}

    monkeypatch.setattr(main, "build_ontology_preview", preview)
    monkeypatch.setattr(main, "resolve_m3_target", resolve)
    monkeypatch.setattr(main, "m3_request", write)
    monkeypatch.setattr(main, "validate_remote_relation_types_after_structure_sync", verify)
    monkeypatch.setattr(main, "create_remote_operation", lambda **kwargs: {
        "id": 1, "operation_code": "test", "operation_type": kwargs["operation_type"],
        "error_message": kwargs.get("error_message"),
    })
    result = await main.execute_ontology_structure_sync(42, target_id=8, publication_plan=_plan())
    assert result["status"] == "failed"
    assert "connects" in result["error_message"]
