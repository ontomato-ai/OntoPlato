# -*- coding: utf-8 -*-
"""M3 对象 RID 的**唯一语法**：写入与回读同源（2026-10-10 生产缺陷）。

真机现场（生产项目 12 / 同步记录 #50）：
对象 RID `gc_energy2_weather_observation:2025-08-19 06:00` —— **拿日期时间当身份、值里带空格**。
写入路径只转义单引号、其余原样落库，所以它**真的写进了 M3**（39,480 对象 / 29,612 关系都成功）；
但回读校验当时另写了一套更窄的正则（不允许空格），于是任务跑到 100% 才报
「M3 关系查询节点 ID 无效」。根因是"能写不能读"：同一条身份在两处有两套语法。

现在锁定：
1. **一套语法**（`app/targets/m3/schema.py::m3_rid_token_issue`）：写入前先校验、回读用它判定；
2. 带空格的合法时间戳身份**能写能读**（修掉 #50 的假失败）；
3. 真正无法精确回查的字符（双引号/反斜杠/通配星号/控制字符/空片段）
   在**写入前**就被拒，并给出可执行出路（hash_v1 或换稳定业务键），不再等到最后一步；
   **2026-10-19 放宽**：`/`、`;`、`'`、全角标点等都只是 M3 引号内的普通字面量，
   write / `where id=` 精确查询 / 建关系 / 删除全部实测可用，不再当作不可回查；
4. 身份表达式渲染 date/datetime 时与平台侧同口径（ISO-8601），避免两侧算出两个 RID。
"""

from __future__ import annotations

from datetime import datetime

import pytest

from app.targets.m3.preview import m3_node_pattern
from app.targets.m3.schema import (
    M3_RID_PATTERN,
    m3_identity_token_hint,
    m3_object_rid,
    m3_rid_token_issue,
)

# 生产现场那条（原样复刻）
PRODUCTION_RID = "gc_energy2_weather_observation:2025-08-19 06:00"


def test_timestamp_identity_with_space_round_trips():
    """#50 的根因回归：写入能过、回读也必须能过（同一套语法）。"""

    rid = m3_object_rid("gc_energy2", "weather_observation", PRODUCTION_RID)
    assert rid == PRODUCTION_RID
    assert m3_node_pattern(rid, allow_wildcard=False) == PRODUCTION_RID
    assert m3_rid_token_issue(rid) is None


@pytest.mark.parametrize(
    ("value", "expected_reason"),
    [
        ('cls:a"b', "双引号"),
        ("cls:a\\b", "反斜杠"),
        ("cls:a*b", "通配星号"),
        ("cls:a\tb", "控制字符"),
        ("cls:a\nb", "控制字符"),
        ("cls:a::b", "空片段"),
        ("cls: a", "首尾有空白"),
    ],
)
def test_unqueryable_identity_is_rejected_with_a_reason(value, expected_reason):
    issue = m3_rid_token_issue(value)
    assert issue is not None
    assert expected_reason in issue


@pytest.mark.parametrize(
    "value",
    [
        # 2026-10-19 放宽（真机实测）：这些字符在 MQL 里只是引号内字面量
        "ns_cls:test_room:B3-1F-水泵房/蓄冷罐间",
        "ns_cls:room;B101",
        "ns_cls:O'Brien",
        "ns_cls:机房（B1）",
        "ns_cls:2025-08-19 06:00",
    ],
)
def test_previously_rejected_punctuation_round_trips(value):
    """斜杠/分号/单引号/全角标点必须能写能读（同一套语法）。"""

    assert m3_rid_token_issue(value) is None
    assert m3_node_pattern(value, allow_wildcard=False) == value


def test_write_path_rejects_unqueryable_rid_before_writing():
    """默认（需要回查的调用方）：不可回查的身份当场被拒，并给出 hash_v1 / 稳定业务键的出路。"""

    from app.m3_incremental import M3ValueError

    with pytest.raises(M3ValueError) as excinfo:
        m3_object_rid("ns", "cls", 'ns_cls:ab"cd')

    assert excinfo.value.code == "invalid_m3_object_rid"
    assert "双引号" in str(excinfo.value)
    assert "hash_v1" in str(excinfo.value)
    assert m3_identity_token_hint() in str(excinfo.value)


