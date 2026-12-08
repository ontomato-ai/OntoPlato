"""Governed descriptors for supported scheduled task entry templates."""

from __future__ import annotations

from dataclasses import asdict, dataclass


HIGH_RISK_CAPABILITIES = frozenset(
    {
        "delete_project_resources",
        "modify_existing_structure",
        "confirm_ontology_version",
        "review_ontology_version",
        "publish_ontology",
        "run_external_sync",
    }
)


@dataclass(frozen=True)
class TemplateDescriptor:
    key: str
    label: str
    description: str
    task_kind: str
    revision: str = "builtin-v1"
    required_permissions: tuple[str, ...] = ()
    allowed_resource_types: tuple[str, ...] = ()
    risk_capabilities: tuple[str, ...] = ()
    default_instruction: str = ""

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


BUILTIN_TEMPLATES: dict[str, TemplateDescriptor] = {
    "continue_ontology_modeling": TemplateDescriptor(
        key="continue_ontology_modeling",
        label="继续本体建模",
        description="依据最新项目依据继续完善本体与字段映射。",
        task_kind="harness",
        required_permissions=("ontology.view", "ontology.model.edit", "ontology.generate"),
        allowed_resource_types=("project", "ontology", "datasource"),
        risk_capabilities=("modify_existing_structure",),
        default_instruction="请依据当前项目最新事实继续本体建模，并处理明确的结构与映射缺口。",
    ),
    "extract_knowledge": TemplateDescriptor(
        key="extract_knowledge",
        label="提取知识素材",
        description="从指定数据源或文档提取项目知识素材。",
        task_kind="harness",
        required_permissions=("datasource.manage",),
        allowed_resource_types=("datasource", "document", "knowledge_source"),
        default_instruction="请从指定资源提取可追溯的项目知识素材。",
    ),
    "assess_data_quality": TemplateDescriptor(
        key="assess_data_quality",
        label="数据质量评估",
        description="按最新采样与结构评估指定数据源。",
        task_kind="harness",
        required_permissions=("datasource.manage",),
        allowed_resource_types=("datasource",),
        default_instruction="请评估指定数据源的最新数据质量并保存可查看的结果。",
    ),
    "check_mapping_gaps": TemplateDescriptor(
        key="check_mapping_gaps",
        label="检查建模与映射缺口",
        description="检查字段覆盖、身份规则和可执行映射。",
        task_kind="harness",
        required_permissions=("ontology.view",),
        allowed_resource_types=("project", "ontology", "datasource"),
        default_instruction="请检查当前项目字段建模与映射缺口，并给出基于事实的处理结果。",
    ),
    "generate_modeling_report": TemplateDescriptor(
        key="generate_modeling_report",
        label="生成建模报告",
        description="基于当前结构化事实按需生成建模报告。",
        task_kind="harness",
        required_permissions=("ontology.view",),
        allowed_resource_types=("project", "ontology"),
        default_instruction="请基于当前结构化事实生成本体建模报告。",
    ),
    # 系统运行诊断（2026-11-25）：读的是全平台运行日志，不绑定项目资源；
    # 计划仍归属创建时所在项目，执行人必须是系统管理员，否则工具池里没有日志取证能力。
    "diagnose_runtime_logs": TemplateDescriptor(
        key="diagnose_runtime_logs",
        label="系统运行诊断",
        description="排查指定时段的前后端运行故障，输出原因、影响与处置建议（需系统管理员执行）。",
        task_kind="harness",
        allowed_resource_types=(),
        default_instruction=(
            "请排查最近 24 小时（Asia/Shanghai）的系统运行故障：有哪些报错、分别在哪个模块、"
            "属于前端还是后端、可能原因、影响了什么、怎么解决。"
            "先说明日志覆盖到什么时候、哪些来源缺失，覆盖不到的时段不要写成没有发生。"
        ),
    ),
    "custom_instruction": TemplateDescriptor(
        key="custom_instruction",
        label="自定义 AI 指令",
        description="按固定资源范围执行自定义无人值守 Harness 任务。",
        task_kind="harness",
        allowed_resource_types=(
            "project",
            "ontology",
            "datasource",
            "document",
            "knowledge_source",
            "business_question",
        ),
    ),
}


def get_template(template_key: str) -> TemplateDescriptor:
    key = str(template_key or "").strip()
    if key == "assess_data_quality":
        from services.quality_execution.run_service import (
            ensure_data_quality_assessment_enabled,
        )

        ensure_data_quality_assessment_enabled()
    try:
        return BUILTIN_TEMPLATES[key]
    except KeyError as exc:
        raise ValueError(f"unknown template_key: {key}") from exc


def list_templates() -> list[dict[str, object]]:
    from services.quality_execution.run_service import data_quality_assessment_enabled

    quality_enabled = data_quality_assessment_enabled()
    return [
        template.to_dict()
        for template in BUILTIN_TEMPLATES.values()
        if quality_enabled or template.key != "assess_data_quality"
    ]


__all__ = [
    "BUILTIN_TEMPLATES",
    "HIGH_RISK_CAPABILITIES",
    "TemplateDescriptor",
    "get_template",
    "list_templates",
]
