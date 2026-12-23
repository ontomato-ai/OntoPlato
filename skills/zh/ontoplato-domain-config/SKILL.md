---
name: ontoplato-domain-config
description: "把一个域的整套配置（业务模型、指标与动作、业务知识、组织与权限）复制或发布到同一 OntoPlato 服务的另一个域：用户说“把正式域复制一份到测试域”“测试域验证好了发布回正式域”“回滚到上次发布前”“导出一份域配置留底”时使用。业务数据库与业务记录不随迁移。需由源域和目标域的内置域管理员在平台外终端运行；只改本域权限用 ontoplato-permission，只改业务模型用 ontoplato-model-builder，只改指标或动作用 ontoplato-capability-builder。"
compatibility: Node.js 24+
---

# 域配置迁移

本技能用随包脚本 `node <this-skill>/scripts/domain-config.mjs`（`<this-skill>` 指本 `SKILL.md` 所在目录）在同一 OntoPlato 服务的不同域之间导出、复制、覆盖发布和回滚域配置。配置包的当前格式版本（`formatVersion`）、业务字段与旧版兼容拦截均由后端只读快照与预检接口统一决定，脚本补充规范服务 URL、运行镜像产品版本与导出时间；不兼容的旧版包需在当前版本重新导出。

典型流程是将正式域导出并复制到测试域；在测试域治理验证后导出，再覆盖发布回原正式域。每次导入前自动保存目标域备份快照，需要回滚时导入该备份即可。

## 按要求做到哪一步

| 用户目的 | 做法与完成依据 |
| --- | --- |
| 查账号可登录的域 | 省略配置 JSON 中的 `domainId`，执行 `domains <config.json>`。只读。 |
| 只做配置导出或留底 | 执行 `export <config.json> <package.json>`。仅生成只读快照，不改动任何域，不把导出说成已发布。 |
| 复制到测试域或覆盖发布 | 确认目标域与覆盖授权、暂停源/目标域的治理编辑与相关后台任务，并确认目标域的业务数据库已就绪后，执行 `import <target.json> <package.json> <backup.json>`。脚本自动完成版本与全量预检、保存目标域备份并在单事务内替换；交付时按业务语言说明写入条数、排除项、`authorizationChanges`（特别是需重新授予的工作流/产品保留资产授权）、外部固定 ID 调用方需按 `idMap` 更新的提示，以及备份与报告路径。 |
| 同域回滚恢复 | 仅在明确要求恢复时，将先前的同域自动备份包通过 `import` 导回原域（仍会先保存回滚前快照）。 |
| 专项回读核对或发版验收 | 仅当用户要求完整核对或执行发版 QA 验收时，按[域迁移核对与验收清单](references/acceptance.md)检查；不对常规迁移强加开发负向测试。 |

## 迁移范围与边界

配置包固定覆盖域配置对应的 22 张表（另附本域沙箱出网策略）：

- 完整本体原始定义（`json_rule`）：数据集说明、类、属性、关系及映射字段。
- 全部 Action 及包范围内的 Function。发布包（`kind: "release"`）仅包含 `PUBLISHED` 的 MetricView 及其预设参数组（`metric_view_binding`）；自动备份（`kind: "backup"`）包含包范围内全部状态的 MetricView 及其预设参数组，恢复时按原状态与原预设还原。
- 业务知识（含状态、标签）及知识、资产和指标预设参数组的存量检索向量。
- 组织树、组织岗位、成员归属和保护锁、岗位任职。
- 角色、管理操作策略、具体入口与对象策略、行列权限、角色与策略关联、用户直接角色、组织/岗位授权及共享范围、权限用户属性及派生用户属性的定义。
- 平台左栏默认显示（`domain_rail_default`）：全员默认显示的应用和智能体；跨域发布时目标域缺少对应对象的默认项会被跳过并列入报告。
- 本域沙箱出网策略（包顶层 `sandboxEgressPolicy`，不计入上述 22 张表）：本域默认策略与出网规则。

