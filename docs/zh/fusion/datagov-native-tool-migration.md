# 数据治理旧 Python Harness → OntoPlato 原生 Agent 迁移清单

日期：2026-12-23。范围：`services/data-gov-api/backend` 旧 Python Harness 的 Skill 与 Tool Registry，对照当前 OntoPlato 原生 GeWu 的 `skills/zh`、preset、Workbench `gewu` 操作和 DataGov REST API。

## 盘点口径

- 旧 Skill：`services/data-gov-api/backend/skills/` 共 **29** 个。
- 旧 Tool：`services/tools/registry.py` 合并 `tools/_meta/tool_registry.json` 与逐工具资产元数据后共 **142** 个，其中 `enabled_for_harness=true` 的 **132** 个。
- 原生入口：`applications/data-governance/component-package/modeling`、`packages/workbench-server/src/services/gewu`、`packages/builtin-panels/governance/datagov-workbench/projections.json`、`skills/zh/ontoplato-gewu-*` 及平台通用 Skill。
- 结论只针对“是否需要成为原生 Agent 可调用能力”。**原生 Agent Runtime 是唯一执行运行时**，不恢复旧 Python Harness 的 Agent/LLM/调度链；旧 Python 中仍被 React 或其他服务使用的确定性业务逻辑继续作为 DataGov API 后端存在。

## 判定规则

1. **必须迁移**：业务闭环需要、且原生 Agent 目前没有受控读/写入口的 DataGov 专用能力。迁移时必须经 Workbench 服务端解析项目、权限、凭据和确认，不能把旧工具的环境变量、任意 URL、任意 SQL 或旧会话 ID 暴露给模型。
2. **原生已有，不重复迁移**：已有原生 Skill、CLI、Workbench 操作或页面服务的，只补缺口，不复制旧 Python 实现和旧 Prompt。
3. **不迁移**：平台运行时已经原生提供的通用工具（提问、任务、记忆、附件、MCP、Artifact）、以及已经被平台 Skill/页面/服务取代的旧通用工具。
4. **低优先级**：只服务旧页面或旧模板、当前原生 GeWu 主流程不依赖的批量生成/样例数据/行业素材工具，登记但不进入本轮。

## 本批已迁移

| 旧能力 | 原生落点 | 结论 |
| --- | --- | --- |
| `ontology-modeling`、`ontology-direct-mapping`、`ontology-incremental-modeling`、`ontology-modeling-report`、`mapping-rule-design` | `gewu-ontology-modeling`、`gewu-ontology-direct-mapping`、`gewu-ontology-incremental-modeling`、`gewu-ontology-modeling-report`、`gewu-mapping-rule-design` 及 `ontoplato-gewu-modeling` 命令（原生 `write`/来源读取/映射试跑/发布检查） | 在更早的原生融合中已迁移，继续以原生 Skill 为准；本轮没有回退或删除旧实现 |
| 旧 `business-requirements-interview` 的核心闭环 | 原生 preset `gewu-knowledge`、Skill `ontoplato-gewu-knowledge`；`ontoplato-gewu-modeling` CLI 的 `knowledge`、`knowledge-save` 与 `fieldProfile` 对应的 `profile` 命令；DataGov `/v1/knowledge/interview-notes` | 已迁移第一版：8 阶段访谈、对象/关系/术语/规则/流程/访谈纪要保存与回读、字段受控画像；旧 Python 技能只作为文案/方法参考 |
| 旧 `business-question-generation` | 原生 Skill `ontoplato-gewu-questions` 的 `questions`、`question-save`；`gewu-modeling` 预置也挂载该 Skill | 本轮迁移：由原生 Agent 基于业务目标/知识资产生成并保存业务问题，不再复制旧 LLM 生成工具 |
| 旧 `ontology-question-validation` | 原生 Skill `ontoplato-gewu-questions` 的 `question-paths`、`question-validate`；新增只读 DataGov REST `/v1/ontology/questions/support-paths`，复用既有 `/v1/ontology/questions/validate` | 本轮迁移：确定性有向路径查询 + 逐题可回答性验证落库；两者都经 `gewu` 操作和平台确认 |
| 旧 `analytics-semantic-extraction` | 原生 Skill `ontoplato-gewu-semantics`、`semantics`/`semantic-context`/`semantic-validate`/`semantic-save`/`semantic-delete`/`semantic-publish`；复用确定性适配器新增 `/v1/analytics-semantics/context`、`/validate`、`/apply` | 已迁移：术语/规则维护、问题覆盖校验、引用/重复报告、发布到 OntoPlato 问数知识索引；不迁旧 LLM 生成工具 |
| 旧 `data-quality-assessment` | 原生 Skill `ontoplato-gewu-quality`、`quality-report`/`quality-findings`/`quality-investigate`/`quality-start`/`quality-identity`/`quality-finding`；新增 `/v1/quality/investigate` 复用确定性调查适配器，其余复用 quality REST | 已迁移：报告解释、有界定向调查、独立质量运行、业务键与发现处置；源数据编辑/建模范围修改等未暴露动作仍按原平台入口交接 |
| 旧 `knowledge-extraction` | 原生 Skill `ontoplato-gewu-extraction`、`documents`/`document-chunks`/`extraction-input`/`document-structure`/`document-candidates`/`structured-facts`/`mining-ledger`/`mining-ledger-update`/`knowledge-save-candidates`/`knowledge-finalize`；新增 `/v1/knowledge/extraction/read\|write/{kind}` 复用确定性抽取适配器 | 已迁移：文档/分片/结构/候选/结构化事实、深挖账本、带原文 `evidence_refs` 的候选保存与完成校验；`inspect_uploaded_file` 与复杂流程画布编辑仍为 P2 |

