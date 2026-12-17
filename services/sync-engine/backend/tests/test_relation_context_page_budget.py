from app.pipeline.orchestrator import _paginate_relation_contexts


def test_relation_context_pages_split_by_bytes_even_when_row_count_is_small():
    contexts = [{"payload": "x" * 600} for _ in range(5)]
    pages = list(_paginate_relation_contexts(contexts, max_rows=200, max_bytes=1000))
    assert len(pages) == 5
    assert all(len(page) == 1 for page in pages)


def test_relation_context_pages_split_by_row_count():
    contexts = [{"i": i} for i in range(5)]
    pages = list(_paginate_relation_contexts(contexts, max_rows=2, max_bytes=10_000_000))
    assert [len(page) for page in pages] == [2, 2, 1]
