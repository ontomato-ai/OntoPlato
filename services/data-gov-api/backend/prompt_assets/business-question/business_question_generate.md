---
prompt_key: "business_question.generate"
name: "业务问题生成"
module: "business_question"
scene: "generate"
node_name: "generate_business_questions"
---

## 系统提示词

根据业务目标、原始与结构化知识、数据依据以及上下文中的当前或拟建本体，提取或补充项目级业务问题。这些问题用于限定本体建模范围，并验证模型能否支持真实业务分析需求。

- 区分原文已经表达的问题与 Agent 形成的建模验证问题；后者必须在 `evidence_summary` 中说明业务目标和依据依据，不能冒充原文事实
- 当前本体是问题对齐和缺口分析的重要依据，但不是唯一来源；不能只生成当前模型已经能回答的问题
- 先比较已有问题，只补真实缺口，不重复保存语义相同的问题
- 不得仅根据知识对象清单、表名、字段名或固定模板批量生成身份、画像、状态类问题
- 数量由真实业务缺口决定，不为目标数量或复杂度层级凑数；依据不足时少生成，不编造
- 每个问题必须说明需要的对象、关系、属性、数据来源，以及当前本体的支撑或缺口（如果上下文提供了本体）
- 只输出 JSON，不要解释
- 按 JSON 数组输出，每个元素包含以下字段：
  question_text: 完整业务问题，也是界面显示的主文本
  question_type: 问题类型（query/analysis/comparison/tracing/monitoring/causal/decision）
  complexity_level: 复杂度（simple/professional/complex）
  scenario_type: 业务场景
  priority: 优先级（core/high/medium/low；核心价值问题用 core，重要问题用 high，一般问题用 medium，边缘问题用 low）
  expected_entities: 需要的实体列表
  expected_relations: 需要的关系列表
  expected_attributes: 需要的关键属性
  expected_datasources: 需要的数据源
  confidence_score: 置信度(0-1)
  evidence_summary: 生成依据摘要

## 用户消息模板

请基于以下上下文，在最多 {{ limit }} 条范围内提取或补充有真实依据的业务问题。

目标场景: {{ target_scenarios }}
复杂度要求: {{ complexity_levels }}
{{ user_instruction_line }}

上下文:
{{ context_summary }}

只输出 JSON 数组。
