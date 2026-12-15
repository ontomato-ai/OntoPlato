import pytest

from app.sources.registry import SourceReaderRegistry


class _Reader:
    pass


def test_registry_selects_reader_by_connector_key():
    registry = SourceReaderRegistry()
    reader = _Reader()
    registry.register("mingdao_hap_v3", lambda _scan: reader)

    assert registry.create({"source_ref": {"connector_key": "mingdao_hap_v3"}}) is reader


def test_registry_keeps_legacy_postgresql_view_adapter():
    registry = SourceReaderRegistry()
    reader = _Reader()
    registry.register_legacy_storage("postgresql_view", lambda _scan: reader)

    assert registry.create({"storage": "postgresql_view"}) is reader


def test_registry_selects_generic_api_reader_by_storage_for_any_provider():
    registry = SourceReaderRegistry()
    reader = _Reader()
    registry.register_storage("api_source", lambda _scan: reader)

    assert registry.create({
        "storage": "api_source",
        "source_ref": {"connector_key": "future_provider"},
    }) is reader


def test_registry_rejects_unknown_source_without_fallback():
    registry = SourceReaderRegistry()

    with pytest.raises(ValueError, match="未注册来源读取器"):
        registry.create({"storage": "external_source", "datasource_type": "mysql"})


def test_build_source_reader_registry_maps_storage_readers(monkeypatch):
    from app.sources import reader_factory

    postgres_reader = object()

    class FakeExternalReader:
        def __init__(self, *, main_api_base, service_token):
            self.main_api_base = main_api_base
            self.service_token = service_token

    monkeypatch.setattr(reader_factory, "ExternalDatabaseSourceReader", FakeExternalReader)

    registry = reader_factory.build_source_reader_registry(
        postgres_reader=postgres_reader,
        project_id=1,
        plan={"release_scope": {}},
        release_batch_id=None,
    )

    assert registry.create({"storage": "postgresql_view"}) is postgres_reader
    assert registry.create({"storage": "postgresql_view_v2"}) is postgres_reader
    assert isinstance(registry.create({"storage": "external_source"}), FakeExternalReader)
