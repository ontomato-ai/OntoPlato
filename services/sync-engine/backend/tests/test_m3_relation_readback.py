"""成功路径的关系回读明细必须落库（修复审计盲点）。"""

from __future__ import annotations

import importlib
import pytest


def test_relation_readback_preserves_written_composite_identity_punctuation():
    from app.api.schemas import M3RelationPreviewPayload
    from app.targets.m3.preview import build_m3_relation_match_mql
    from app.targets.m3.schema import m3_object_rid

    source = m3_object_rid("tx_zhangyj", "terminal", "coalesce(68E905028018,716859044520742912)")
    target = m3_object_rid("tx_zhangyj", "terminal_online_info", "AB(01),02")
    statement = build_m3_relation_match_mql(M3RelationPreviewPayload(
        source_id=source, target_id=target, namespace="TX-zhangyj",
        relation_name="connects", include_attributes=False,
    ))
    assert statement == (
        'match("tx_zhangyj_terminal:coalesce(68E905028018,716859044520742912)")'
        '-[:connects]->("tx_zhangyj_terminal_online_info:AB(01),02")'
    )


@pytest.mark.parametrize("suffix", [
    # 2026-10-19 放宽：引号 `"`、反斜杠、控制字符仍拒绝；单引号/分号/斜杠已是安全字面量
    #（脚本内的 `;` 不会逃逸出引号，真机 insert/where/delete 均通过）。
    'coalesce(A,\"B)', "coalesce(A,\\B)", "coalesce(A,\nB)",
    # 2026-10-10 从远程 feature/v3-2-0（ab41c3db6）取回这三条：日期身份允许**普通空格**，
    # 但制表/回车/空字符仍必须拒绝（不能图省事用 `\s`）。
    "2025-08-19\t06:00", "2025-08-19\r06:00", "2025-08-19\0 06:00",
])
def test_relation_readback_still_rejects_unsafe_identity_punctuation(suffix):
    from app.api.schemas import M3RelationPreviewPayload
    from app.targets.m3.preview import build_m3_relation_match_mql

    with pytest.raises(ValueError, match="节点 ID 无效"):
        build_m3_relation_match_mql(M3RelationPreviewPayload(
            source_id="tx_zhangyj_terminal:" + suffix,
            namespace="tx_zhangyj", relation_name="connects",
        ))


def test_relation_readback_allows_slash_semicolon_and_quote_in_identity():
    """2026-10-19 真机实测放宽：`/` `;` `'` 只是引号内字面量，回读 MATCH 必须放行。

    现场（用户报障）：对象身份 `test_room:B3-1F-水泵房/蓄冷罐间` 让全部关系写入失败。
    """

    from app.api.schemas import M3RelationPreviewPayload
    from app.targets.m3.preview import build_m3_relation_match_mql
    from app.targets.m3.schema import m3_object_rid

    source = m3_object_rid("test", "room", "B3-1F-水泵房/蓄冷罐间")
    target = m3_object_rid("test", "room", "B3-2F-机房;B101")
    statement = build_m3_relation_match_mql(M3RelationPreviewPayload(
        source_id=source, target_id=target, namespace="test",
        relation_name="contains", include_attributes=False,
    ))
    assert "B3-1F-水泵房/蓄冷罐间" in statement
    assert "B3-2F-机房;B101" in statement

    # 单引号与分号同样是引号内字面量：回读不应再拒绝（真机 where/delete 已通过）。
    for suffix in ("coalesce(A,'B)", "coalesce(A,B);drop"):
        build_m3_relation_match_mql(M3RelationPreviewPayload(
            source_id="tx_zhangyj_terminal:" + suffix,
            namespace="tx_zhangyj", relation_name="connects",
        ))


# ── 日期型身份（含空格）的端到端回读：生产项目 12 / 批次 #50 的现场 ──────────────
# 我方修复是"一份语法、写入与回读共用"，远程 v3-2-0 是"只放宽回读正则"（治标）。
# 这两个用例来自远程 ab41c3db6，**保留它们的价值在于覆盖真实 Sink 回读路径**
# （原报错对象 `gc_energy2_weather_observation:2025-08-19 06:00` 就是走这里）。
@pytest.mark.parametrize("identity", [
    "2025-08-19 06:00",
    "2025-08-19 06:00:00",
    "2025-08-19 06:00:00.123",
    "weather:2025-08-19 06:00",
])
def test_relation_readback_preserves_timestamp_identity_in_both_endpoints(identity):
    from app.api.schemas import M3RelationPreviewPayload
    from app.targets.m3.preview import build_m3_relation_match_mql
    from app.targets.m3.schema import m3_object_rid

    source = m3_object_rid("gc_energy2", "weather_observation", identity)
    target = m3_object_rid("gc_energy2", "forecast_record", identity)
    statement = build_m3_relation_match_mql(M3RelationPreviewPayload(
        source_id=source, target_id=target, namespace="gc_energy2",
        relation_name="supports", include_attributes=False,
    ))

    assert statement == (
        f'match("gc_energy2_weather_observation:{identity}")'
        f'-[:supports]->("gc_energy2_forecast_record:{identity}")'
    )


