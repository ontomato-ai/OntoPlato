"""The release check and the panel must see the same authenticated sync targets."""
import httpx
import pytest

from services.data_sync_plugin_client import DataSyncPluginClient


@pytest.mark.asyncio
@pytest.mark.parametrize("credential", ["fixture-only", ""])
async def test_read_target_context(credential):
    def respond(request):
        assert request.method == "GET"
        assert request.url.path == "/api/v1/application/targets"
        assert dict(request.url.params) == {
            "project_id": "31", "include_namespace": "true", "namespace_id": "7",
        }
        assert request.headers.get("X-Data-Sync-Token") == (credential or None)
        return httpx.Response(200, json={"data": {"items": [{"id": 14}]}})

    client = DataSyncPluginClient(
        base_url="http://sync.invalid", service_token=credential, transport=httpx.MockTransport(respond),
    )
    result = await client.list_targets(project_id=31, include_namespace=True, namespace_id=7)
    assert result == {"items": [{"id": 14}]}
