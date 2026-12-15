---
name: ai_workbench_runtime
description: AI 工作台运行时通用提示词资产包，承载执行边界、附件上下文、工具叙事和收尾表达等跨业务 Skill 的平台级 Harness 对话能力。
version: 1.0.0
status: active
module: ai_workbench_runtime
stage: runtime
author: AI System
strategy: governed_prompt_assets
prompt_refs:
  - prompts/system.md
  - prompts/system_parts/core.md
  - prompts/system_parts/file_workspace.md
  - prompts/system_parts/skill_protocol.md
  - prompts/system_parts/memory.md
  - prompts/system_parts/artifact_policy.md
  - prompts/system_parts/communication.md
  - prompts/runtime_profile_constraints.md
  - prompts/context_envelope.md
  - prompts/skill_reranker.md
  - prompts/attachment_document_parse_summary.md
  - prompts/runtime_tool_narrative.md
  - prompts/runtime_final_summary.md
  - prompts/runtime_ontology_open_harness.md
---

# AI 工作台运行时 Skill

本 Skill 只承载 AI 工作台跨模块运行时提示词资产，不表达具体业务流程，也不作为业务意图路由。业务能力仍由数据接入、知识提取、本体建模、数据映射等 Skill 负责。

运行时代码只应选择并注入变量，不应内嵌 prompt 正文或兜底模板。
