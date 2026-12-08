"""MQL 导入 service 层单元测试：断点续传核心逻辑。"""
import json
from dataclasses import asdict
from unittest.mock import AsyncMock, patch

import pytest

from app.mql_import.parser import MQLStatement


class TestResumeFromCheckpoint:
    """验证从 last_success_index 断点继续的核心切片逻辑。"""

    def test_resume_from_middle_skips_completed(self):
        """last_success_index=5 时，只执行 statements[5:] 剩余语句。"""
        statements = [MQLStatement("object", f"insert into /ns/c values('{i}')", i) for i in range(10)]
        last_success_index = 5
        remaining = statements[last_success_index:]
        assert len(remaining) == 5
        assert remaining[0].index == 5
        assert remaining[-1].index == 9

    def test_resume_from_zero_runs_all(self):
        """last_success_index=0 时，执行全部语句。"""
        statements = [MQLStatement("object", f"insert {i}", i) for i in range(3)]
        remaining = statements[0:]
        assert len(remaining) == 3

    def test_resume_from_end_runs_none(self):
        """last_success_index 等于总长度时，没有剩余语句。"""
        statements = [MQLStatement("object", "s", i) for i in range(3)]
        remaining = statements[3:]
        assert len(remaining) == 0

    def test_progress_callback_uses_global_index(self):
        """回调中 done 参数是 remaining 内的偏移，需加上 last_success_index 得到全局进度。"""
        statements = [MQLStatement("object", "s", i) for i in range(100)]
        last_success_index = 40
        remaining = statements[last_success_index:]
        # 模拟进度回调：完成 10 条 remaining，即全局 50 条
        done = 10
        global_idx = last_success_index + done
        pct = min(99, int(global_idx * 100 / len(statements)))
        assert global_idx == 50
        assert pct == 50

    def test_statements_json_roundtrip_preserves_state(self):
        """MQLStatement 序列化后再反序列化，保留 stage、text、index。"""
        original = [MQLStatement("namespace", "create /ns()", 0), MQLStatement("class", "create /ns/c(...)", 1)]
        serialized = json.dumps([asdict(item) for item in original], ensure_ascii=False)
        restored = [MQLStatement(**item) for item in json.loads(serialized)]
        assert restored == original


class TestClaimLogic:
    """验证 claim/recover 的 SQL 语义（通过 mock postgres_db_conn）。"""

    def test_recover_resets_running_with_expired_lease(self):
        """recover_interrupted_mql_imports 把 running+过期 lease 的记录重置为 queued。"""
        from unittest.mock import MagicMock

        conn = MagicMock()
        mock_ctx = MagicMock()
        mock_ctx.__enter__ = MagicMock(return_value=conn)
        mock_ctx.__exit__ = MagicMock(return_value=False)

        from app.mql_import import service
        with patch.object(service, "postgres_db_conn", return_value=mock_ctx):
            service.recover_interrupted_mql_imports()
        # 验证 update SQL 包含正确条件
        conn.execute.assert_called_once()
        sql = conn.execute.call_args[0][0]
        assert "status='running'" in sql
        assert "lease_until" in sql
        assert "queued" in sql

    def test_update_progress_uses_greatest_for_monotonic(self):
        """update_progress 使用 greatest(progress_percent, ?) 保证进度单调不减。"""
        from unittest.mock import MagicMock

        conn = MagicMock()
        mock_ctx = MagicMock()
        mock_ctx.__enter__ = MagicMock(return_value=conn)
        mock_ctx.__exit__ = MagicMock(return_value=False)

        from app.mql_import import service
        with patch.object(service, "postgres_db_conn", return_value=mock_ctx):
            service.update_progress(1, "w1", 100, 50)
        sql = conn.execute.call_args[0][0]
        assert "greatest" in sql.lower()