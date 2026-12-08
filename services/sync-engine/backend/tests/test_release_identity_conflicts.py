"""Release conflict diagnostics use persisted run evidence and stay inside the project."""
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app import main
from postgres_test_support import drop_main_database, reset_main_database


@pytest.fixture
def conflict_batches():
    reset_main_database(main, "test_release_conflicts_" + uuid4().hex[:10])
    try:
        with main.db_conn() as conn:
            for batch, project in [(10, 1), (11, 1), (12, 2)]:
                conn.execute("""insert into release_batches
                    (id,project_id,batch_code,name,source_type,scope_type,status,created_at,updated_at)
                    values (?,?,?,'test','manual','full','completed',now(),now())""", (batch, project, str(batch)))
            for run, project, batch in [("a", 1, 10), ("b", 2, 12)]:
                conn.execute("""insert into pipeline_runs (run_id,project_id,release_batch_id,plan_id,plan_checksum)
                                values (?,?,?,'p','c')""", (run, project, batch))
            for key, fields in [("1", '["name","name"]'), ("2", '["name","unit"]')]:
                conn.execute("""insert into pipeline_conflict_details
                    (run_id,class_name,object_id,table_name,conflict_fields,first_row_index,last_row_index)
                    values ('a','material',?,'items',?::jsonb,0,9)""", (key, fields))
        yield
    finally:
        drop_main_database(main)


@pytest.mark.asyncio
async def test_latest_batch_field_counts_paging_and_isolation(conflict_batches):
    page = (await main.latest_identity_conflicts(1, limit=1)).data
    assert page["batch_id"] == 10 and page["total"] == 2 and page["next_offset"] == 1
    assert page["groups"][0]["field_counts"] == {"name": 2, "unit": 1}
    next_page = (await main.list_identity_conflicts(1, 10, limit=1, offset=1)).data
    assert next_page["items"][0]["object_id"] == "2" and next_page["next_offset"] is None
    assert (await main.latest_identity_conflicts(2)).data["total"] == 0
    assert (await main.latest_identity_conflicts(3)).data["batch_id"] is None
    with pytest.raises(HTTPException) as error:
        await main.list_identity_conflicts(2, 10)
    assert error.value.status_code == 404

    # A newer successful run with no conflicts supersedes the old evidence for "latest".
    with main.db_conn() as conn:
        conn.execute("""insert into pipeline_runs (run_id,project_id,release_batch_id,plan_id,plan_checksum)
                        values ('next',1,11,'p','c')""")
    latest = (await main.latest_identity_conflicts(1)).data
    assert latest["batch_id"] == 11 and latest["total"] == 0
    assert (await main.list_identity_conflicts(1, 10)).data["total"] == 2
