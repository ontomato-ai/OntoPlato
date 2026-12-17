---
name: harness-runtime-utilities
description: Harness 运行时辅助 Skill。仅在用户明确需要记忆治理、产物读写发布、运行状态、资源解析、人工复核或独立 Mermaid 图表时加载。
compatibility: data-gov-harness
metadata:
  data-gov/skill-key: harness_runtime_utilities
  data-gov/manifest: .data-gov/manifest.yaml
when_to_use:
- 用户明确要求检索或管理长期记忆。
- 用户明确要求读取、搜索、写入或发布治理产物。
- 用户明确要求查询运行状态、读取执行上下文、解析资源、人工复核或生成独立 Mermaid 图表。
not_when_to_use:
- 普通问候或不需要平台工具的对话。
- 已有业务 Skill 能直接完成的业务依据读取和提交。
version: 1.0.0
status: active
---

# Harness 运行时辅助

本 Skill 只承接跨业务模块的运行时辅助能力。普通问候、业务分析和业务提交不需要加载它。

- 记忆：检索、保存、修订或归档长期治理记忆。
- 产物：读取、搜索、写入或发布治理产物。最终文件先由 DeepAgents 文件工具写入 `/artifacts/deliverables/`，再发布为项目产物；只写文件不代表项目产物已登记。
- 运行辅助：读取当前执行上下文、查询运行状态、解析受治理资源、自检，以及请求人工复核。
- 图表：仅在用户明确要求独立图表且业务模块没有原生视图时生成 Mermaid 产物。

这些工具不能替代业务 Skill 和业务提交工具。涉及数据源、知识、本体、映射或质量任务时，应先加载对应业务 Skill。