本批新增的原生操作：`readBusinessQuestions`、`saveBusinessQuestion`、`searchQuestionSupportPaths`、`saveQuestionValidation`、`readAnalyticsSemantics`、`loadAnalyticsSemanticContext`、`validateQuestionSemantics`、`applyAnalyticsSemantics`、`publishAnalyticsSemantics`、`readQualityReport`、`readQualityFindings`、`investigateDataQuality`、`startQualityRun`、`configureQualityIdentity`、`updateQualityFindingStatus`、`readKnowledgeDocuments`、`readKnowledgeDocumentChunks`、`readKnowledgeExtraction`、`applyKnowledgeExtraction`。均为项目作用域，写操作在 agentRun 下仍需平台原生确认，完成后回读。

## 快速导入专项（第一版，仍进行中）

- 已补原生 Skill `ontoplato-gewu-import` 与命令 `import-layout`（Excel 表头建议）、`import-file`（从本轮可读工作区路径读取，当前支持 `.xlsx/.xls/.csv/.tsv/.sql`，上限 20MB；平台原生确认后上传、创建 file source、跑原生文件接入流水线并回读来源）。
- 通用策略（再按用户纠偏，以旧 prepared-table 模式为准）：格式不可预期时不逐个格式写平台解析器，也**不强行转 Excel/CSV**。Agent 写代码解析原件为标准表格文件，优先 **Parquet**（类型稳定、列式快），CSV/TSV 兜底；用 JSON manifest（`tables` / `manifest_path`）描述表名、来源、字段说明等，再走旧 `import_prepared_tables`/`prepared_table_import` 的流式分批入库。原生已通过 `import-tables` prepared-table 桥接（`/v1/data-access/prepared-tables/import`）接入：Agent 传 JSON manifest（`manifest_path` 或内联 `tables`），平台读本地 Parquet/CSV/TSV/XLSX 并复用 `import_prepared_table` 流式分批入库、核对行数、回读数据来源。不是新的格式解析器。旧 `manage_source_data.import_rows` 内联 JSON 行已于 2026-10-15 退役，仅剩 ≤500 行的手工修正。
- 仍未迁：旧版模板导入弹框的完整表头角色 UI、SQL dump 专用 `inspect_sql_dump/import_sql_dump` 的 unsupported_constructs/缺主键预检、`import_prepared_tables` / `import_normalized_workbook` 的旧 Harness 工作区入口（原生已用 Agent 自写代码 + 标准 XLSX 统一入口替代，不再需要逐个格式桥接）。**这些属于快速导入 P0，尚未完成，不能把当前第一版宣称成全部旧能力已迁。**