def test_sink_relation_readback_matches_written_timestamp_identity():
    import asyncio

    from app.targets.m3.mql import M3MQLContract
    from app.targets.m3.sink import M3Sink

    statements = []

    class Transport:
        async def execute(self, statement):
            statements.append(statement)
            return {
                "status": "ok",
                "message": [{"graph": {"edges": [{
                    "class": "supports",
                    "source": "gc_energy2_weather_observation:2025-08-19 06:00",
                    "target": "gc_energy2_forecast_record:65570fdf8a5b0e8f4c053d0c114b437f",
                }]}}],
            }

    sink = M3Sink({"id": 26}, relation_verify_delays=())
    sink._capture_relation_verification_payload({
        "relationship_key": "weather_supports_forecast",
        "from_class": "weather_observation",
        "from_id": "2025-08-19 06:00",
        "to_class": "forecast_record",
        "to_id": "65570fdf8a5b0e8f4c053d0c114b437f",
    }, M3MQLContract({"ontology": {
        "publish_namespace": "gc_energy2",
        "classes": [{"class_name": name, "attributes": []}
                    for name in ("weather_observation", "forecast_record")],
        "relationships": [{
            "relationship_key": "weather_supports_forecast", "edge_name": "supports",
            "from_class": "weather_observation", "to_class": "forecast_record",
            "materialization_status": "validated", "materialization_mode": "source_backed",
            "evidence_refs": [{"evidence_type": "relationship_source_validation",
                               "contract": "relationship_source_validation/v2", "status": "validated",
                               "relation_fetch": {"available": True, "endpoint_presence_verified": True}}],
        }],
    }}))

    verification = asyncio.run(sink._verify_relation_edges(Transport()))

    assert statements == [
        'match("gc_energy2_weather_observation:2025-08-19 06:00")'
        '-[:supports]->("gc_energy2_forecast_record:65570fdf8a5b0e8f4c053d0c114b437f")'
        ' with attr=(id,name,.*)'
    ]
    assert verification["verified"] is True
    assert verification["checked"] == verification["matched"] == 1
    assert verification["unmatched"] == 0


def test_merge_sink_relation_readback_records_real_readback():
    main = importlib.import_module("app.main")

    verification = {"verified": True, "mode": "publication_pipeline", "target_type": "m3"}
    sink_result = {
        "relation_verification": {
            "verified": True,
            "mode": "m3_match_relation_batch",
            "checked": 18,
            "matched": 18,
            "unmatched": 0,
            "request_count": 20,
            "samples": [{"relation": "involves", "matched": True, "edge_count": 1}],
        }
    }

    merged = main.merge_sink_relation_readback(verification, sink_result)

    assert merged["relation_readback"] == {
        "verified": True,
        "mode": "m3_match_relation_batch",
        "checked": 18,
        "matched": 18,
        "unmatched": 0,
        "sampled": True,
    }
    assert merged["relation_verification"]["samples"][0]["relation"] == "involves"
    # 原有管道级语义保持不变
    assert merged["verified"] is True
    assert merged["mode"] == "publication_pipeline"


def test_merge_sink_relation_readback_flags_empty_sampling():
    """一条都没采样时 verified=true 是空真，sampled 必须为 False。"""
    main = importlib.import_module("app.main")

    merged = main.merge_sink_relation_readback(
        {"verified": True, "mode": "publication_pipeline", "target_type": "m3"},
        {
            "relation_verification": {
                "verified": True,
                "mode": "m3_match_relation_batch",
                "checked": 0,
                "matched": 0,
                "unmatched": 0,
            }
        },
    )

    assert merged["relation_readback"]["sampled"] is False
    assert merged["relation_readback"]["checked"] == 0


def test_merge_sink_relation_readback_is_noop_without_sink_detail():
    main = importlib.import_module("app.main")

    verification = {"verified": True, "mode": "publication_pipeline", "target_type": "m3"}
    assert main.merge_sink_relation_readback(verification, {}) == verification
    assert main.merge_sink_relation_readback(verification, None) == verification
    assert "relation_readback" not in verification
