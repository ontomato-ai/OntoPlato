"""批次状态对账的判定测试（真机缺陷 2026-09-20）。

缺陷：批次停在 `running` 而任务早已终态（项目 33/34 挂了 18 天；`retry → 再失败` 也如此）。
对账扫描按"任务终态组合"决定批次该收敛成什么状态——本测试锁这套判定。

第二类缺陷（同批修复）：扫描 SQL 把 text 类型的 `release_batches.updated_at`
直接和 `now() - interval`（timestamptz）比较，PG 直接报
`operator does not exist: text <= timestamp with time zone`，导致数据同步服务启动即崩。
这里用假连接跑一遍真实函数，锁住"必须显式 ::timestamptz"的形状。
"""
from app.main import reconcile_stale_running_releases, reconciled_batch_status


def test_failed_task_makes_batch_failed():
    assert reconciled_batch_status(task_count=2, failed_count=1, cancelled_count=0, active_task_count=0) == "failed"


def test_all_cancelled_tasks_make_batch_cancelled():
    assert reconciled_batch_status(task_count=2, failed_count=0, cancelled_count=2, active_task_count=0) == "cancelled"


def test_all_completed_tasks_make_batch_completed():
    assert reconciled_batch_status(task_count=3, failed_count=0, cancelled_count=0, active_task_count=0) == "completed"


def test_active_task_or_empty_batch_is_left_alone():
    # 还有在途任务：不能动（可能正在写）
    assert reconciled_batch_status(task_count=2, failed_count=1, cancelled_count=0, active_task_count=1) is None
    # 没有任何任务：可能是刚创建、还没派发，不能擅自判终态
    assert reconciled_batch_status(task_count=0, failed_count=0, cancelled_count=0, active_task_count=0) is None


def test_failed_wins_over_cancelled():
    # 既有失败又有取消：按失败收敛（保守，不掩盖失败）
    assert reconciled_batch_status(task_count=2, failed_count=1, cancelled_count=1, active_task_count=0) == "failed"


class _FakeResult:
    def __init__(self, rows=None, rowcount=0):
        self._rows = rows or []
        self.rowcount = rowcount

    def fetchall(self):
        return self._rows


class _FakeConn:
    """记录所有执行过的 SQL，按语句类型返回预置结果。"""

    def __init__(self, rows):
        self._rows = rows
        self.statements: list[tuple[str, tuple]] = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=()):
        self.statements.append((" ".join(sql.split()), tuple(params)))
        if "from release_batches b" in sql:
            return _FakeResult(self._rows)
        return _FakeResult([], rowcount=1)

    def scan_sql(self) -> str:
        return next(sql for sql, _ in self.statements if "from release_batches b" in sql)

    def update_params(self):
        return next(params for sql, params in self.statements if sql.startswith("update release_batches"))


def _reconcile(rows, **kwargs):
    conn = _FakeConn(rows)
    fixed = reconcile_stale_running_releases(conn_factory=lambda: conn, **kwargs)
    return conn, fixed


def test_scan_sql_casts_text_updated_at_to_timestamptz():
    conn, _ = _reconcile([])

    sql = conn.scan_sql()
    # release_batches.updated_at 是 text：不转型 PG 会报运算符不存在，服务启动直接崩。
    assert "b.updated_at::timestamptz" in sql
    assert "b.updated_at <=" not in sql
    # 只处理无在途 job 的批次，避免和刚启动的运行抢。
    assert "j.status in ('queued','running')" in sql


def test_age_guard_is_passed_as_non_negative_seconds():
    conn, _ = _reconcile([], min_idle_seconds=60)
    assert conn.statements[0][1] == (60,)

    conn, _ = _reconcile([], min_idle_seconds=-5)
    assert conn.statements[0][1] == (0,)


def test_stale_batch_with_failed_task_is_reconciled_to_failed():
    conn, fixed = _reconcile(
        [
            {
                "id": 70,
                "task_count": 1,
                "failed_count": 1,
                "cancelled_count": 0,
                "active_task_count": 0,
            }
        ]
    )

    assert fixed == 1
    assert conn.update_params()[0] == "failed"


def test_stale_batch_with_active_task_is_untouched():
    conn, fixed = _reconcile(
        [
            {
                "id": 78,
                "task_count": 2,
                "failed_count": 1,
                "cancelled_count": 0,
                "active_task_count": 1,
            }
        ]
    )

    assert fixed == 0
    assert not [sql for sql, _ in conn.statements if sql.startswith("update release_batches")]
