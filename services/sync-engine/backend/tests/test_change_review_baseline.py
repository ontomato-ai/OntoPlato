from app.change_review_baseline import read_change_review_baselines


class Connection:
    def __init__(self, rows):
        self.rows = rows

    def execute(self, query, params):
        self.query = query
        self.params = params
        return self

    def fetchone(self):
        return {'id': 5}

    def fetchall(self):
        assert self.params == (4, 5)
        if 'select distinct p.id' in self.query:
            return []
        def with_snapshot(row):
            live = dict(id=row["target_id"], target_type="postgresql", endpoint="localhost",
                        config={"database": "current"}, auth_config={})
            return {**live, "namespace_name": "orders", "target_summary": [live], **row}
        return [with_snapshot(row) for row in self.rows]


def test_legacy_receipt_for_previous_database_on_same_target_is_excluded():
    row = {"target_id": 1, "target_key": "one", "scope_type": "full", "scope_config": {}, "summary": {},
           "target_summary": [{"id": 1, "target_type": "postgresql", "endpoint": "localhost", "config": {"database": "old"}}],
           "content": {"sources": [{"datasource_id": 3, "data_revision_id": 10}]}}
    assert read_change_review_baselines(Connection([row]), 4) == []


def test_baselines_keep_target_revisions_separate_and_ignore_structure_only():
    def row(target, version, scope=None, records=None):
        return {'target_id': target, 'target_key': str(target), 'scope_type': 'full',
                'scope_config': scope or {}, 'summary': {'records': records or {}},
                'content': {'sources': [{'datasource_id': 3, 'data_revision_id': version}]}}

    selected = row(4, 40)
    selected['content']['sources'][0]['materialization_scope'] = {'absence_is_delete_evidence': False}
    items = read_change_review_baselines(Connection([
        row(1, 11, {'write_data': False}), row(1, 10),
        row(2, 20, {'class_row_limits': {'Orders': 5}}), row(2, 19),
        row(3, 30, records={'partial_commit': True}),
        selected, row(4, 39),
    ]), 4)
    assert {item['target_id']: item['source_revisions'] for item in items} == {1: {'3': 10}, 2: {}, 3: {}, 4: {}}


def test_only_continuous_incremental_execution_advances_a_source():
    full = {'target_id': 1, 'target_key': 'one', 'scope_type': 'full', 'scope_config': {},
            'summary': {}, 'content': {'sources': [
                {'datasource_id': 3, 'data_revision_id': 10}, {'datasource_id': 4, 'data_revision_id': 20},
            ]}}
    delta = {**full, 'scope_type': 'incremental', 'scope_config': {
        'change_review_source': {'datasource_id': 3, 'before': 10, 'after': 11},
        'source_revision': {'data_revision_id': 11},
    }, 'content': {'sources': [{'datasource_id': 3, 'data_revision_id': 11}]}}
    assert read_change_review_baselines(Connection([delta, full]), 4)[0]['source_revisions'] == {'3': 11, '4': 20}
    delta['scope_config']['change_review_source']['before'] = 9
    assert read_change_review_baselines(Connection([delta, full]), 4)[0]['source_revisions'] == {}
