"""M3 结构发布的执行韧性：共享连接、传输层重试、逐条进度与 ONN 摘要。

背景（2026-10-21 用户报障）：项目 601 的「本体结构」一步跑了 13 分 36 秒后失败，
错误是 7 条「无法连接 M3 服务」；同时左栏「同步任务」胶囊完全看不到这次同步。
"""

from __future__ import annotations

import asyncio

import httpx
import pytest

from app import main
from app.targets.m3.transport import m3_request


def _preview_content() -> dict:
    return {
        "namespace": "create namespace /demo",
        "class_creates": ["create class /demo/a", "create class /demo/b"],
        "removed_relationships": ["drop edge type demo.old_rel"],
        "removed_classes": ["drop class /demo/old"],
        "renamed_fields": ["alter class /demo/a rename x y"],
        "removed_fields": ["alter class /demo/a drop x"],
        "added_fields": ["alter class /demo/b add c"],
        "relationships": ["create edge type demo.rel 'rel'"],
    }


def test_structure_statement_plan_keeps_preview_order_and_labels():
    plan = main.build_structure_statement_plan(_preview_content(), "create namespace /demo")

    assert [label for label, _ in plan] == [
        "命名空间",
        "删除关系类型",
        "删除类",
        "创建类",
        "创建类",
        "字段改名",
        "删除字段",
        "新增字段",
        "创建关系类型",
    ]
    assert [statement for _, statement in plan][:4] == [
        "create namespace /demo",
        "drop edge type demo.old_rel",
        "drop class /demo/old",
        "create class /demo/a",
    ]


def test_structure_statement_plan_splits_class_phase_for_bounded_batching():
    phases = main.split_structure_statement_plan(_preview_content(), "create namespace /demo")

    assert [label for label, _ in phases["pre"]] == ["命名空间", "删除关系类型", "删除类"]
    assert phases["classes"] == [("创建类", "create class /demo/a"), ("创建类", "create class /demo/b")]
    assert [label for label, _ in phases["fields"]] == ["字段改名", "删除字段", "新增字段"]
    assert phases["relationships"] == [("创建关系类型", "create edge type demo.rel 'rel'")]


def _mock_client(handler):
    return httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url="https://m3.test",
    )


@pytest.mark.asyncio
async def test_m3_request_retries_transport_errors_with_backoff():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] < 3:
            raise httpx.ConnectError("connection reset by peer", request=request)
        return httpx.Response(200, json={"status": "ok", "message": []})

    retry_stats: dict[str, int] = {"retries": 0}
    async with _mock_client(handler) as client:
        result = await m3_request(
            "https://m3.test",
            "Basic x",
            "create class /demo/a",
            client=client,
            attempts=3,
            retry_delay=0,
            retry_stats=retry_stats,
        )

    assert result["status"] == "ok"
    assert calls["n"] == 3
    assert retry_stats["retries"] == 2


@pytest.mark.asyncio
async def test_m3_request_does_not_retry_business_errors():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(200, json={"status": "error", "message": "bad mql"})

    async with _mock_client(handler) as client:
        with pytest.raises(RuntimeError) as catched:
            await m3_request(
                "https://m3.test",
                "Basic x",
                "create class /demo/a",
                client=client,
                attempts=3,
                retry_delay=0,
            )

    assert "M3 MQL 执行失败" in str(catched.value)
    assert calls["n"] == 1


@pytest.mark.asyncio
async def test_m3_request_raises_after_retries_exhausted():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        raise httpx.ConnectError("connection reset by peer", request=request)

    async with _mock_client(handler) as client:
        with pytest.raises(RuntimeError) as catched:
            await m3_request(
                "https://m3.test",
                "Basic x",
                "create class /demo/a",
                client=client,
                attempts=3,
                retry_delay=0,
            )

    assert "无法连接 M3 服务" in str(catched.value)
    assert calls["n"] == 3


class _FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def fetchall(self):
        return self._rows


