import asyncio
import pytest
from app import main
from test_m3_schema_namespace import _plan


@pytest.mark.asyncio
async def test_counts_are_per_class_bounded_and_unknown_is_not_zero(monkeypatch):
    active = 0
    peak = 0
    async def query(endpoint, auth, mql, **kwargs):
        nonlocal active, peak
        assert "count(*)" in mql and ";" not in mql
        active += 1
        peak = max(peak, active)
        try:
            await asyncio.sleep(0.01)
            if mql.endswith("/denied"):
                raise PermissionError("denied")
            if mql.endswith("/malformed"):
                return {"message": [{"name": "not a count"}]}
            return {"message": [{"count": 0 if mql.endswith("/empty") else 19}]}
        finally:
            active -= 1
    monkeypatch.setattr(main, "m3_request", query)
    counts = await main.count_m3_class_rows_batch("unused", "unused", "demo", ["author", "empty", "denied", "malformed", "a", "b"], None)
    assert counts == {"author": 19, "empty": 0, "a": 19, "b": 19}
    assert peak == 4


@pytest.mark.asyncio
async def test_structure_page_uses_remote_counts_and_preserves_unknown(monkeypatch):
    async def schema(*args, **kwargs):
        return [{"name": "terminal_model", "fields": []}], []
    async def resolve(*args, **kwargs):
        return True, "ok", "unused", "unused"
    async def counts(*args, **kwargs):
        return {"terminal_model": 19}
    monkeypatch.setattr(main, "fetch_remote_schema", schema)
    monkeypatch.setattr(main, "get_project_m3_target", lambda *args: {"id": 8})
    monkeypatch.setattr(main, "resolve_m3_target", resolve)
    monkeypatch.setattr(main, "count_m3_class_rows_batch", counts)
    result = await main.build_ontology_diff(42, publication_plan=_plan(), include_remote_counts=True)
    assert result["classes"]["unchanged"][0]["rows"] == 19
    async def unavailable(*args, **kwargs):
        return {}
    monkeypatch.setattr(main, "count_m3_class_rows_batch", unavailable)
    result = await main.build_ontology_diff(42, publication_plan=_plan(), include_remote_counts=True)
    assert result["classes"]["unchanged"][0]["rows"] is None
