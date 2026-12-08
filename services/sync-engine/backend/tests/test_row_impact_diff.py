"""行级影响差异口径测试。

锁住一条容易出错的语义：**增量范围下「目标有、变更集没有」不是删除**。
"""
from app.main import diff_object_ids, row_impact_diff


def test_full_scope_treats_target_only_rows_as_deletes():
    diff = row_impact_diff({"a", "b"}, {"b", "c"}, incremental=False)

    # 全量同步会重写所选对象的全部行：目标有、本次源没有的行确实不会被写回 → 潜在删除。
    assert diff == {"insert_rows": 1, "update_rows": 1, "delete_rows": 1}


def test_incremental_scope_never_derives_deletes_from_target_diff():
    diff = row_impact_diff({"a", "b"}, {"b", "c", "d"}, incremental=True)

    assert diff["insert_rows"] == 1
    assert diff["update_rows"] == 1
    # 目标多出来的 c/d 只是本轮没被变更集覆盖；删除数必须未知，不能算成 2。
    assert diff["delete_rows"] is None
    assert diff["delete_rows"] != 0


def test_diff_object_ids_keeps_raw_counts():
    assert diff_object_ids({"a"}, {"b"}) == {
        "insert_rows": 1,
        "update_rows": 0,
        "delete_rows": 1,
    }