- API 来源草稿读取/创建/更新/探测/提交已通过原生 `api-drafts`、`api-draft`、`api-source-apply` 接入（复用现有 draft/probe/commit REST）；凭据卡仍走平台现有入口，未在 CLI 中暴露密钥。
- 原生现有手动入口仍可用；导入技能明确拒绝 JSON/Parquet，不会假装支持。

## 逐 Skill 结论

| 旧 Skill | 判定 | 原生落点 / 说明 |
| --- | --- | --- |
| `business-requirements-interview` | **已迁移** | `gewu-knowledge` + `ontoplato-gewu-knowledge`；行业素材包浏览暂时未迁，归 P2 |
| `business-question-generation` | **本批已迁移** | `ontoplato-gewu-questions` + `questions`/`question-save` |
| `ontology-question-validation` | **本批已迁移** | `ontoplato-gewu-questions` + `question-paths`/`question-validate` |
| `ontology-modeling` | **原生已有** | `gewu-ontology-modeling` + `ontoplato-gewu-modeling` CLI（`write`、`model`、`mappings` 等） |
| `ontology-direct-mapping` | **原生已有** | `gewu-ontology-direct-mapping` + `direct_mapping` 相关原生操作 |
| `ontology-incremental-modeling` | **原生已有** | `gewu-ontology-incremental-modeling` + 逐批确认建模工作台 |
| `mapping-rule-design` | **原生已有** | `gewu-mapping-rule-design` + 映射画布/试跑/编译操作 |
| `ontology-modeling-report` | **原生已有** | `gewu-ontology-modeling-report` + 报告原生投影 |
| `knowledge-extraction` | **已迁移** | `ontoplato-gewu-extraction` + 原生 `documents`/`document-chunks`/`extraction-*`/`mining-ledger*`/`knowledge-save-candidates`/`knowledge-finalize`；复用旧确定性适配器保留证据拒绝与账本校验 |
| `analytics-semantic-extraction` | **已迁移** | `ontoplato-gewu-semantics` + 原生 `semantic-*` 命令；通过 `/v1/analytics-semantics/context\|validate\|apply` 复用旧确定性适配器，`publish-native` 发布确认后的术语/规则 |
| `data-quality-assessment` | **已迁移** | `ontoplato-gewu-quality` + 原生 `quality-*` 命令；报告/发现读取、定向调查、独立运行、业务键和发现处置；源数据编辑/建模范围修改不伪造，走现有原生入口 |
| `api-source-onboarding` | **部分替代，P2** | 原生已有 `saveDatasource`、`testApiSource`、`discoverApiSourceResources`、`fetchApiSourceSchema`、`previewApiSource`；旧“API 接入草稿/凭据申请/契约材料”未迁，按 API 来源真实需求再补 |
| `ai-schema-recognition` | **部分替代，不整包迁移** | 原生已有来源读取、结构识别、prescan、table/profile、来源监控；旧上传文件/SQL dump/批量导入的专用 Python 适配器不复制，缺口按具体入口补原生命令 |
| `structure-normalization` | **P2** | 原生来源接入/文件上传已有部分能力；旧“逐表导入 prepared tables”专用工具暂不迁，避免再造第二套导入链 |
| `data-sync-flow-orchestration` | **不迁移（被替代）** | 平台已有原生 data sync 面板/服务与同步运行/调度 API；旧 Python `run_sync_flow` 等 Agent 脚本链不恢复 |
| `data-sync-script-development` | **不迁移（被替代）** | 同上；保留平台同步服务，不迁旧 Harness 同步脚本工具 |
| `industry-knowledge-generation` | **P2** | 行业素材包生成/应用目前不是原生 GeWu 建模主闭环必需；保留后续原生知识库方案，不迁旧生成器 |
| `model-library-generation` | **P2** | 旧行业模板生成器，非当前主闭环必需 |
| `ontology-capability-design` | **P2** | 旧 DataGov 本体能力草稿工具未迁；平台级能力由 `ontoplato-capability-builder` 处理，但两者并非同一套本体草稿语义 |
| `ontology-knowledge-qa` | **待产品确认 / P2** | 原生 `ontoplato-query`/`ontoplato-data-retrieval` 面向平台正式本体；旧 DataGov 知识问答不直接等价，不能伪装成已迁移 |
| `ontology-synthetic-data-generation` | **P2** | 样例数据生成/属性契约校验，非当前主闭环必需 |
| `platform-ontology-sync` | **P2** | 旧拉取/对齐平台本体工具未迁；若需要由平台本体 API 做原生桥接，不复制旧 Python 内部调用 |
| `project-fact-query` | **P2** | 旧 DataGov 项目事实查询；原生平台查询 Skill 目前不等于该域接口，需按真实问数场景设计桥接 |
| `harness-runtime-utilities` | **不迁移** | 原生 Agent Runtime 已提供附件/交付物/运行能力，不加载旧 Harness 工具层 |
| `mcp-connector-offline` | **不迁移** | 原生平台已有 MCP 连接器与工具发现/调用能力 |
| `platform-handbook` | **不迁移（被替代）** | 原生 `ontoplato-product-guide`、`ontoplato-page-operator` 取代旧 UI 导航手册 |
| `skill-creator` | **不迁移（被替代）** | 原生 `ontoplato-agent-builder` / `ontoplato-capability-builder` / Skill 作者链取代旧 `create_skill`、`import_skill` |
| `tool-creator` | **不迁移（被替代）** | 原生 `ontoplato-capability-builder`/适配器开发 Skill 取代旧工具创建 |
| `system-log-triage` | **不迁移（被替代）** | 原生 `ontoplato-ops-diagnosis` 读取平台日志和运行证据，不恢复旧 `inspect_runtime_logs` |

