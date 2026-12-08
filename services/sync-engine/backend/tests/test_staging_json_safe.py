from contextlib import nullcontext

import pytest

from app.pipeline.mapping_ir import RelationQualityRecord, RowOutput
from app.pipeline.staging import PipelineStageRepository, _json_text
from app.reference_rechecks import CURRENT_SCOPE


def test_reference_rechecks_batch_mutations_with_bounded_chunks():
    from app.reference_rechecks import record_outcomes

    class Connection:
        def __init__(self):
            self.batches = []

        def execute(self, statement, params):
            assert statement.lstrip().startswith('select')
            return self

        def fetchall(self):
            return []

        def executemany(self, statement, params):
            self.batches.append(list(params))

    conn = Connection()
    rows = [(index, RowOutput(row_state='deleted')) for index in range(260)]
    token = CURRENT_SCOPE.set('scope')
    try:
        record_outcomes(conn, 'run', 'scan', rows)
    finally:
        CURRENT_SCOPE.reset(token)
    assert [len(batch) for batch in conn.batches] == [128, 128, 4]
    assert [row[-1] for batch in conn.batches for row in batch] == [f'index:{i}' for i in range(260)]


def test_staging_json_text_strips_postgres_unsupported_nul_characters():
    payload = {
        "script": "封装metabase\x00归集模块",
        "nested": ["ok\x00", {"value": "a\x00b"}],
    }

    text = _json_text(payload)

    assert "\\u0000" not in text
    assert "封装metabase归集模块" in text
    assert "ok" in text
    assert "ab" in text


@pytest.mark.parametrize("advance_checkpoint", [True, False])
@pytest.mark.parametrize("has_reference_candidates", [True, False])
def test_staging_queries_references_only_for_eligible_rows(advance_checkpoint, has_reference_candidates):
    statements = []

    class RecordingConnection:
        def execute(self, statement, params):
            statements.append((" ".join(statement.split()), params))
            return self

        def fetchall(self):
            return [{"row_key": "key-2", "relationship_key": "owner"}]

        def executemany(self, statement, params):
            statements.extend((" ".join(statement.split()), row) for row in params)

    rows = [(index, RowOutput(source_row_key=f"key-{index}")) for index in range(1, 4)]
    if has_reference_candidates:
        rows[0][1].row_state = "deleted"
        rows[1][1].relation_quality = [RelationQualityRecord(
            relationship_key="owner", datasource_id=1, table_name="items", row_index=2,
        )]
    repository = PipelineStageRepository(lambda: nullcontext(RecordingConnection()))
    token = CURRENT_SCOPE.set("scope")
    try:
        repository.stage_rows(run_id="r", scan_id="scan", rows=iter(rows), advance_checkpoint=advance_checkpoint)
    finally:
        CURRENT_SCOPE.reset(token)

    queries = [params for sql, params in statements if sql.startswith("select row_key,relationship_key")]
    assert queries == ([('scope', 'scan', ['key-1', 'key-2'])] if advance_checkpoint and has_reference_candidates else [])
    updates = [params for sql, params in statements if sql.startswith("update pending_references")]
    assert updates == (
        [('r', 'scope', 'scan', 'key-1'), ('r', 'scope', 'scan', 'key-2', 'owner')]
        if advance_checkpoint and has_reference_candidates else []
    )
    checkpoints = [params for sql, params in statements if sql.startswith("insert into pipeline_checkpoints")]
    assert checkpoints == ([('r', 'scan', 3, 'key-3', 3)] if advance_checkpoint else [])
