"""Unit tests for fused Data Governance & Sync Engine SPA hosting."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

_MODULE_PATH = Path(__file__).resolve().parents[1] / "app" / "api" / "fusion_static.py"
_SPEC = importlib.util.spec_from_file_location("fusion_static", _MODULE_PATH)
assert _SPEC and _SPEC.loader
_MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MOD)

ASSET_CACHE_CONTROL = _MOD.ASSET_CACHE_CONTROL
SHELL_CACHE_CONTROL = _MOD.SHELL_CACHE_CONTROL


def _make_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    (tmp_path / "assets").mkdir(parents=True)
    (tmp_path / "index.html").write_text(
        "<html><head><title>DG</title></head><body></body></html>",
        encoding="utf-8",
    )
    (tmp_path / "build-info.json").write_text('{"buildId":"abc"}', encoding="utf-8")
    (tmp_path / "assets" / "app.1234.js").write_text("console.log('dg');", encoding="utf-8")

    sync_dir = tmp_path / "sync"
    (sync_dir / "assets").mkdir(parents=True)
    (sync_dir / "index.html").write_text(
        "<html><head><title>Sync</title></head><body></body></html>",
        encoding="utf-8",
    )
    (sync_dir / "assets" / "sync.5678.js").write_text("console.log('sync');", encoding="utf-8")

    monkeypatch.setenv("DATAGOV_UI_DIST", str(tmp_path))
    app = FastAPI()
    app.include_router(_MOD.router)
    return TestClient(app)


def test_serves_hashed_assets_immutable_and_shell_files_no_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    client = _make_client(tmp_path, monkeypatch)

    asset_resp = client.get("/apps/app-datagov-workbench/assets/app.1234.js")
    assert asset_resp.status_code == 200
    assert asset_resp.headers["cache-control"] == ASSET_CACHE_CONTROL
    assert asset_resp.headers["x-content-type-options"] == "nosniff"

    meta_resp = client.get("/apps/app-datagov-workbench/build-info.json")
    assert meta_resp.status_code == 200
    assert meta_resp.headers["cache-control"] == SHELL_CACHE_CONTROL


def test_spa_fallback_and_missing_dotted_file_returns_404(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    client = _make_client(tmp_path, monkeypatch)

    spa_resp = client.get("/apps/app-datagov-workbench/project/1/workbench")
    assert spa_resp.status_code == 200
    assert "<title>DG</title>" in spa_resp.text
    assert spa_resp.headers["cache-control"] == SHELL_CACHE_CONTROL

    missing = client.get("/apps/app-datagov-workbench/assets/missing.js")
    assert missing.status_code == 404


def test_session_and_ready_token_injection_on_spa_and_index_html(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    client = _make_client(tmp_path, monkeypatch)
    valid_session = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.signature12345"
    valid_ready = "a1b2-c3d4-e5f6"

    for path in (
        "/apps/app-datagov-workbench/project/1/workbench",
        "/apps/app-datagov-workbench/index.html",
        "/apps/app-datagov-workbench/",
    ):
        resp = client.get(
            path,
            params={"datagovSession": valid_session, "datagovPreviewReady": valid_ready},
        )
        assert resp.status_code == 200
        assert f"localStorage.setItem('accessToken',\"{valid_session}\")" in resp.text
        assert f"var token=\"{valid_ready}\"" in resp.text
        assert "datagov:workbench-ready" in resp.text

    bad_resp = client.get(
        "/apps/app-datagov-workbench/project/1/workbench",
        params={"datagovSession": "<script>evil()</script>", "datagovPreviewReady": "short"},
    )
    assert bad_resp.status_code == 200
    assert "localStorage.setItem" not in bad_resp.text
    assert "datagov:workbench-ready" not in bad_resp.text


def test_sync_bundle_and_path_traversal_guard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    client = _make_client(tmp_path, monkeypatch)

    sync_resp = client.get("/apps/app-datagov-workbench/sync/start")
    assert sync_resp.status_code == 200
    assert "<title>Sync</title>" in sync_resp.text

    sync_asset = client.get("/apps/app-datagov-workbench/sync/assets/sync.5678.js")
    assert sync_asset.status_code == 200
    assert sync_asset.headers["cache-control"] == ASSET_CACHE_CONTROL

    traversal = client.get("/apps/app-datagov-workbench/%2e%2e/etc/passwd")
    assert traversal.status_code == 404