class _FakeConn:
    def __init__(self):
        self.calls: list[tuple[str, tuple]] = []

    def execute(self, sql, params=()):
        self.calls.append((sql, tuple(params)))
        if "from onn_sync_runs" in sql:
            return _FakeResult([
                {"id": 195, "run_code": "ONN-A", "run_mode": "one_click", "status": "running",
                 "progress_percent": 55, "namespace_id": 62, "target_id": 140,
                 "created_at": "2026-10-21T14:32:28+08:00", "started_at": "2026-10-21T14:32:28+08:00",
                 "completed_at": None, "updated_at": "2026-10-21T14:40:00+08:00", "error_message": None},
                {"id": 194, "run_code": "ONN-B", "run_mode": "one_click", "status": "failed",
                 "progress_percent": 20, "namespace_id": 62, "target_id": 140,
                 "created_at": "2026-10-21T13:00:00+08:00", "started_at": "2026-10-21T13:00:00+08:00",
                 "completed_at": "2026-10-21T13:10:00+08:00", "updated_at": "2026-10-21T13:10:00+08:00",
                 "error_message": "无法连接 M3 服务"},
            ])
        if "from onn_sync_run_steps" in sql:
            return _FakeResult([
                {"run_id": 195, "step_key": "ontology", "label": "本体结构",
                 "status": "running", "progress_percent": 43},
                {"run_id": 194, "step_key": "ontology", "label": "本体结构",
                 "status": "failed", "progress_percent": 100},
            ])
        raise AssertionError(f"unexpected SQL: {sql}")

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


def test_schema_ddl_uses_precomputed_edge_names_for_subset():
    """结构预览只传「新增关系」子集时，必须沿用全量消歧后的 m3_edge_name。

    真机缺陷（项目 601 run 196/197）：全量里 base name `covers` 冲突、消歧为
    `purchase_contract_line_covers_material`；子集只剩一条时被还原成 `covers`，
    导致「创建边名 ≠ 结构回读校验期望边名」，同步永远失败。
    """

    from app.targets.m3.schema import build_schema_ddl

    relationships = [{
        "relationship_key": "purchase_contract_line_covers_material",
        "edge_name": "covers",
        "edge_alias": "覆盖",
        "from_class": "purchase_contract_line",
        "to_class": "material",
        "m3_edge_name": "purchase_contract_line_covers_material",
    }]

    ddl = build_schema_ddl("demo", [], relationships)

    assert ddl["edge_ddls"] == [
        "create edge type demo.purchase_contract_line_covers_material '覆盖'"
    ]


def test_schema_ddl_falls_back_to_subset_resolution_without_precomputed_names():
    """没有 m3_edge_name 的调用方（如发布计划直连）保持原来的重名消歧行为。"""

    from app.targets.m3.schema import build_schema_ddl

    relationships = [
        {"relationship_key": "order_has_item", "edge_name": "covers", "from_class": "order", "to_class": "item"},
        {"relationship_key": "contract_has_line", "edge_name": "covers", "from_class": "contract", "to_class": "line"},
    ]

    ddl = build_schema_ddl("demo", [], relationships)

    edge_names = [
        statement.split("create edge type demo.", 1)[1].split(" ", 1)[0]
        for statement in ddl["edge_ddls"]
    ]
    assert edge_names == ["order_has_item", "contract_has_line"]


@pytest.mark.asyncio
async def test_m3_get_json_resilient_retries_only_transport_errors(monkeypatch):
    """结构回读校验的 schema 读取：传输抖动重试，业务错误立即上抛（run 197 真机）。"""

    calls = {"n": 0}

    async def fake_get(target, path, params=None):
        calls["n"] += 1
        if calls["n"] < 3:
            raise RuntimeError(
                "https://dataagent-demo-test001.uino.cn:8080: 无法连接 M3 服务（请检查地址、端口和网络）"
            )
        return {"status": "ok", "message": []}

    monkeypatch.setattr(main, "m3_get_json", fake_get)

    data = await main.m3_get_json_resilient(
        {"endpoint": "https://m3.test"},
        "/mxobject/schema/class/list",
        {"id": "/demo"},
        attempts=3,
        retry_delay=0,
    )
    assert data["status"] == "ok"
    assert calls["n"] == 3

    calls["n"] = 0

    async def fake_business_error(target, path, params=None):
        calls["n"] += 1
        raise RuntimeError("M3 查询失败: HTTP 403 permission denied")

    monkeypatch.setattr(main, "m3_get_json", fake_business_error)
    with pytest.raises(RuntimeError, match="HTTP 403"):
        await main.m3_get_json_resilient(
            {"endpoint": "https://m3.test"},
            "/mxobject/schema/class/list",
            {"id": "/demo"},
            attempts=3,
            retry_delay=0,
        )
    assert calls["n"] == 1


