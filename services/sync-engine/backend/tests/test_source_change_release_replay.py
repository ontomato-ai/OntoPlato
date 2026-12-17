from app.publication.contracts import validate_publication_plan


def _plan():
    return {
        "contract": "data-sync-plan/v1",
        "project_id": 1,
        "ontology": {"classes": [], "relationships": []},
        "mapping": {"rules": []},
        "sources": [{
            "datasource_id": 7,
            "schema_snapshot_id": 11,
            "schema_fingerprint": "schema-11",
            "data_revision_id": 9,
            "data_fingerprint": "data-9",
        }],
        "quality_policy": {},
    }


def test_publication_plan_preserves_schema_and_data_revision_metadata():
    from app.publication.contracts import recompute_publication_plan_checksum

    plan = recompute_publication_plan_checksum(_plan())
    validated = validate_publication_plan(plan)

    assert validated["sources"][0]["schema_snapshot_id"] == 11
    assert validated["sources"][0]["data_revision_id"] == 9
