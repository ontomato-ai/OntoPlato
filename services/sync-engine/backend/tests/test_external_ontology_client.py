import httpx
import pytest


@pytest.mark.asyncio
async def test_external_ontology_client_preserves_structured_host_blocker(monkeypatch):
    from app.targets.smartqa import external_ontology

    detail = {
        "code": "external_ontology_delete_blocked",
        "blockers": [{"identity": "relationship:places", "impact": {"rule_node_count": 2}}],
    }

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(409, json={"detail": detail})

    monkeypatch.setattr(external_ontology.settings, "MAIN_BACKEND_API_BASE", "http://backend/api/v1")
    monkeypatch.setattr(external_ontology.settings, "DATA_SYNC_INTERNAL_TOKEN", "token")
    real_client = httpx.AsyncClient

    class FakeClient:
        def __init__(self, **kwargs):
            self._client = real_client(
                transport=httpx.MockTransport(handler),
                timeout=kwargs.get("timeout"),
                verify=kwargs.get("verify", False),
            )

        async def __aenter__(self):
            await self._client.__aenter__()
            return self._client

        async def __aexit__(self, *args):
            return await self._client.__aexit__(*args)

    monkeypatch.setattr(external_ontology.httpx, "AsyncClient", FakeClient)

    with pytest.raises(Exception) as exc_info:
        await external_ontology.call_external_ontology_sync(
            operation="apply",
            project_id=1,
            ontology_id=2,
            provider="wenshu",
            namespace="demo",
            remote_snapshot={"classes": [], "relationships": []},
        )

    assert getattr(exc_info.value, "status_code", None) == 409
    assert exc_info.value.detail == detail
