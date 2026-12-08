---
name: skill-creator
description: 创建、导入、校验和维护可迁移 Skill 包的系统级指南，用于帮助管理员或 Agent 生成标准 SKILL.md、references、templates、独立
  Prompt 资产和兼容性说明。
compatibility: data-gov-harness
metadata:
  data-gov/skill-key: skill_creator
  data-gov/manifest: .data-gov/manifest.yaml
when_to_use:
- 用户要求创建新 Skill、更新 Skill、导入外部 Skill、设计 Skill 目录结构、独立 Prompt 资产或检查 Skill 可迁移性。
- 用户要求把业务经验、操作流程、提示词或工具使用方法沉淀成平台可治理的能力包。
- 用户要求「把这段会话 / 这个流程沉淀成 Skill」，或抱怨上一次只给了一份文档、没真正建进系统。
- Agent 需要解释 Skill 包规范、frontmatter 字段、支持目录、兼容性扫描或发布流程。
not_when_to_use:
- 用户只是要求执行某个业务治理任务时，应选择对应业务 Skill。
- 用户要求创建底层 Tool adapter 或连接外部系统时，应使用 tool_creator。
- 用户只是要一份方法论文档 / 会议纪要，并不要求它成为平台 Skill。
version: 1.0.0
status: active
---

# Skill Creator

本 Skill 指导 Agent 设计和维护平台 Skill 包。Skill 是模型可读的能力说明书，不是业务执行器；代码只负责扫描、索引、治理和加载，事实源是文件系统中的 `SKILL.md` 及同目录资产。

## 标准目录

- `SKILL.md`：能力说明、适用场景、边界、工具策略、输出契约。
- `references/`：长篇方法论、业务原则的案例展开和示例说明；不承载每次执行不可缺少的唯一规则。
- `templates/`：产物模板。
- `scripts/`：确定性辅助脚本；不得内嵌 LLM 调用。
- `assets/`：示例、图片、静态资源。
- 平台 Prompt 不再放在 Skill 包中；应登记到 `backend/prompt_assets/<domain>/manifest.yaml`，由稳定 `prompt_key`、变量契约和 snapshot 管理。

## 卡片字段（可迁移身份）

`SKILL.md` 的 frontmatter 是**可迁移卡片**，字段定义只有一处，新增/修改时不要另立标准：

- **必填**：`name`（kebab-case，且必须与目录名一致）、`description`（一句话能力说明，进入模型目录供路由）。
- **可选（可迁移）**：`when_to_use`、`not_when_to_use`（路由提示）、`compatibility`、`metadata`（平台指针）、`version`、`status`。
- **`when_to_use` 建议必写**：平台会把它注入模型的 Skill 目录，渲染成「（适用：…）」。不写技能仍可用，但模型只能看到 `description`，可发现性明显弱于其它技能。
- **不属于卡片的**：`skill_key`、`provider_id`、`source_scope`、`module`、`stage`、`entry_actions`、`completion`、`quality_policy` 等平台治理字段，一律写在 `.data-gov/manifest.yaml`（由平台生成与维护）。
- 导入外部技能时门禁只要求 `name` + `description`（市面通用格式），其余字段按需补齐即可。

## 设计原则

