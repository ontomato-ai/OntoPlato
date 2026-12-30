from pathlib import Path


REPO = Path(__file__).resolve().parents[4]


def _body(path: Path) -> str:
    return path.read_text(encoding="utf-8").split("---", 2)[2].strip()


def test_ontology_modeling_main_card_carries_v2_governance_rules_in_runtime_excerpt():
    path = REPO / "services/data-gov-api/backend/skills/ontology-modeling/SKILL.md"
    body = _body(path)
    assert len(body) <= 30000  # SkillPackageResolver.SKILL_BODY_EXCERPT_CHARS
    for term in (
        "生命周期三问", "状态变更记录", "不算冗余路径", "流程定义", "动作是触发状态转换的业务操作",
        "核心/扩展", "能力标签", "同义词", "负责人", "留出问题", "变更分级",
    ):
        assert term in body, f"main modeling Skill is missing runtime-visible rule: {term}"


def test_both_platform_modeling_skill_copies_carry_the_same_v2_governance_rules():
    for locale in ("zh", "en"):
        skills = REPO / f"skills/{locale}/gewu-ontology-modeling"
        body = _body(skills / "SKILL.md")
        assert len(body) <= 30000
        for term in ("生命周期三问", "状态变更记录", "流程定义", "能力标签", "同义词", "留出问题"):
            assert term in body
        for reference in ("lifecycle-and-process.md", "governance-and-evolution.md"):
            assert (skills / "references" / reference).is_file()


def test_ontology_modeling_skills_keep_references_on_demand_not_preloaded():
    # The page-control skill is small; detailed rules are in the separate modeling skill and references.
    for locale in ("zh", "en"):
        entry = REPO / f"skills/{locale}/ontoplato-gewu-modeling/SKILL.md"
        modeling = REPO / f"skills/{locale}/gewu-ontology-modeling/SKILL.md"
        # Keep the page-control entry noticeably lighter than the on-demand method skill.
        assert len(_body(entry)) < len(_body(modeling))
        assert "按需" in _body(entry) or "as needed" in _body(entry) or "按需使用" in _body(entry)


def test_platform_governance_field_names_are_visible_in_the_method_skill():
    names = (
        "owner", "synonyms", "modelTier", "coreLocked", "capabilityTags", "lifecycleNotes",
        "businessValue", "exposureRule", "retirementCondition", "designDecisions",
    )
    for locale in ("zh", "en"):
        body = _body(REPO / f"skills/{locale}/gewu-ontology-modeling/SKILL.md")
        for name in names:
            assert f"`{name}`" in body, f"platform governance field {name} is not discoverable by the AI"