def test_summarize_onn_sync_runs_counts_active_and_failed(monkeypatch):
    conn = _FakeConn()
    monkeypatch.setattr(main, "db_conn", lambda: conn)

    summary = main.summarize_onn_sync_runs(601, limit=6)

    assert summary["onn_active_count"] == 1
    assert summary["onn_failed_count"] == 1
    assert summary["onn_total"] == 2
    active = summary["onn_items"][0]
    assert active["kind"] == "onn"
    assert active["id"] == 195
    assert active["current_step"] == "本体结构"
    assert active["current_step_progress"] == 43
    assert summary["onn_items"][1]["error_message"] == "无法连接 M3 服务"
    # 失败 run 的「当前步骤」必须指向失败的那一步，而不是后面被跳过的步骤。
    assert summary["onn_items"][1]["current_step"] == "本体结构"
    # 胶囊口径必须与插件「一键同步历史」一致：只取 one_click，单步同步不进胶囊。
    assert any("run_mode=?" in sql for sql, _ in conn.calls)
    assert any("one_click" in params for _, params in conn.calls)


class _FakeReleaseBatchConn:
    """给 `summarize_release_batches` 用的最小假连接：只验证 SQL 契约与归一结果。"""

    def __init__(self):
        self.calls: list[tuple[str, tuple]] = []

    def execute(self, sql, params=()):
        self.calls.append((sql, tuple(params)))
        if "from release_batches" in sql:
            if "count(*) as c" in sql:
                return _FakeResult([{"status": "completed", "c": 2}])
            return _FakeResult([])
        if "from onn_sync_runs" in sql:
            return _FakeResult([])
        if "from onn_sync_run_steps" in sql:
            return _FakeResult([])
        if "from execution_tasks" in sql:
            return _FakeResult([])
        raise AssertionError(f"unexpected SQL: {sql}")

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


@pytest.mark.asyncio
async def test_active_summary_excludes_onn_internal_release_batch(monkeypatch):
    """ONN 数据步骤的内嵌批次不能单独再算一条，否则同一次同步显示两遍、计数变 2。"""

    conn = _FakeReleaseBatchConn()
    monkeypatch.setattr(main, "db_conn", lambda: conn)

    response = await main.summarize_release_batches(601)
    data = response.data

    assert data["active_count"] == 0
    batched_sql = [sql for sql, _ in conn.calls if "from release_batches" in sql]
    assert batched_sql
    for sql in batched_sql:
        assert "not exists" in sql
        assert "join onn_sync_run_steps" in sql
        assert "->>'batch_id'" in sql
        # Exclude only wrappers actually exposed by summarize_onn_sync_runs.
        assert "r.run_mode='one_click'" in sql


@pytest.mark.asyncio
async def test_class_creation_is_batched_and_bounded(monkeypatch):
    """用户 2026-10-21 拍板：建类按批并发（一次 3/5/10 个），不能全部一起。"""

    class_count = 12
    content = {
        "namespace": "create namespace /demo",
        "class_creates": [f"create class /demo/c{i}" for i in range(class_count)],
        "removed_relationships": [],
        "removed_classes": [],
        "renamed_fields": [],
        "removed_fields": [],
        "added_fields": [],
        "relationships": ["create edge type demo.rel 'rel'"],
        "relationship_types": ["rel"],
    }

    async def fake_preview(*_args, **_kwargs):
        return {
            "namespace": "demo_ns",
            "summary": {},
            "content": content,
            "type_mismatches": [],
        }

    async def fake_resolve(*_args, **_kwargs):
        return True, "ok", "Basic x", "https://m3.test"

    in_flight = 0
    max_in_flight = 0
    executed: list[str] = []

    async def fake_m3_request(
        endpoint,
        auth_header,
        mql,
        *,
        client=None,
        attempts=1,
        retry_stats=None,
        **_kwargs,
    ):
        nonlocal in_flight, max_in_flight
        in_flight += 1
        max_in_flight = max(max_in_flight, in_flight)
        try:
            await asyncio.sleep(0.01)
            executed.append(mql)
            return {"status": "ok"}
        finally:
            in_flight -= 1

    async def fake_validate(*_args, **_kwargs):
        return {"verified": True, "checked": 1, "matched": 1, "missing": []}

    monkeypatch.setattr(
        main, "get_target_detail",
        lambda project_id, target_id: {"id": target_id, "is_active": True},
    )
    monkeypatch.setattr(
        main, "get_namespace_row",
        lambda project_id, namespace_id=None, namespace_name=None: {
            "id": namespace_id or 1, "name": "demo_ns",
        },
    )
    monkeypatch.setattr(main, "build_ontology_preview", fake_preview)
    monkeypatch.setattr(main, "resolve_m3_target", fake_resolve)
    monkeypatch.setattr(main, "m3_request", fake_m3_request)
    monkeypatch.setattr(
        main, "validate_remote_relation_types_after_structure_sync", fake_validate,
    )
    monkeypatch.setattr(
        main, "create_remote_operation",
        lambda **kwargs: {
            "id": 1,
            "operation_code": "op",
            "operation_type": kwargs["operation_type"],
            "error_message": None,
        },
    )
    monkeypatch.setattr(main.settings, "M3_STRUCTURE_CLASS_CONCURRENCY", 3)

    result = await main.execute_ontology_structure_sync(
        42, namespace_id=3, target_id=8, publication_plan={},
    )

    assert result["status"] == "completed"
    assert max_in_flight <= 3
    assert result["summary"]["m3_structure_class_concurrency"] == 3
    # 阶段顺序：命名空间 →（批内并发）建类 → 关系类型；字段阶段此处为空。
    assert executed[0] == "create namespace /demo"
    assert executed[-1] == "create edge type demo.rel 'rel'"
    assert set(executed[1:-1]) == set(content["class_creates"])


