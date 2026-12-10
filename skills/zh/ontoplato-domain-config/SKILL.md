---
name: ontoplato-domain-config
description: "在同一个 OntoPlato 服务的不同域之间导出、复制、覆盖发布和恢复本体、计算资产、知识及组织权限配置（格式 4）。业务数据和 A/B 库由使用方管理。"
compatibility: Node.js 24+
---

# 域配置迁移

本技能交付一个配置包（格式 4，`formatVersion: 4`）和两个操作：导出、导入。5.0 导出的格式 3 包仍可导入，按没有派生用户属性定义处理。典型流程是将正式域导出并导入测试域；在测试域治理验收后导出，再覆盖发布回原正式域。每次导入前自动保存目标域备份快照，需要回滚时导入该备份即可。

使用随包脚本 `node <this-skill>/scripts/domain-config.mjs`（`<this-skill>` 指本 `SKILL.md` 所在目录），不依赖平台会话回调、产品源码或第三方 npm 依赖。配置包的业务字段与格式版本由后端只读快照生成，脚本补充规范服务 URL、运行镜像产品版本与导出时间。实机验收核对清单见[域迁移验收清单](references/acceptance.md)。

## 迁移范围

固定覆盖以下 21 张域配置表：

- 完整本体原始定义（`json_rule`）：数据集说明、类、属性、关系及映射字段。
- 全部 Action 及包范围内的 Function。发布包（`kind: "release"`）仅包含 `PUBLISHED` 的 MetricView 及其预设参数组（`metric_view_binding`）；自动备份（`kind: "backup"`）包含包范围内全部状态的 MetricView 及其预设参数组，恢复时按原状态与原预设还原。
- 业务知识（含状态、标签）及知识、资产和指标预设参数组的存量检索向量。
- 组织树、组织岗位、成员归属和保护锁、岗位任职。
- 角色、管理操作策略、具体入口与对象策略、行列权限、角色与策略关联、用户直接角色、组织/岗位授权及共享范围、权限用户属性及派生用户属性的定义。

**保留与排除边界：**

- 发布包与备份均排除工作流生成的指标（及其预设参数组和专属函数）以及产品操作登记的函数，导入时保留目标域里的这些资产。
- 发布包（`kind: "release"`）同时排除直接指向这些保留资产的对象授权，以及指向源域私有智能体/触发器具体实例 ID 的 `AGENT`/`TRIGGER` 对象授权（在导出摘要的 `excludedGrants` 中汇报）；包内保留的 `AGENT`/`TRIGGER` 授权为类型级创建权（`CREATE`，空对象键）或跨域共享的内置对象授权，属正常保留项。替换策略时，目标域原策略上指向保留资产的授权随原策略删除，并在报告中提示重新授予。
- 自动备份（`kind: "backup"`）在 `object_policy_grant` 中保留备份时点指向保留资产的直接授权并附带瞬态布尔标记 `retained_asset_target: true`（不落库，仅允许同域备份恢复，发布包中出现会被拒绝）。
- 业务 A/B 库、业务记录、附件资源、模型及 Embedding 配置、数据源连接、智能体、MCP、域自定义技能、定时任务和对话历史留在各自环境。目标 A/B 库必须提供本体映射所需的相同类/表、字段和关系标识；数据源切换由使用方配合发布完成。

**账号与 ID 映射规则：**

- 域 ID、域名、现有全局账号、密码、目标域成员及其 API Key 均保留。按精确 `loginCode` 匹配全局账号：已有则加入目标域，不存在则新建无默认密码的普通账号；源域内置管理员映射到目标域内置管理员，不将源管理员加入目标域，也不复制管理员 Key。
- 脚本原样上传配置包，由后端根据包原域、`kind` 与当前认证目标域判定模式：
  - **跨域发布（`kind: "release"`）**：包内单 ID 对象（含 `metric_view_binding`）统一生成新 ID 并重写关联，账号 ID 保持不变；外部硬编码引用 Action / Function / MetricView / 指标预设 ID 的调用方需按报告中的 `idMap` 更新。
  - **同域恢复（`kind: "backup"`）**：仅允许恢复回原域（`domain.id` 须等于目标域），保留原 ID。同编号策略就地更新，备份有而现库缺失的授权恢复，备份后新增的授权移除；带 `retained_asset_target: true` 且目标保留资产已被删除的授权跳过并逐条报告；包内资产引用缺失则整包拒绝。包外待审批授权随保留策略留存，随被删策略级联移除并报告条数。
