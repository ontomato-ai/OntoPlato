from app.release_source_summary import enrich_historical_source_labels, settings


class CatalogProbe:
    def __init__(self):
        self.calls = []

    def execute(self, sql, params):
        self.calls.append((sql, params))
        return self

    def fetchall(self):
        return [{'id': 7, 'datasource_name': 'Current label', 'table_name': 'orders',
                 'table_ref': 'orders_alias', 'table_comment': 'Current table label'}]


def test_offline_never_consults_host_catalog(monkeypatch):
    monkeypatch.setattr(settings, 'DATA_SYNC_CONTEXT_MODE', 'offline')
    db = CatalogProbe()
    source = {'datasource_id': 7, 'datasource_name': 'Frozen label', 'table_name': 'orders'}
    enrich_historical_source_labels(db, [{'source_tables': [source]}], 25)
    assert db.calls == []
    assert source == {'datasource_id': 7, 'datasource_name': 'Frozen label', 'table_name': 'orders'}


def test_host_enriches_only_same_project_and_keeps_frozen_label(monkeypatch):
    monkeypatch.setattr(settings, 'DATA_SYNC_CONTEXT_MODE', 'host')
    db = CatalogProbe()
    source = {'datasource_id': 7, 'datasource_name': 'Frozen label', 'table_name': 'orders'}
    enrich_historical_source_labels(db, [{'source_tables': [source]}], 25)
    assert len(db.calls) == 1
    assert db.calls[0][1] == (25, [7])
    assert source['datasource_name'] == 'Frozen label'
    assert source['table_label'] == 'Current table label'
    assert source['display_label_origin'] == 'current_catalog_same_source_id'
