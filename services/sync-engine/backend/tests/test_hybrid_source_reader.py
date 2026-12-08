from app.sources.hybrid import HybridPersistedSourceReader


def test_mixed_relation_uses_online_data_plane_and_keeps_pages_bounded():
    class Persisted:
        def iter_rows(self, **kwargs): return iter([{"data": {"id": "file"}}])
        def stream_relation_contexts(self, **kwargs): raise AssertionError("must not read online samples from platform views")
    class Remote:
        closed = False
        def iter_relation_contexts(self, **kwargs):
            assert kwargs["driver_rows"] == {0: {"id": "file"}}
            for index in range(5):
                yield {"row_index": 0, "relationship_key": "r", "context": {"online": {"id": index}}}
        def close(self): self.closed = True
    remote, pages = Remote(), []
    reader = HybridPersistedSourceReader(Persisted(), lambda: remote, {2})
    reader.stream_relation_contexts(project_id=1, row_indices=[0], driver_rows={0: {"id": "file"}},
        relation_specs=[{"table_datasources": {"file": 1, "online": 2}}], page_rows=2, page_callback=pages.append)
    assert [len(page[0]["r"]) for page in pages] == [2, 2, 1]
    assert list(reader.iter_rows())[0]["data"]["id"] == "file"
    assert remote.closed
