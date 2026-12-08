"""问数「业务术语」双形态适配：老版本 `/bussinessterm/*` ↔ 4.0 并入业务知识。

真机事实（2026-10-16，见 `docs/lessons/bugs.md` 同日条目）：

- 4.0 移除了 `/bussinessterm/*`，网关对未知路径回 **HTTP 500 + Spring 错误体**（不是 404）；
- 4.0 把老术语迁成业务知识：`knowledgeID=legacy-term-<hash>`、`knowledgeTags=["业务术语"]`、
  `knowledgeText` 形如 `术语：X\n同义词：…\n含义：…\n示例：…`；
- 4.0 的 `getBussinessKnowledge` 回的是 **dict(knowledgeID → 记录)**，老版本/术语接口是数组。
"""

from __future__ import annotations

import httpx
import pytest

from app.targets.smartqa import semantics as sem


@pytest.fixture(autouse=True)
def _clear_term_mode_cache():
    sem._TERM_MODE_CACHE.clear()
    sem._TERM_MODE_RESOLVED.clear()
    yield
    sem._TERM_MODE_CACHE.clear()
    sem._TERM_MODE_RESOLVED.clear()


def _target() -> dict:
    return {
        "id": 9901,
        "target_key": "primary_smart_qa",
        "target_type": "smart_qa",
        "name": "问数系统",
        "endpoint": "http://smartqa.local",
        "config": {"business_access_mode": "direct", "backend_url": "http://smartqa.local"},
        "auth_config": {"username": "admin", "password": "secret"},
    }


def test_term_knowledge_text_matches_official_migration_format():
    text = sem.term_knowledge_text(
        name="毛利率",
        aliases=["毛利", "毛利润率"],
        description="项目毛利与收入的比值。",
        examples=["毛利是多少"],
    )
    assert text == "术语：毛利率\n同义词：毛利, 毛利润率\n含义：项目毛利与收入的比值。\n示例：毛利是多少"

    parsed = sem.parse_term_knowledge_text(text)
    assert parsed["name"] == "毛利率"
    assert parsed["aliases"] == ["毛利", "毛利润率"]
    assert parsed["description"] == "项目毛利与收入的比值。"
    assert parsed["examples"] == ["毛利是多少"]


def test_parse_term_knowledge_text_handles_official_sample_and_free_text():
    official = "术语：毛利率\n同义词：毛利, 毛利润率\n含义：项目毛利与收入的比值。\n示例：\n"
    parsed = sem.parse_term_knowledge_text(official)
    assert parsed["name"] == "毛利率"
    assert parsed["aliases"] == ["毛利", "毛利润率"]
    assert parsed["examples"] == []

    # 不是已知格式：整段进「含义」，不丢内容
    fallback = sem.parse_term_knowledge_text("客户回款规则：以合同为准")
    assert fallback["name"] == ""
    assert fallback["description"] == "客户回款规则：以合同为准"


def test_contract_switches_term_to_business_knowledge_endpoints():
    legacy = sem.smartqa_semantic_contract("term")
    assert legacy["list_path"] == "/bussinessterm/getall"
    assert legacy["remote_id_field"] == "termID"

    modern = sem.smartqa_semantic_contract("term", term_uses_knowledge=True)
    assert modern["list_path"] == "/admin/getBussinessKnowledge"
    assert modern["add_path"] == "/admin/addBussinessKnowledge"
    assert modern["remote_id_field"] == "knowledgeID"
    # 归一化后仍是术语口径（本地字段不变），只是远端 ID 字段换了
    assert modern["id_field"] == "termID"
    assert modern["compare_fields"] == ["termName", "termAlias", "termDescription", "termExample"]


def test_compile_term_payload_keeps_term_fields_and_request_translates_to_knowledge():
    asset = {
        "id": 1,
        "project_id": 9901,
        "asset_type": "term",
        "name": "毛利率",
        "aliases": ["毛利"],
        "description": "项目毛利与收入的比值。",
        "metadata": {"smartqa": {"external_id": "term-uuid"}, "examples": ["毛利是多少"]},
    }
    # 比对口径始终是术语字段（不因远端形态改变，否则会比对出假差异）
    compiled = sem.compile_smartqa_semantic_payload(asset)
    assert compiled["termID"] == "term-uuid" and compiled["termName"] == "毛利率"
    assert "knowledgeID" not in compiled

    legacy_request = sem.smartqa_remote_request_payload(
        compiled, asset_type="term", term_uses_knowledge=False, external_id="term-uuid"
    )
    assert legacy_request["termID"] == "term-uuid" and "knowledgeID" not in legacy_request

    modern_request = sem.smartqa_remote_request_payload(
        compiled, asset_type="term", term_uses_knowledge=True, external_id="term-uuid"
    )
    assert modern_request["knowledgeID"] == "term-uuid"
    assert modern_request["knowledgeTitle"] == "毛利率"
    assert modern_request["knowledgeTags"] == [sem.TERM_KNOWLEDGE_TAG]
    assert modern_request["knowledgeText"] == "术语：毛利率\n同义词：毛利\n含义：项目毛利与收入的比值。\n示例：毛利是多少"


