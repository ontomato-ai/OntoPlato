# -*- coding: utf-8 -*-
"""M3 自带（系统）命名空间判定规则的回归（2026-10-19）。

真实 M3 服务器（dataagent-demo-test001）实测根命名空间里带 `matrix`、`memory`、
`my_namespace_sys`、`my_namespace_sys_log`——它们是 M3 自身的元数据/记忆/系统日志。
把它们导进本平台，用户会对着系统数据建模、发布，甚至「清空数据 / 结构收敛」，
很容易把 M3 基础设施数据写坏，因此服务端候选列表必须剔除它们。
"""

from __future__ import annotations

from app.targets.m3.builtin_namespaces import (
    filter_m3_builtin_namespaces,
    is_m3_builtin_namespace,
    normalize_namespace_name,
)


def test_exact_builtin_namespaces_are_filtered():
    for name in (
        "matrix",
        "memory",
        "my_namespace_sys",
        "my_namespace_sys_log",
        # M3 返回的 name 形如 /matrix，大小写也不保证
        "/matrix",
        "/MEMORY",
        " my_namespace_sys ",
    ):
        assert is_m3_builtin_namespace(name) is True, name


def test_system_namespace_prefix_family_is_filtered_but_user_names_are_kept():
    # 同前缀的系统兄弟（未来 M3 再补 *_xxx 也一起挡掉）
    assert is_m3_builtin_namespace("my_namespace_sys_audit") is True
    # 用户自建、只是名字相近的命名空间不能被误伤
    assert is_m3_builtin_namespace("my_namespace_system_demo") is False
    assert is_m3_builtin_namespace("matrix_demo") is False
    assert is_m3_builtin_namespace("memory_center") is False
    assert is_m3_builtin_namespace("default") is False
    assert is_m3_builtin_namespace("project_29_ontology") is False
    assert is_m3_builtin_namespace("") is False
    assert is_m3_builtin_namespace(None) is False


def test_normalize_namespace_name_strips_slash_and_lowercases():
    assert normalize_namespace_name(" /My_NS ") == "my_ns"
    assert normalize_namespace_name(None) == ""


def test_filter_m3_builtin_namespaces_keeps_order_and_dedupes():
    filtered = filter_m3_builtin_namespaces(
        ["/matrix", "demo_ns", "MEMORY", "my_namespace_sys", "matrix", "my_namespace_sys_log"]
    )

    assert filtered == ["matrix", "memory", "my_namespace_sys", "my_namespace_sys_log"]