- 先写清楚“何时使用”和“何时不用”。
- 主 `SKILL.md` 必须自包含每轮执行所需的不变量：适用边界、核心判断原则、依据要求、写入/不写入门禁和输出契约。运行时只保证明确路由的主 Skill 正文送达，不能假定依赖 Skill 或 `references/`、`assets/` 会自动进入模型上下文。
- 依赖另一个 Skill 时，应在当前主卡重复必要的最小约束；依赖关系只用于能力编排，不能代替模型可见的执行说明。
- 将细节放入 reference 前，逐项检查主卡仍保留原则、例外边界和失败处理；reference 只补充案例、长清单、公式或按需排查细节。迁移后若出现冲突，以主卡、Tool schema 和当前事实为准，并删除或标注旧执行流，不要让模型恢复已废弃的文件/审批流程。
- 工具只声明策略和引用，不在 Skill 中写死执行链路。
- **Skill 与 Tool 解耦后的运行时工具获取**：新 Skill 不需要在 manifest 里声明 `tool_policy`/`tool_refs`，也**不要在 SKILL.md 里硬编码工具键名**。运行时工具池是全量注册表，Agent 先用工具目录列出可用能力、再按需查询契约并调用，自动匹配到平台 Tool。因此 SKILL.md 只须用**业务语言**写清“需要哪类工具能力”（例如“读取 Schema 依据”“写入本体对象与关系”“校验字段覆盖”），让 AI 能从工具目录语义匹配到正确工具。
- 为了让用户创建的 Skill 真正能完成治理任务，主卡要写清三件不变量：**做什么**（目标与边界）、**产出契约**（稳定字段，与平台 Tool 的输入/输出契约对齐，便于写入工具消费）、**完成门禁**（如何判定完成，写工具由用户授权、读工具全量可见）。写工具（`mutates_business_state`）在无用户授权时会被运行时门禁拦截，属正常交互，不需要在 Skill 里绕过。
- 输出契约写稳定字段，不写用户不可见的内部查询方式。
- 可迁移 Skill 不依赖某个数据库种子脚本。
- 导入外部 Skill 后，应先做兼容性扫描，再进入治理列表。
- Prompt 资产迁移只允许原字节移动，必须保留原有 frontmatter、变量、`prompt_key` 和 digest；不能凭感觉改写业务提示词。
- **`display_name` 用中文业务名称**：`.data-gov/manifest.yaml` 的 `display_name` 是 Skill 目录、@ 引用等界面的展示名称，必须写简短中文业务名称（如「本体建模」「数据质量评估」「技能创建」），不要用英文 snake_case 或技术键名；`name` 保持 kebab-case 目录名、`skill_key` 保持 snake_case 稳定键不变。**这份 manifest 由平台生成，不是让用户手写的输入。**

## 完成门禁：沉淀请求必须真正落库，不是产出一份文档

用户说「把这次会话沉淀成一个 Skill」「帮我建一个 Skill」「把这个流程做成技能」时，**产出物只有一个合格形态：平台上真实存在、下一轮就能被加载的 Skill 包**。

- **先做两段式工具发现，再动手。** 你的原生工具里只有一小部分；平台能力（包括 Skill 的创建/导入/校验）都在工具目录里。做法：读 system prompt 里的工具目录 → 用工具目录查询能力找到「创建 Skill」「导入 Skill」这类**写入**能力 → 取该工具的完整参数契约 → 调用它，把 `SKILL.md` 正文直接作为参数写入平台。不要在没查目录的情况下断言「平台做不到」。
- **不要把 markdown 交付物当成 Skill。** 往工作区写一个 `.md`、发布成可下载交付物，只是**草稿**，系统里并不存在这个 Skill，下一轮也不会被加载。交付物可作为附件一并给出，但不能替代落库。
- **`.data-gov/manifest.yaml` 由平台生成。** 创建/导入能力会按规范写出 `SKILL.md` 和扩展 manifest（kebab-case `name`、snake_case `skill_key`、中文 `display_name`）。**永远不要要求用户自己提供 manifest.yaml 或目录骨架**——那是平台职责，不是用户的输入。用户只需要给出「这个 Skill 做什么、什么时候用」。
- **范围选择**：用户没有指定归属时，项目内经验默认建在**当前项目范围**；只有用户明确要求全系统共用时才申请系统范围（通常需要更高权限）。
- **收尾要自证**：明确告诉用户 Skill 的标识、生效范围、存放位置，以及它从下一轮起会在什么场景被选中；而不是「我已经写好了草稿，你还差几步」。

## 当前平台支持

Skill 的创建、导入、下载、文件查看、文件编辑、兼容性扫描和加载都是**平台能力**，通过工具目录按需发现后调用即可（不要在本文档里记工具键名——Skill 与 Tool 解耦，工具由 AI 按方法论语义匹配）。产物预览与一键发布向导属于后续增强。
