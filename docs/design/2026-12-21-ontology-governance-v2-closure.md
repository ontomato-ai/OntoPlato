# 本体治理手册 V2.0 × 建模 Skill 补齐记录

2026-12-21。对照《本体数据治理手册 V2.0》《本体建模技能缺口分析报告》和当前代码后的落地记录。目标是让规则**在 AI 实际建模时可见、可填、可保存、可核验**，而不是只增加说明文档。

## 1. 可见性：保持 agent + skill 的渐进披露

- 没有为 `gewu-modeling` 增加额外的 `ontoplato-*` 预加载 Skill，也没有用硬代码强制读取 reference。
- `ontoplato-gewu-modeling` 仍是轻量的活动页面操作入口；只在任务涉及语义、生命周期、动作/流程、核心扩展、继承和治理时，用自然语言提示可按需使用已挂载的 `gewu-ontology-modeling`。
- `gewu-ontology-modeling` 是由上游合入、在 `gewu-modeling` preset 的 `builtInSkills` 中**可选可见（未设 preload）**的建模方法 Skill。
- V2.0 中真正影响建模判断的规则写入 `ontology-modeling/SKILL.md` 与 `gewu-ontology-modeling/SKILL.md` 主卡；详细例子和字段表放在 `references/`，按需读取。
- data-gov 运行时主卡正文上限为 30,000 字符；更新后仍低于上限（`body_complete=true`）。

主卡新增规则：生命周期三问、状态属性三约束、状态变更记录、快照 + 轨迹、变更流三列与四类来源策略、状态词汇表、流程元数据状态机、动作清单与动作/管道分工、核心/扩展、分类浅继承 ≤2 层、能力标签 + 标准属性组、指标对象化三层、证据/事实分层、派生属性登记、同义词/负责人/设计决策、留出问题/未参与建模者试用、变更分级、去重、权限边界与废弃迁移。

新增按需 references：

- `services/data-gov-api/backend/skills/ontology-modeling/references/lifecycle-and-process.md`
- `services/data-gov-api/backend/skills/ontology-modeling/references/governance-and-evolution.md`
- 已同步到 zh/en `skills/*/gewu-ontology-modeling/references/`

## 2. 平台承载（data-gov）：`governance_spec`

`ontology_entities`、`ontology_attributes`、`ontology_relationships` 增加可选 JSON 列 `governance_spec`（迁移 `20261221_ontology_governance_spec`，`down_revision=20261205_relation_review`）。

约定键（对象类 / 关系也可只使用相关子集）：

- `owner`：负责人
- `synonyms`：同义词数组；输入时也接受中英文逗号/分号/换行分隔的字符串
- `design_decisions`：设计决策记录
- `model_tier`：`core` / `extended`（仅对象类）
- `core_locked`：核心结构锁定标记（仅对象类，布尔）
- `capability_tags`：能力标签数组
- `lifecycle`：生命周期/状态线/历史来源/流程定义等结构化扩展
- `exposure_rule` / `retirement_condition`：暴露规则与清退条件

Input schema 已做类型校验和归一化；未知扩展键保留，旧调用方无需提交该字段。模型列允许 NULL，旧数据读取为 `{}`。

CRUD/仓储层的 create、update、full/compact read 均透传该字段。Alembic 迁移已加入版本图，但本轮没有在真实数据库上执行升级；上线前需在有备份的本地/测试库验证。

## 3. 平台承载（data-engine 原生表单）

新版 GeWu 工作台走 Java `platform:ObjectType.save` / `Attribute.save` / `Relationship.save`。对应表单、当前值回显、save schema、Controller 请求/转发、`OntologyModelPanelOperations` 的 `select`/`edited` 与 `OntologyModel*View` 均已加入可选治理字段：

- ObjectType：`owner`、`synonyms`、`modelTier`、`coreLocked`、`capabilityTags`、`lifecycleNotes`、`designDecisions`
- Attribute：`owner`、`synonyms`、`businessValue`、`exposureRule`、`retirementCondition`、`designDecisions`
- Relationship：`owner`、`synonyms`、`designDecisions`

兼容性：DTO/View 旧构造器保留；旧格式 API 更新未带治理字段时保留已保存值；内联可视化编辑不新增这些字段，避免改变既有紧凑表单。字段标签目前按 zh/en 直接生成，尚未进入所有语言资源包。

相关提交：`fd2c66f62`、`16d02498b`、`fc3e4fdb1`。

## 4. 建议性治理审查

`services/data-gov-api/backend/services/ontology_governance_v2.py` 提供纯函数 `review_ontology_governance(ontology)`，并在 `ontology_checker.get_validation_report()` 返回顶层 `governance_v2`（`advisory_only=True`）。它**不改变**既有 `is_valid` 与评分，不会把建议变硬门禁。

检查：描述/负责人/同义词/设计决策缺失、核心类未锁定、属性数 >20/>35 观察阈值、继承深度 >2、布尔疑问式命名、派生属性缺暴露规则/清退条件、万能关系名、文档覆盖率、继承深度和超阈值对象数。源表镜像率、近似对象类数、暴露层非语义字段数、核心破坏性变更次数、留出问题可推理率尚无可靠输入时返回 `null`，不造数。

## 5. 验证

- Skill parity：31 skills / 133 markdown pairs（`check-parity.mjs`）
- `tests/test_ontology_governance_skill.py`、`test_ontology_governance_spec.py`、`test_ontology_governance_v2_review.py`：全部通过
- Java：`OntologyModelServiceImplTest`、`OntologyModelControllerTest`、`OntologyModelPanelReadsTest`：124 passed（2026-12-21 本轮）
- 未触碰 155 服务器；未在这些提交中执行 155 实际部署/数据库升级。

## 6. 尚未闭环、不要误判为已实现

- 状态变更记录、流程定义状态机、状态词汇表目前是**主卡规则 + 生命周期文本/结构化扩展位**，还没有独立的平台对象/操作/校验器。
- 暴露视图投影（按部门/智能体）、权限边界与核心锁定的强制评审流程、季度指标持久化与统计任务尚未实现；`coreLocked` 只是治理标记，不会阻止写入。
- `Attribute`/`Relationship` 在 data-engine 的 I18n 标签仍使用 zh/en 直接标签；data-gov 治理元数据尚无专门前端编辑页。
- 迁移未在真实数据库执行；Java 变更新增表单字段，尚未在重新构建的 GeWu 镜像或 155 页面做端到端验证。
- data-gov AI 工具层是否把 `governance_spec` 从 Agent 输出解析并传入 CRUD 尚未逐工具确认，当前保证的是 API/Pydantic/仓储层。
