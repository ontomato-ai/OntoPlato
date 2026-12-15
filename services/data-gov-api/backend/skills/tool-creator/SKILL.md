---
name: tool-creator
description: 创建和治理 Harness Tool 的系统级指南，帮助把外部 API、CLI、确定性函数或平台业务动作封装为可被 DeepAgents
  调用的标准工具资产。
compatibility: data-gov-harness
metadata:
  data-gov/skill-key: tool_creator
  data-gov/manifest: .data-gov/manifest.yaml
when_to_use:
- 用户要求创建新工具、连接外部 API、登记 CLI 能力、封装业务提交动作或治理 Tool 文档。
- 用户要求解释 TOOL.md、metadata.json、schema.json、权限和安全等级。
- Agent 需要判断某个能力应该做成 Tool、Skill、Prompt 还是业务服务。
not_when_to_use:
- 用户只是要求编写 Skill 说明书时，应使用 skill_creator。
- 用户要求直接执行知识提取、本体建模、数据质量评估等业务任务时，应选择业务 Skill。
version: 1.0.0
status: active
---

# Tool Creator

本 Skill 指导 Agent 把确定性能力设计成 Harness Tool。Tool 面向模型提供“何时用、输入怎么填、输出代表什么、失败后怎么办”；实现细节、缓存、重试、内部函数名不写进模型说明。

## Tool 资产形态

推荐结构：

```text
backend/tools/<tool_key>/
  TOOL.md
  metadata.json
  schema.json
  output_schema.json       # 可选，输出契约（治理/追踪用）
  tests/
```

## 划分原则

- 需要执行确定性动作、读取依据或提交业务状态 → Tool。
- 需要告诉 Agent 怎么思考、怎么规划、怎么判断边界 → Skill。
- 只属于某个业务服务内部实现 → 后端 Service，不暴露给模型。
- 包含密钥、授权、外部账号 → 通过连接中心治理，不写入 Tool 文档。

## 当前平台支持

平台已支持 ToolRegistry、TOOL.md 模型说明、schema 校验、display 协议、工具卡片渲染和 Harness 调用。连接凭据 UI 仍需继续完善，因此涉及外部服务授权时应标明需要连接中心支持。