**保留与排除边界：**

- 发布包与备份均排除工作流生成的指标（及其预设参数组和专属函数）以及产品操作登记的函数，导入时保留目标域里的这些资产。
- 发布包（`kind: "release"`）同时排除直接指向这些保留资产的对象授权，以及指向源域私有智能体/触发器具体实例 ID 的 `AGENT`/`TRIGGER` 对象授权（在导出摘要的 `excludedGrants` 中汇报）；包内保留的 `AGENT`/`TRIGGER` 授权为类型级创建权（`CREATE`，空对象键）或跨域共享的内置对象授权，属正常保留项。替换策略时，目标域原策略上指向保留资产的授权随原策略删除，并在报告中提示重新授予。
- 自动备份（`kind: "backup"`）在 `object_policy_grant` 中保留备份时点指向保留资产的直接授权并附带瞬态布尔标记 `retained_asset_target: true`（不落库，仅允许同域备份恢复，发布包中出现会被拒绝）。
- 各域的业务数据库、业务记录、附件资源、模型及 Embedding 配置、数据源连接、智能体、MCP、域自定义技能、定时任务和对话历史留在各自环境。目标域的业务数据库必须提供业务模型映射所需的相同类/表、字段和关系标识；数据源切换由使用方配合发布完成。

**账号与 ID 映射规则：**

- 域 ID、域名、现有全局账号、密码、目标域成员及其 API Key 均保留。按精确 `loginCode` 匹配全局账号：已有则加入目标域，不存在则新建无默认密码的普通账号；源域内置管理员映射到目标域内置管理员，不将源管理员加入目标域，也不复制管理员 Key。
- 脚本原样上传配置包，由后端根据包原域、`kind` 与当前认证目标域判定模式：
  - **跨域发布（`kind: "release"`）**：包内单 ID 对象（含 `metric_view_binding`）统一生成新 ID 并重写关联，账号 ID 保持不变；外部硬编码引用 Action / Function / MetricView / 指标预设 ID 的调用方需按报告中的 `idMap` 更新。
  - **同域恢复（`kind: "backup"`）**：仅允许恢复回原域（`domain.id` 须等于目标域），保留原 ID。同编号策略就地更新，备份有而现库缺失的授权恢复，备份后新增的授权移除；带 `retained_asset_target: true` 且目标保留资产已被删除的授权跳过并逐条报告；包内资产引用缺失则整包拒绝。
- 包外授权须经定义属主确认种类和原键，目标域被替换的 Action / Function 若正被定时任务引用，后端会在修改前停止。仅凭域 API Key 问数的外部集成继续使用原 Key。

## 运行边界与前置条件

1. **平台外独立运行**：本工具运行在平台外（Node.js 24+，不依赖产品源码或第三方 npm 包）。后端 `/domain-config/*` 接口明确拒绝平台智能体回调凭据与查询授权，且要求**源域与目标域的内置域管理员**登录（不含超管和普通成员；目标域须预先由超管创建）。不要在平台内智能体回调中强行调用或尝试换身份绕过。在平台托管会话中被拒或无法运行时，礼貌说明这是迁移工具的固定运行方式而非故障：请两个域的内置域管理员在平台外终端运行本工具；只需改本域的某项配置时，改用 `ontoplato-permission`、`ontoplato-model-builder` 或 `ontoplato-capability-builder` 在当前域直接办理。
2. **单数据引擎实例**：权限缓存失效在事务提交后由后端统一完成，不含多实例缓存协调。
3. **向量配置一致**：源域与目标域的 Embedding 端点、模型与向量维度一致，且源域向量处于就绪态（发布导出前由后端校验就绪态，导入沿用存量向量不重算）。

## 准备配置与执行命令