- 包外授权须经定义属主确认种类和原键，目标域被替换的 Action / Function 若正被定时任务引用，后端会在修改前停止。仅凭域 API Key 问数的外部集成继续使用原 Key。

## 连接方式与前置条件

1. Node.js 24+，可在平台外独立运行（脚本通过目标实例 `GET /api/data-query/sso/publicKey` 获取 RSA 公钥并经 `POST /api/data-query/sso/doLogin` 登录）。
2. 源域与目标域的内置域管理员凭据（域须预先由超管创建）。
3. 单数据引擎实例（权限缓存失效在事务提交后由后端统一完成，不含多实例缓存协调）。
4. 源域与目标域的 Embedding 端点、模型与向量维度一致，且源域向量处于就绪态（发布导出前由后端校验就绪态，导入沿用存量向量不重算）。

## 准备配置

凭据仅保存在运行机的私密环境文件中（`chmod 600`，如 `ONTOMATO_DOMAIN_PASSWORD=...`），严禁写入本技能目录、配置 JSON 或对话日志。

为源域和目标域各准备一份不含密钥的连接配置 JSON：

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
- 需要查看当前账号可登录的域列表时，省略 `domainId` 执行：

```bash
node <this-skill>/scripts/domain-config.mjs domains source.json
```

## 执行命令

导出仅做只读快照。执行导入覆盖前，确认已取得目标域覆盖授权、暂停源/目标域的治理编辑与相关后台任务，并确认业务 A/B 库就绪：

```bash
# 1. 导出正式域并复制到测试域（自动先保存 test-before-import.json 备份）
node <this-skill>/scripts/domain-config.mjs export production.json production-package.json
node <this-skill>/scripts/domain-config.mjs import test.json production-package.json test-before-import.json

# 2. 在测试域治理验收后导出，发布回正式域
node <this-skill>/scripts/domain-config.mjs export test.json tested-package.json
node <this-skill>/scripts/domain-config.mjs import production.json tested-package.json production-before-publish.json

# 3. 如需回滚正式域，导入发布前备份（仍会先保存回滚前快照）
node <this-skill>/scripts/domain-config.mjs import production.json production-before-publish.json production-before-restore.json
```

- 每次必须使用新的输出文件名：脚本拒绝覆盖已有包、备份或 `.result.json` 报告，并以 `0600` 权限落盘。严禁手工删表或混拼不同域的数据。
- 导入执行顺序：版本与格式预检（`/domain-config/preflight/version`）→ 同服务 URL 校验 → 拉取目标备份快照 → 全量预检（`/domain-config/preflight`）→ 写盘本地备份 → 单个 PostgreSQL 事务内校验期望快照、处理成员与 ID 映射并经各属主校验后替换 21 张表 → 事务提交后后端统一失效权限缓存。若备份后目标配置发生变化，导入会直接中止。

## 结果与回滚

- 成功时打印目标域、各表写入条数（`counts`）、排除资产/授权统计、`authorizationChanges`（含 `removedGrants`、`removedWorkflowGrants`、`removedProductGrants`、`workflowMetrics`、`productFunctions`、`removedPendingGrants`、`preservedGrants`、`restoredGrants`、`skippedGrants`、旧包接口功能组换算的 `managementGroupChangeImpliesRead` 与 `managementGroupReconfigurationRequired` 及可读 `notices`）、备份路径与 `<BACKUP>.result.json` 报告路径（完整 `idMap` 保存在报告文件中）。导入旧格式配置包（含 `management_policy_operation`）时，按不扩大规则自动换算为功能组授权：全组覆盖按对应档导入，全组更改无查看换算为更改档并记入 `managementGroupChangeImpliesRead`，仅覆盖组内部分操作的不导入该组并记入 `managementGroupReconfigurationRequired`，导入正常完成。
- 任意表出现未知列、非法字段、引用缺失或事务失败时，整包报错并指明表名与 1 起始行号；配置修改、本次新建账号与入域关系全部回滚，目标域状态不变。
- HTTP 超时或提交状态不明时立即停止并先回读目标域实际状态，绝不自动重试或自动导入备份。
- 交付时给出配置包、备份、报告路径及回读核对结果（详见[域迁移验收清单](references/acceptance.md)），不输出密码、token 或 API Key，不把仅导出说成已发布。