## P2 与不迁移边界

### P2：登记但不阻塞当前对话体验

> 知识提取核心已迁移；以下为剩余长尾。

- 行业素材/模板：`list_industry_knowledge_packs`、`read_industry_knowledge_context`、`apply_industry_knowledge_operations`、`generate_industry_knowledge_pack`、`model-library-generation`；
- 样例数据/能力设计：`generate_sample_data`、`validate_synthetic_data`、`validate_ontology_generation_contract`、`draft_ontology_capability`、`read_ontology_capability_draft`、`save_ontology_capability_draft`、`validate_ontology_capability`；
- 平台同步/项目事实问答：`pull_platform_ontology`、`project-fact-query` 相关；
- API 来源草稿：`create_api_source_draft`、`update_api_source_draft`、`validate_api_source_draft`、`commit_api_source_draft`、`read_api_source_draft`、`probe_api_source`、`read_api_contract_material`、`request_api_credentials`（原生先保留现有 `saveDatasource`/`sourceAction` 路径，按 API 来源需求再补）。

### 不迁移：平台运行时/原生服务已有替代

旧通用运行时工具不列为迁移项：`ask`、`job`、`job_kill`、`job_list`、`job_output`、`skill`、`list_available_tools`、`invoke_tool`、`conversation_goal`、`manage_memory`、`recall`、`search_memory`、`retain`、`search_conversations`、`reflect`、`render_mermaid`、`resolve`、`refresh_workbench_view`、`read_execution_context`、`read_artifact`、`write_artifact`、`publish_workspace_artifact`、`resolve_ui_navigation`、`inspect_runtime_logs`、`create_skill`、`import_skill`、`call_mcp_tool`、`discover_mcp_server`。对应原生能力是平台运行时、Artifact/文件、MCP、产品手册/页面操作、Agent/Skill 构建和运维诊断。

旧同步编排工具 `run_sync_flow`、`dry_run_sync_flow`、`publish_sync_flow`、`publish_sync_script`、`schedule_sync_flow`、`set_sync_schedule_enabled`、`list_sync_schedules`、`read_sync_*`、`cancel_sync_run`、`retry_sync_run`、`run_sync_schedule_now` 由平台原生同步服务/面板承担，不再作为 Python Harness Agent 工具复刻。

## 执行顺序

1. 已完成：核心建模/映射原生化、业务访谈与知识提取（文档/分片/证据/候选/账本）、字段画像、业务问题保存/验证、问数语义维护/发布、数据质量结果解读与定向调查。
2. P2 按用户真实入口逐个补；平台原生运行时已替代的旧工具不迁移。

这份清单以当前原生 GeWu 的数据治理主闭环为准，不把旧 142 个工具按数量倒进 Agent 工具池。