已有平台外连接时，可同时省略 `loginCode` 和 `passwordEnv`，复用环境变量或 `application.yml` 的管理员连接。配置中的 `domainId` 仍需与登录域一致。

凭据仅保存在运行机的私密环境文件中（`chmod 600`，如 `ONTOMATO_DOMAIN_PASSWORD=...`），严禁写入本技能目录、配置 JSON 或对话日志。

为源域和目标域各准备一份不含密钥的连接配置 JSON（认证登录与接口细节由脚本自动处理）：

```json
{
  "url": "https://ontoplato.example.com",
  "domainId": "目标域ID",
  "loginCode": "目标域管理员登录名",
  "passwordEnv": "ONTOMATO_DOMAIN_PASSWORD"
}
```

- 同一服务下的所有域必须使用完全一致的规范 `url`（配置包会记录该 URL 以拦截跨服务误导入）。
- 缺省语言跟随本技能所在语言目录（无法识别时回退英文），需要显式覆盖报告与通知语言时在配置 JSON 中添加 `"locale": "zh-CN"` 或 `"locale": "en"`。

```bash
# 查看当前账号可登录的域列表（配置 JSON 中省略 domainId）
node <this-skill>/scripts/domain-config.mjs domains source.json

# 1. 导出正式域并复制到测试域（自动先保存 test-before-import.json 备份）
node <this-skill>/scripts/domain-config.mjs export production.json production-package.json
node <this-skill>/scripts/domain-config.mjs import test.json production-package.json test-before-import.json

# 2. 在测试域验证后导出，发布回正式域
node <this-skill>/scripts/domain-config.mjs export test.json tested-package.json
node <this-skill>/scripts/domain-config.mjs import production.json tested-package.json production-before-publish.json

# 3. 如需回滚正式域，导入发布前备份（仍会先保存回滚前快照）
node <this-skill>/scripts/domain-config.mjs import production.json production-before-publish.json production-before-restore.json
```

- 每次必须使用新的输出文件名：脚本拒绝覆盖已有包、备份或 `.result.json` 报告，并以 `0600` 权限落盘。严禁手工删表或混拼不同域的数据。
- 脚本自动执行：版本与格式预检 → 同服务 URL 校验 → 拉取目标备份快照 → 全量预检 → 写盘本地备份 → 单个事务内校验期望快照并替换域配置 → 提交后后端统一失效权限缓存。若备份后目标配置发生变化，导入直接中止。

## 结果、失败与超时处理

- 成功时打印目标域、各表写入条数（`counts`）、排除资产/授权统计、`authorizationChanges`（含 `removedGrants`、`removedWorkflowGrants`、`removedProductGrants`、`workflowMetrics`、`productFunctions`、`preservedGrants`、`restoredGrants`、`skippedGrants` 及可读 `notices`）、跨域发布时目标域没有对应对象而未带入的左栏默认项（`skippedRailDefaults`）、备份路径与 `<BACKUP>.result.json` 报告路径（完整 `idMap` 保存在报告文件中）。
- 任意表出现未知列、非法字段、引用缺失或事务失败时，整包报错并指明表名与 1 起始行号；配置修改、本次新建账号与入域关系全部回滚，目标域状态不变。
- HTTP 超时或提交状态不明时立即停止并先回读目标域实际状态，绝不自动重试或自动导入备份。
- 交付时不输出密码、token 或 API Key；需要详细回读或发版验收时再按[域迁移核对与验收清单](references/acceptance.md)逐项确认。
- 向用户汇报时用业务语言说明迁移了哪些配置、跳过或需重新授予什么、外部调用方要改什么、备份在哪里，不罗列内部表名、字段名、`formatVersion` 或完整 `idMap`，除非用户要求。
- 认证或权限被拒时说清卡在哪一步：本工具只接受源域与目标域的内置域管理员，超管和普通成员都会被拒，请对应域管理员运行；目标域不存在时请超管先创建。这些都不是平台缺陷，不转产品反馈。
