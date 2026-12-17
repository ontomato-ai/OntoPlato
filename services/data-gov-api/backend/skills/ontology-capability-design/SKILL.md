---
name: ontology-capability-design
description: 根据用户需求、业务流程、本体语义和业务依据设计 Action / Function 能力候选；只生成可审查草稿，不在本体建模完成后自动创建或发布能力。
compatibility: data-gov-harness
metadata:
  data-gov/skill-key: ontology_capability_design
  data-gov/manifest: .data-gov/manifest.yaml
when_to_use:
- 用户明确要求根据需求、流程或本体设计 Action / Function 能力。
- 用户要求生成、审查或保存本体能力候选。
not_when_to_use:
- 用户只要求对象、属性、关系、业务域或字段映射建模。
- 用户只要求生成 Function 代码或执行已发布能力。
version: 1.0.0
status: active
---

# 本体能力设计 Skill

## 定位

本 Skill 负责把“用户想做什么”转成本体上的 Action / Function 候选。它是能力设计阶段，不是对象、属性、关系和业务域建模阶段，也不是能力运行时。

`ontology-modeling` 只负责建立本体语义事实；即使本体建模完成，也不得自动触发本 Skill，更不得因为对象存在就批量创造能力。

> 何时使用 / 何时不使用见目录摘要（frontmatter when_to_use）。

## 核心原则

1. 先读取当前本体对象详情、属性/关系、业务问题、业务材料、数据源和已有能力；不能根据对象名或字段名臆造动作。
2. 先生成候选草稿，再由用户审查和保存。模型输出不能直接覆盖表单、写入正式能力或改变发布状态。
3. Action 必须说明业务意图、输入、前置条件、效果、风险、确认要求和执行锚点。没有真实业务系统时只能保存为未绑定草稿。
4. Function 必须区分纯计算、只读上下文和外部查询。外部 Function 必须有真实只读数据访问绑定；纯计算/只读上下文的代码由独立 Function CodeGen Agent 生成。
5. AI 不生成真实权限编码、数据源编号、Provider、URL、Header、凭据或代码；这些只能由用户和确定性治理服务配置。
6. 保存前必须调用确定性能力校验；校验通过不等于发布。发布仍由本体版本发布门禁处理。
7. 能力锚点至少包含需求依据、语义依据、业务依据、实现引用和验证状态。草稿可以是不完整锚点，但不可发布。

## 推荐工作方式

1. 读取对象详情和相关业务问题，确认能力作用对象和目标场景。
2. 读取接口文档、SOP、字段样本或现有数据源能力，确认执行依据。
3. 生成一个 Action 或 Function 候选。
4. 读取生成任务的结果；将候选展示给用户审查。
5. 用户确认后校验能力候选，修正确定性问题。
6. 用户明确保存时保存能力草稿；只保存草稿，不自动激活或发布。
7. 需要代码时进入 Function 版本页面，调用现有 Function CodeGen Agent；需要运行时调用时转入已发布能力执行 Skill。

## 结果边界

本 Skill 的完成结果是“候选能力已生成并经过校验”或“用户确认后保存为草稿”。以下事项不属于本 Skill 的自动完成范围：

- 自动猜测并连接业务系统。
- 自动创建权限策略或凭据。
- 自动生成并发布 Function 代码。
- 自动发布本体版本。
- 自动执行 Action 或外部 API。