def test_remote_items_partition_by_term_tag_only_on_new_versions():
    rows = [
        {"knowledgeID": "legacy-term-1", "knowledgeTitle": "毛利率", "knowledgeTags": ["业务术语"],
         "knowledgeText": "术语：毛利率\n同义词：毛利\n含义：比值。\n示例：\n"},
        {"knowledgeID": "knowledge-2", "knowledgeTitle": "回款规则", "knowledgeTags": ["规则"],
         "knowledgeText": "以合同为准"},
    ]

    term_rows = sem.normalize_remote_semantic_items(rows, asset_type="term", term_uses_knowledge=True)
    assert [row["termID"] for row in term_rows] == ["legacy-term-1"]
    assert term_rows[0]["termName"] == "毛利率"
    assert term_rows[0]["termAlias"] == "毛利"
    assert term_rows[0]["termDescription"] == "比值。"

    rule_rows = sem.normalize_remote_semantic_items(rows, asset_type="rule", term_uses_knowledge=True)
    assert [row["knowledgeID"] for row in rule_rows] == ["knowledge-2"]

    # 老版本：术语在独立接口里，业务知识不按标签分区（避免误杀用户自己打的标签）
    assert sem.normalize_remote_semantic_items(rows, asset_type="rule", term_uses_knowledge=False) == rows


@pytest.mark.asyncio
async def test_term_mode_probe_detects_new_version_and_legacy():
    async def new_version(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            500,
            json={"status": 500, "error": "Internal Server Error", "path": "/bussinessterm/getall"},
        )

    async def legacy(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"success": True, "data": [{"termID": "t1", "termName": "客户"}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(new_version)) as client:
        # 4.0：独立术语接口没了 ⇒ True（术语走业务知识）
        assert await sem.smartqa_term_uses_knowledge(
            client, endpoint="http://smartqa.local", auth={"business_access_mode": "direct", "backend_url": "http://smartqa.local"}, tk="tk"
        ) is True
        assert sem.resolved_smartqa_term_uses_knowledge("http://smartqa.local") is True

    sem._TERM_MODE_CACHE.clear()
    sem._TERM_MODE_RESOLVED.clear()
    async with httpx.AsyncClient(transport=httpx.MockTransport(legacy)) as client:
        # 老版本：独立术语接口还在 ⇒ False（继续走 /bussinessterm/*）
        assert await sem.smartqa_term_uses_knowledge(
            client, endpoint="http://smartqa.local", auth={"business_access_mode": "direct", "backend_url": "http://smartqa.local"}, tk="tk"
        ) is False


@pytest.mark.asyncio
async def test_publish_term_writes_business_knowledge_on_new_version(monkeypatch):
    """4.0：发布术语必须落到业务知识接口，正文/标签按官方迁移格式。"""

    mode_calls: list[str] = []
    remote_rows: list[dict] = []
    posted: list[tuple[str, dict]] = []

    async def probe_handler(request: httpx.Request) -> httpx.Response:
        mode_calls.append(request.url.path)
        return httpx.Response(
            500,
            json={"status": 500, "error": "Internal Server Error", "path": "/bussinessterm/getall"},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(probe_handler)) as client:
        await sem.smartqa_term_uses_knowledge(
            client,
            endpoint="http://smartqa.local",
            auth={"business_access_mode": "direct", "backend_url": "http://smartqa.local"},
            tk="tk",
        )

    async def fake_fetch(project_id=None, target_id=None, asset_type=None, target_override=None):
        return _target(), {"term": [], "rule": []}

    async def fake_token(*_args, **_kwargs):
        return "tk"

    async def fake_post(client, *, endpoint, auth, path, tk, payload):
        posted.append((path, payload))
        if path.endswith("getBussinessKnowledge"):
            return {"success": True, "data": {row["knowledgeID"]: row for row in remote_rows}}
        if path.endswith("addBussinessKnowledge"):
            remote_rows.append({
                "knowledgeID": "knowledge-new",
                "knowledgeTitle": payload.get("knowledgeTitle"),
                "knowledgeText": payload.get("knowledgeText"),
                "knowledgeTags": payload.get("knowledgeTags"),
                "status": 1,
            })
        return {"success": True}

    monkeypatch.setattr(sem, "fetch_smartqa_semantic_items", fake_fetch)
    monkeypatch.setattr(sem, "get_smartqa_token", fake_token)
    monkeypatch.setattr(sem, "smartqa_semantic_post", fake_post)

    asset = {
        "id": 5,
        "project_id": 9901,
        "asset_type": "term",
        "name": "毛利率",
        "aliases": ["毛利"],
        "description": "比值。",
        "metadata": {"examples": ["毛利是多少"]},
    }
    result = await sem.publish_semantics_to_smartqa(
        project_id=9901,
        asset_type="term",
        asset_ids=[5],
        target_id=None,
        auth_header="",
        context_url=None,
        local_assets=[asset],
        target_override=_target(),
    )

    assert result["status"] == "completed"
    add_calls = [payload for path, payload in posted if path.endswith("addBussinessKnowledge")]
    assert len(add_calls) == 1
    assert add_calls[0]["knowledgeTitle"] == "毛利率"
    assert add_calls[0]["knowledgeTags"] == [sem.TERM_KNOWLEDGE_TAG]
    assert add_calls[0]["knowledgeText"].startswith("术语：毛利率\n同义词：毛利\n含义：比值。\n示例：毛利是多少")
    assert not any(path.endswith("/bussinessterm/add") for path, _payload in posted)
    # 回读确认远端 ID（4.0 的 dict 形态列表也要能解析）
    assert result["results"][0]["external_id"] == "knowledge-new"
    assert result["asset_updates"][0]["metadata"]["smartqa"]["external_id"] == "knowledge-new"
    assert result["asset_updates"][0]["metadata"]["smartqa"]["resource_type"] == "business_knowledge"
