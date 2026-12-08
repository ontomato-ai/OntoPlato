from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_data_sync_registers_only_the_declarative_runtime_kind():
    from app.sources.api_provider import api_source_provider_adapters
    import app.sources.providers  # noqa: F401

    adapter = api_source_provider_adapters.create("declarative_rest_json")
    assert adapter.__class__.__name__ == "GenericRestSourceAdapter"

    bootstrap = (ROOT / "app/sources/providers/__init__.py").read_text(encoding="utf-8")
    assert "mingdao_hap_v3" not in bootstrap.lower()
    assert not (ROOT / "app/sources/providers/mingdao_hap_v3.py").exists()