@pytest.mark.asyncio
async def test_structure_sync_reports_step_progress_while_running(monkeypatch):
    """结构同步期间必须回写步骤进度，否则界面一直停在 2%（用户 2026-10-21 报障）。"""

    content = {
        "namespace": "create namespace /demo",
        "class_creates": [f"create class /demo/c{i}" for i in range(4)],
        "removed_relationships": [],
        "removed_classes": [],
        "renamed_fields": [],
        "removed_fields": [],
        "added_fields": [],
        "relationships": ["create edge type demo.rel 'rel'"],
        "relationship_types": ["rel"],
    }

    async def fake_preview(*_args, **_kwargs):
        return {
            "namespace": "demo_ns",
            "summary": {},
            "content": content,
            "type_mismatches": [],
        }

    async def fake_resolve(*_args, **_kwargs):
        return True, "ok", "Basic x", "https://m3.test"

    async def fake_m3_request(*_args, **_kwargs):
        return {"status": "ok"}

    async def fake_validate(*_args, **_kwargs):
        return {"verified": True, "checked": 1, "matched": 1, "missing": []}

    reports: list[tuple[int, int, str]] = []
    refreshed: list[int] = []

    monkeypatch.setattr(
        main, "get_target_detail",
        lambda project_id, target_id: {"id": target_id, "is_active": True},
    )
    monkeypatch.setattr(
        main, "get_namespace_row",
        lambda project_id, namespace_id=None, namespace_name=None: {
            "id": namespace_id or 1, "name": "demo_ns",
        },
    )
    monkeypatch.setattr(main, "build_ontology_preview", fake_preview)
    monkeypatch.setattr(main, "resolve_m3_target", fake_resolve)
    monkeypatch.setattr(main, "m3_request", fake_m3_request)
    monkeypatch.setattr(
        main, "validate_remote_relation_types_after_structure_sync", fake_validate,
    )
    monkeypatch.setattr(
        main, "update_onn_sync_step",
        lambda step_id, **kwargs: reports.append(
            (step_id, kwargs["progress_percent"], kwargs["summary"]["message"])
        ),
    )
    monkeypatch.setattr(
        main, "refresh_onn_sync_run_status", lambda run_id: refreshed.append(run_id),
    )
    monkeypatch.setattr(
        main, "create_remote_operation",
        lambda **kwargs: {
            "id": 1,
            "operation_code": "op",
            "operation_type": kwargs["operation_type"],
            "error_message": None,
        },
    )

    await main.execute_ontology_structure_sync(
        42,
        namespace_id=3,
        target_id=8,
        publication_plan={},
        step_id=607,
        run_id=195,
    )

    assert reports, "结构同步期间必须至少上报一次进度"
    # 6 条语句（命名空间 + 4 类 + 1 关系）：进度应落在 10~95 且逐步上升。
    assert all(step_id == 607 for step_id, _, _ in reports)
    percents = [percent for _, percent, _ in reports]
    assert percents == sorted(percents)
    assert 10 < percents[0] <= 95
    assert percents[-1] <= 95
    assert any("创建类" in message for _, _, message in reports)
    assert refreshed and all(run_id == 195 for run_id in refreshed)