def test_sink_finish_completes_and_traces_when_identity_is_not_queryable():
    """存量现场回归（2026-10-11）：只写对象、没有关系要回读时，身份不可回查**不再让整批失败**，
    但 sink 结果必须带出留痕——否则"以后一加关系就失败"事后查不出缘由。"""

    import asyncio

    import httpx

    from app.targets.base import PipelineRunContext
    from app.targets.m3.sink import M3Sink

    async def handler(request):
        if request.method == "GET":
            # 根清单/类字段读取：返回空（命名空间新建），结构收敛按"无可收敛内容"留痕
            return httpx.Response(200, json={"status": "ok", "message": []})
        return httpx.Response(200, json={"status": "ok"})

    plan = {
        "contract": "data-sync-plan/v1",
        "project_id": 42,
        "plan_id": "dsp-plan",
        "plan_checksum": "a" * 64,
        "ontology": {
            "publish_namespace": "ns",
            "classes": [{
                "class_name": "weather_observation",
                "attributes": [{"attr_key": "station", "field_name": "station", "data_type": "string"}],
            }],
            "relationships": [],
        },
        "mapping": {"contract": "mapping-ir-bundle/v1", "rules": []},
        "sources": [],
        "quality_policy": {},
    }

    async def execute():
        sink = M3Sink(
            {
                "id": 9,
                "endpoint": "http://m3.test",
                "auth_config": {"company": "wecise", "username": "admin", "password": "admin"},
            },
            concurrency=2,
            transport_factory=lambda target, timeout: __import__(
                "app.targets.m3.client", fromlist=["M3Transport"]
            ).M3Transport.connect(target, timeout=timeout, transport=httpx.MockTransport(handler)),
        )
        await sink.open(PipelineRunContext("run", 42, None, "dsp-plan", "a" * 64, plan))
        await sink.write_objects([{
            "class_name": "weather_observation",
            "object_id": 'ns_weather_observation:ab"cd',
            "values": {"station": "S1"},
        }])
        return await sink.finish()

    result = asyncio.run(execute())
    assert result["object_count"] == 1
    assert result["unqueryable_object_identity_count"] == 1
    assert [item["kind"] for item in result["unqueryable_object_identities"]] == [
        "unqueryable_object_identity",
    ]
    # 没有关系要回读 ⇒ 校验不阻断，整批仍然完成
    assert result["relation_verification"]["verified"] is True


# ── 分级口径（2026-10-11 用户拍板）：写入对象宽容 + 留痕；查询类动作严格 ──────────
# 为什么：客户现场**已发布身份**不能因为新增校验断流（有些项目只写对象数据、不跑关系回读）；
# 但"按 RID 精确查询"的动作（关系端点/关系回读/按 ID 删除）必须严格，否则失败会推迟到
# 更晚、更难查的地方。

def test_object_write_tolerates_unqueryable_identity():
    from app.m3_incremental import M3ValueError

    rid = m3_object_rid("ns", "cls", 'ns_cls:ab"cd', require_queryable=False)
    assert rid == 'ns_cls:ab"cd'
    assert m3_rid_token_issue(rid) is not None  # 仍然"不可回查"，只是这一步不拦
    # 默认仍是严格的：同一个值在需要回查的调用方那里必须失败
    with pytest.raises(M3ValueError):
        m3_object_rid("ns", "cls", 'ns_cls:ab"cd')


def _plan_with_object() -> dict:
    return {
        "ontology": {
            "publish_namespace": "ns",
            "classes": [{
                "class_name": "weather_observation",
                "name_zh": "气象观测",
                "attributes": [
                    {"field_name": "station", "type": "varchar"},
                ],
            }],
            "relationships": [],
        },
    }


def test_contract_traces_unqueryable_identities_without_blocking_object_write():
    """写入对象的步骤不阻断，但契约必须逐条留痕（计数不受样例上限限制）。"""

    from app.targets.m3.mql import M3MQLContract

    contract = M3MQLContract(_plan_with_object())
    statement = contract.object_statement({
        "class_name": "weather_observation",
        "object_id": "ns_weather_observation:2025-08-19 06:00",  # 带空格：合法，不该产生留痕
        "values": {"station": "S1"},
    })
    assert "2025-08-19 06:00" in statement
    assert contract.unqueryable_object_identity_count == 0

    contract.object_statement({
        "class_name": "weather_observation",
        "object_id": 'ns_weather_observation:ab"cd',  # 含双引号：写入放行，但要留痕
        "values": {"station": "S2"},
    })
    assert contract.unqueryable_object_identity_count == 1
    entry = contract.unqueryable_object_identities[0]
    assert entry["kind"] == "unqueryable_object_identity"
    assert entry["class"] == "weather_observation"
    assert "双引号" in entry["reason"]
    assert "关系" in entry["impact"] and "hash_v1" in entry["impact"]


