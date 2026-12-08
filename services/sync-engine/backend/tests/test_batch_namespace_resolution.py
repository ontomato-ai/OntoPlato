"""批次命名空间解析回归（真机缺陷 2026-09-20）。

缺陷：自动触发（`on_ontology_change`）创建的批次 `scope_config` 不带命名空间 →
计划 `publish_namespace` 回退**本体命名空间**（`project_196_ontology`），与手动一键同步
的目标命名空间（`test091701libo`）并存 → 目标端同一批源行生成两套 object_id、表行数翻倍。

本测试锁三条：
1. `scope_config` 已给 namespace → 原样返回，且**不调用**解析器（手动路径不受影响）；
2. 缺失 → 用项目默认命名空间解析，并把结果写回 scope_config（含 namespace_id）；
3. 解析不出（项目无命名空间）→ 返回 None，由上层决定报错/回退，不静默编造。
"""
from app.main import resolve_batch_scope_namespace


def test_keeps_explicit_scope_namespace_and_skips_resolver():
    calls = []

    def resolver(namespace_id):
        calls.append(namespace_id)
        return "不该被调用"

    scope = {"namespace": "test091701libo"}
    resolved = resolve_batch_scope_namespace(
        project_id=196, payload_namespace_id=None, scope_config=scope, namespace_resolver=resolver
    )

    assert resolved == "test091701libo"
    assert calls == []


def test_resolves_project_default_when_scope_namespace_missing():
    scope = {"trigger_type": "auto_ontology"}

    def resolver(namespace_id):
        scope["namespace"] = "test091701libo"
        scope.setdefault("namespace_id", 33)
        return "test091701libo"

    resolved = resolve_batch_scope_namespace(
        project_id=196, payload_namespace_id=None, scope_config=scope, namespace_resolver=resolver
    )

    assert resolved == "test091701libo"
    assert scope["namespace"] == "test091701libo"
    assert scope["namespace_id"] == 33


def test_returns_none_when_no_namespace_can_be_resolved():
    scope = {"trigger_type": "auto_ontology"}

    resolved = resolve_batch_scope_namespace(
        project_id=196, payload_namespace_id=None, scope_config=scope,
        namespace_resolver=lambda _namespace_id: None,
    )

    assert resolved is None
    assert "namespace" not in scope
