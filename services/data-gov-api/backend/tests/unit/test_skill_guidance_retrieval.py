import asyncio

from services.ai_runtime.capability_context import SkillGuidanceRetriever
from services.ai_runtime.contracts import EntryEvent
from services.ai_runtime.context_assembly import HarnessContextAssembler
from services.ai_runtime.skill_packages import SkillPackage, SkillPackageResolver


class FakeReranker:
    def __init__(self):
        self.calls = 0

    async def rerank(self, query, candidates):
        self.calls += 1
        return '{"skill_keys":["skill_b","skill_a"]}'


def _retriever(reranker):
    packages = {
        key: SkillPackage(
            skill_key=key,
            name="General guidance",
            module="data_governance",
        )
        for key in ("skill_a", "skill_b")
    }
    return SkillGuidanceRetriever(
        resolver=SkillPackageResolver(packages=packages),
        llm_reranker=reranker,
    )


def _entry():
    return EntryEvent(
        entry_id="entry-1",
        conversation_id="conversation-1",
        source="workbench",
        module="data_governance",
        user_input="Summarize orders",
    )


def test_skill_guidance_retrieval_can_skip_llm_rerank():
    reranker = FakeReranker()
    retriever = _retriever(reranker)

    candidates = asyncio.run(
        retriever.aretrieve(_entry(), limit=8, min_score=8.0, allow_llm_rerank=False)
    )

    assert reranker.calls == 0
    assert [candidate.skill_key for candidate in candidates] == ["skill_a", "skill_b"]


def test_skill_guidance_retrieval_keeps_llm_rerank_when_enabled():
    reranker = FakeReranker()
    retriever = _retriever(reranker)

    candidates = asyncio.run(
        retriever.aretrieve(_entry(), limit=8, min_score=8.0, allow_llm_rerank=True)
    )

    assert reranker.calls == 1
    assert [candidate.skill_key for candidate in candidates] == ["skill_b", "skill_a"]


def test_llm_rerank_is_skipped_for_self_routing_and_can_be_overridden(monkeypatch):
    monkeypatch.delenv("AI_RUNTIME_DEEP_SKILL_LLM_RERANK", raising=False)
    assert not HarnessContextAssembler._allow_llm_skill_rerank(_entry())
    assert HarnessContextAssembler._allow_llm_skill_rerank(
        _entry().model_copy(update={"action": "explicit_action"})
    )

    monkeypatch.setenv("AI_RUNTIME_DEEP_SKILL_LLM_RERANK", "true")
    assert HarnessContextAssembler._allow_llm_skill_rerank(_entry())

    monkeypatch.setenv("AI_RUNTIME_DEEP_SKILL_LLM_RERANK", "false")
    assert not HarnessContextAssembler._allow_llm_skill_rerank(
        _entry().model_copy(update={"action": "explicit_action"})
    )
