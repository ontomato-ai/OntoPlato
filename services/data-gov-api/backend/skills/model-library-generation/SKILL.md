---
name: model-library-generation
description: 行业模型库生成专项 Skill，用于系统设置中的行业本体模板/模型库生成，不参与项目级本体建模执行链路。
compatibility: data-gov-harness
metadata:
  data-gov/skill-key: model_library_generation
  data-gov/manifest: .data-gov/manifest.yaml
when_to_use:
- 用户或系统设置页面要求生成行业模型库、行业模板本体或模型库草稿。
not_when_to_use:
- 用户在项目内要求基于知识资产和数据源进行本体建模时，应使用 ontology_modeling 及其专项 Skill。
version: 1.0.0
status: active
---

# 行业模型库生成专项 Skill

本 Skill 只服务系统级行业模板生成。它产出的是可复用模型库草稿，不是某个项目的正式本体模型，也不能替代项目中的知识资产读取、业务问题验证、字段映射和同步准备。
