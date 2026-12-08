"""2026-11-04 D3 回归：执行模式的运行时上下文 URL 必须携带 require_published_candidate。

未发布模型曾因 `DATA_SYNC_LINEAGE_EXECUTION` 降级 lineage 并绕过「已发布候选」校验，
导致项目 409（0 version/0 candidate）也能创建同步批次。这里锁住 scope 投影白名单。
"""

from app.main import runtime_context_scope_config, runtime_context_url_with_scope


def test_require_published_candidate_is_projected_when_true():
    projected = runtime_context_scope_config({"require_published_candidate": True})
    assert projected.get("require_published_candidate") is True


def test_require_published_candidate_absent_by_default():
    assert "require_published_candidate" not in runtime_context_scope_config({"namespace": "ns"})


def test_runtime_context_url_carries_require_published_candidate():
    url = runtime_context_url_with_scope(
        "http://backend:8080/api/v1/plugins/runtime-context/p/projects/409",
        scope_type="full",
        scope_config={"namespace": "project_409_ontology", "require_published_candidate": True},
        runtime_mode="lineage",
    )
    assert "require_published_candidate" in url
    assert "runtime_mode=lineage" in url


def test_runtime_context_url_does_not_leak_credentials():
    """scope 投影只允许白名单字段：凭据类 key 不得进入 URL（安全回归）。"""

    url = runtime_context_url_with_scope(
        "http://backend:8080/api/v1/plugins/runtime-context/p/projects/1",
        scope_type="full",
        scope_config={
            "namespace": "ns",
            "require_published_candidate": True,
            "password": "secret",
            "auth_config": {"password": "secret"},
        },
        runtime_mode="execution",
    )
    assert "secret" not in url