def test_contract_still_refuses_unqueryable_endpoint_and_delete():
    """关系端点与按 ID 删除都是"精确查询"，必须继续严格失败。"""

    import pytest as _pytest

    from app.targets.m3.mql import M3MQLContract

    contract = M3MQLContract({
        "ontology": {
            "publish_namespace": "ns",
            "classes": [
                {"class_name": "weather_observation", "attributes": [{"field_name": "station", "type": "varchar"}]},
                {"class_name": "forecast_record", "attributes": [{"field_name": "station", "type": "varchar"}]},
            ],
            "relationships": [{
                "relationship_key": "supports",
                "edge_name": "supports",
                "from_class": "weather_observation",
                "to_class": "forecast_record",
                "materialization_mode": "source_backed",
                "materialization_status": "validated",
            }],
        },
    })
    with _pytest.raises(Exception):
        contract.relation_statement({
            "relationship_key": "supports",
            "from_class": "weather_observation",
            "to_class": "forecast_record",
            "from_id": 'ns_weather_observation:ab"cd',
            "to_id": "ns_forecast_record:ok",
        })
    with _pytest.raises(Exception):
        contract.delete_object_statement({
            "class_name": "weather_observation",
            "object_id": 'ns_weather_observation:ab"cd',
        })


def test_readback_and_write_use_the_same_pattern():
    """两侧共用 `M3_RID_PATTERN`：改一处必须两处都变（防再次分叉）。"""

    import re

    assert re.fullmatch(M3_RID_PATTERN, PRODUCTION_RID)
    assert re.fullmatch(M3_RID_PATTERN, "ns_cls:AB(01),02")
    assert re.fullmatch(M3_RID_PATTERN, "ns_cls:MO-2025#1")
    # 2026-10-19 放宽：斜杠/分号/单引号/全角标点都是引号内的安全字面量。
    assert re.fullmatch(M3_RID_PATTERN, "ns_cls:test_room:B3-1F-水泵房/蓄冷罐间")
    assert re.fullmatch(M3_RID_PATTERN, "ns_cls:room;B101")
    assert re.fullmatch(M3_RID_PATTERN, "ns_cls:O'Brien")
    assert re.fullmatch(M3_RID_PATTERN, "ns_cls:机房（B1）")
    # 仍禁止：双引号/反斜杠/星号（精确 RID）/控制字符
    for forbidden in ('ns_cls:a"b', "ns_cls:a\\b", "ns_cls:a*b", "ns_cls:a\tb"):
        assert not re.fullmatch(M3_RID_PATTERN, forbidden), forbidden


def test_wildcard_still_works_for_patterns_only():
    assert m3_node_pattern("ns_cls:A*", allow_wildcard=True) == "ns_cls:A*"
    with pytest.raises(ValueError, match="通配星号"):
        m3_node_pattern("ns_cls:A*", allow_wildcard=False)


def test_identity_expression_renders_datetime_like_the_platform():
    """身份表达式渲染 date/datetime 必须与平台侧 `_json_safe_value` 同口径（ISO-8601）。

    以前这里用 `str(value)`，Python datetime 会渲染成 `2025-08-19 06:00:00`（空格分隔），
    平台侧是 `2025-08-19T06:00:00` ⇒ 同一个字段两侧算出**两个不同的对象 RID**。
    """

    from app.pipeline.mapping_ir import _render_expression

    rendered = _render_expression(
        "{namespace}_WeatherObservation:{weather_observation.observation_time}",
        namespace="gc_energy2",
        rows_by_table={"weather_observation": {"observation_time": datetime(2025, 8, 19, 6, 0)}},
    )
    assert rendered == "gc_energy2_WeatherObservation:2025-08-19T06:00:00"

    # 源侧本来就是字符串的（MySQL 常见）原样传递 —— 不再被本层改写
    rendered_text = _render_expression(
        "{namespace}_WeatherObservation:{weather_observation.observation_time}",
        namespace="gc_energy2",
        rows_by_table={"weather_observation": {"observation_time": "2025-08-19 06:00"}},
    )
    assert rendered_text == "gc_energy2_WeatherObservation:2025-08-19 06:00"
