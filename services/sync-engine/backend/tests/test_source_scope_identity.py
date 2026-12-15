"""Partial source scans and row caps must keep datasource identity."""
from app.pipeline.orchestrator import resolve_pipeline_scope


def plan():
    return {"sources": [{"scan_id": f"source-{ds}", "datasource_id": ds, "table_name": "customers"}
                        for ds in (1, 2)],
            "ontology": {"classes": [{"class_name": f"Customer{ds}", "identity_rule": {
                "primary_source_table": "customers", "datasource_id": ds}} for ds in (1, 2)], "relationships": []}}


def test_same_named_tables_keep_independent_class_row_limits():
    scope = resolve_pipeline_scope(plan(), {"class_row_limits": {"Customer1": 2, "Customer2": 5}})
    assert scope["scan_row_limits"] == {"source-1": 2, "source-2": 5}


def test_partial_sync_does_not_read_an_unselected_same_named_table():
    scope = resolve_pipeline_scope(plan(), {"selected_classes": ["Customer1"], "class_row_limits": {"Customer1": 2}})
    assert scope["scan_row_limits"] == {"source-1": 2}
    assert scope["skipped_scan_ids"] == {"source-2"}
