"""数据同步侧「字段 ID ← 行数据 key」绑定与记录 ID 回退回归。

真机背景（2026-10-20，项目 591 / 明道云）：平台字段名是字段定义 ID（6acaff…），
而行数据 key 是 alias（biz_mtg_name）。控制面已按字段定义候选把行 key 绑回字段 ID，
并把候选随 source access grant 下发给同步侧；同步侧必须按同一规则绑定，否则发布
读到的字段全为空。这里锁定 grant 解析、行绑定与 `_id` 回退。
"""
from __future__ import annotations

import httpx

from app.sources.http_api import SourceAccessGrant
from app.sources.providers.generic_rest import GenericRestSourceAdapter


def _grant(provider_config, *, field_bindings=None):
    payload = {
        "connector_key": "http_api",
        "provider_key": "mingdao_hap",
        "provider_version": "1",
        "runtime_kind": "declarative_rest_json",
        "resource_id": "meetings",
        "expires_at": "2099-01-01T00:00:00Z",
        "base_url": "https://93.184.216.34",
        "headers": {"Authorization": "Bearer secret"},
        "provider_config": provider_config,
    }
    if field_bindings is not None:
        payload["field_bindings"] = field_bindings
    return SourceAccessGrant.from_payload(
        payload,
        expected_connector="http_api",
        expected_provider="mingdao_hap",
        expected_provider_version="1",
        expected_resource="meetings",
        allowed_hosts={"93.184.216.34"},
    )


def test_grant_parses_field_bindings():
    grant = _grant(
        {"resource_path": "/v1/meetings/rows"},
        field_bindings={"6acaff78": ["biz_mtg_name", "6acaff78"]},
    )
    assert grant.field_bindings == {"6acaff78": ["biz_mtg_name", "6acaff78"]}


def test_iter_rows_binds_alias_to_field_id_and_falls_back_record_id():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "data": {
                    "rows": [
                        {
                            "_id": "row-1",
                            "biz_mtg_name": "2026-09-29 AI应用场景分享",
                            "biz_mtg_date": "2026-09-29",
                        }
                    ],
                    "total": 1,
                }
            },
            request=request,
        )

    config = {
        "base_url": "https://93.184.216.34",
        "resource_path": "/v1/meetings/rows",
        "method": "POST",
        "record_path": "data.rows",
        # 明道云配置里的 id 是字段 ID 属性，行数据里没有这个 key：
        # 必须回退到 `_id`，否则增量游标退化成 row-N。
        "id_field": "id",
    }
    grant = _grant(
        config,
        field_bindings={
            "6acaff78": ["biz_mtg_name", "6acaff78"],
            "6acaff79": ["biz_mtg_date", "6acaff79"],
        },
    )
    adapter = GenericRestSourceAdapter()
    rows = list(
        adapter.iter_rows(
            grant=grant,
            after_row_index=-1,
            batch_size=10,
            read_context={"read_mode": "full"},
            transport=httpx.MockTransport(handler),
        )
    )
    assert len(rows) == 1
    data = rows[0]["data"]
    assert data["6acaff78"] == "2026-09-29 AI应用场景分享"
    assert data["6acaff79"] == "2026-09-29"
    # 原始 alias 仍保留，便于排障与兼容旧映射
    assert data["biz_mtg_name"] == "2026-09-29 AI应用场景分享"
    assert rows[0]["source_cursor"]["record_id"] == "row-1"
