---
name: ontoplato-domain-config
description: "在同一个 Ontomato 企业版服务的不同域之间导出、复制、覆盖发布和恢复本体、计算资产、知识及组织权限配置。适用于使用管理操作与对象策略的企业版；业务数据和 A/B 库由使用方管理。"
---

# 域配置迁移

本 Skill 交付一个配置包和两个操作：导出、导入。正式域导出后导入测试域；测试验收后导出，再导入原正式域。每次导入先备份目标配置，需要恢复时导入这份备份。

使用随包 [domain-config.mjs](scripts/domain-config.mjs)，不需要产品源码或安装 npm 依赖。配置包为格式 3（`formatVersion: 3`），业务字段及版本号由企业后端快照提供，脚本补充服务地址、运行镜像实际产品版本和导出时间。4.1.9 导出的配置包须先将源服务升级到 5.0 再重新导出；旧 5.0 格式 2 配置包须用新版重新导出。历史验收以 [验收记录](references/acceptance.md) 中的时间和版本为准。

## 范围

固定包含以下 20 张域配置表对应的内容：

- 完整本体原始定义（`json_rule`），包括数据集说明、类、属性、关系及映射字段。
- 全部 Action 及包范围内的 Function。发布包只含 `PUBLISHED` 的 MetricView 及其预设参数组（`metric_view_binding`），自动备份包含包范围内全部状态的 MetricView 及其预设参数组，恢复时按原状态与原预设还原。
- 业务知识及状态、标签，以及知识、资产和指标预设参数组的现有检索向量。
- 组织树、组织岗位、成员归属和锁、岗位任职。
- 角色、管理操作、具体入口和对象策略、行列权限、角色与策略关联、用户直接角色、组织/岗位授权及共享范围、权限用户属性。

发布包和备份均排除工作流生成的指标（及其预设参数组和专属函数）以及产品操作登记的函数，导入保留目标域里的这些资产及工作流指标预设。发布包（`kind: "release"`）同时排除直接指向这些保留资产的对象授权；替换策略时，目标域原策略上指向保留资产的授权随原策略删除，实际删除后在报告中提示重新授予。自动备份（`kind: "backup"`）在 `object_policy_grant` 中保留备份时点指向保留资产的直接授权，并在对应行附带布尔标记 `retained_asset_target: true`。该字段不落库，只允许出现在备份包且仅用于同域恢复；发布包中出现 `retained_asset_target` 会被后端拒绝。

业务 A/B 库、业务记录、附件资源、模型及 Embedding 配置、数据源连接、智能体、MCP、域自定义 Skill、定时任务和用户历史均留在各自环境。A/B 库必须提供本体使用的相同类/表、字段和关系标识；连接切换由使用方配合发布完成。

域 ID、域名、现有全局账号、密码、目标域成员及其 API Key 保留。人员先按精确 loginCode 查全局账号，已有账号先加入目标域；确实不存在时才创建无默认密码的普通账号。源域内置管理员映射到目标域内置管理员，不把源管理员加入另一个域，也不复制管理员身份或 Key。

导入覆盖上面列出的配置，脚本原样上传配置包，由后端根据包的原域、`kind` 与当前认证目标域判定映射模式：

- **发布（`kind: "release"`）**：包内单 ID 对象（含 `metric_view_binding`）由后端统一生成新 ID 并替换关联，账号身份不重编号。包内动作、函数和指标的授权使用对应的新 ID。直接引用 Action/Function/MetricView/指标预设 ID 的外部调用需按导入报告中的 `idMap` 更新。
- **同域恢复（`kind: "backup"`）**：备份限定恢复回原域（包内 `domain.id` 须与目标域一致），包内对象保留原编号。同域恢复按备份时点对齐策略、角色与授权：包内仍存在的同编号策略直接更新，相同授权保留、备份有而现库缺失的授权恢复、备份后新增的授权移除；带 `retained_asset_target: true` 的授权若指向的保留资产已被工作流或应用删除，会跳过该条授权并逐条报告；包内资产引用缺失则整包拒绝。包外待审批授权随保留的同编号策略原样留存，随被删除的策略级联删除并报告删除条数。

包外授权须由目标域的定义属主确认种类和原键，否则导入在建号、入域或覆盖配置之前停止。若本次替换的目标域 Action 或 Function 被平台定时任务引用，后端会在修改前停止。对接只使用域 API Key 问数时，原 Key 继续使用。

## 运行条件

1. Node.js 24 或以上。
2. 源/目标域的内置域管理员凭据。域本身预先由超管创建；沿用当前任务已授权的环境和操作范围。
3. 单个数据引擎实例。权限缓存失效由企业后端在导入事务成功提交后统一执行；多实例协调不在此版本覆盖范围内。
4. 两域使用相同的 Embedding 地址、模型及维度，向量状态就绪。发布导出时由后端快照校验源域向量状态就绪；导入保留现有向量，不调用模型重新生成，不改变目标连接。

同域配置复制需要原样保存策略与业务数据规则，包括在普通页面上不可见的目标引用。企业后端为导出和备份提供一致的只读快照。导入时，后端在一个 PostgreSQL 事务中解析和加入成员、完成 ID 映射并经各拥有者校验全部表后替换配置；任意表出现未知列、非法字段或约束违背都会拒绝整包并指明表名与 1 起始行号。

## 准备配置

凭据只放在运行机器的私密环境文件中，不放在本 Skill 或配置包里。例如环境文件定义 `ONTOMATO_DOMAIN_PASSWORD=...`，权限设为 600。通过当前 shell 加载，不在命令行参数、日志或对话中展开值。

源域和目标域各准备一个配置 JSON，仅包含非密钥连接资料及密码环境变量名：

```json
{
  "url": "https://ontomato.example.com",
  "domainId": "目标域ID",
  "loginCode": "目标域管理员登录名",
  "passwordEnv": "ONTOMATO_DOMAIN_PASSWORD"
}
```

需要查可登录域时，省略 domainId 执行：

```sh
node <this-skill>/scripts/domain-config.mjs domains source.json
```

同一服务各域使用完全相同的规范 URL。配置包记录这个 URL，用于阻止误导入另一服务。默认使用中文交付，英文交付时在配置 JSON 中设置 `"locale": "en"`。

## 执行

导出本身只读取所列配置。发布时协调暂停源/目标域的治理编辑和有关后台任务，并让使用方准备好 A/B 库。确认当前任务已经授权覆盖目标域；已有明确授权就直接执行，未指定目标时先问清目标。不要把测试授权用于其他域。

```sh
# 复制正式域到测试域
node <this-skill>/scripts/domain-config.mjs export production.json production-package.json
node <this-skill>/scripts/domain-config.mjs import test.json production-package.json test-before-import.json

# 治理验收后发布回正式域
node <this-skill>/scripts/domain-config.mjs export test.json tested-package.json
node <this-skill>/scripts/domain-config.mjs import production.json tested-package.json production-before-publish.json

# 恢复正式域配置；恢复前仍保存一份当前配置
node <this-skill>/scripts/domain-config.mjs import production.json production-before-publish.json production-before-restore.json
```

每次使用新文件名。脚本拒绝覆盖已有包、备份和报告；文件权限为 600，因为包内有业务知识、人员及授权信息。保持整包完整，不手工删表或混拼不同域的数据。

后端先经独立版本预检检查来源版本与格式（保留 4.1.9 升级重导提示），再由脚本校验同服务 URL、获取目标备份快照并提交原包与目标期望快照做完整预检。通过后，脚本先保存目标备份，再提交相同的原包与目标期望快照执行导入：后端在一个 PostgreSQL 事务中核对目标快照、复用或创建成员、完成 ID 映射并经各拥有者校验后替换配置；事务成功提交后由后端统一失效权限缓存。目标配置在备份后发生变化会停止，重新核对变更后再操作。

## 结果与恢复

- 成功输出目标域、后端实际写入的各表数量（`counts`）、资产和授权排除数量及原因、授权变更明细（`authorizationChanges`）、备份及 `.result.json` 报告路径；报告包含源包和目标备份的排除数、后端给出的授权变更明细，以及各单 ID 表（含 `metric_view_binding`）的新旧 ID 对照（`idMap`）。
- `authorizationChanges` 由后端返回，包含随原策略删除的保留资产授权数（`removedGrants`、`removedWorkflowGrants`、`removedProductGrants`）及受影响的工作流指标和产品函数（`workflowMetrics`、`productFunctions`）、随被删策略移除的待审批授权数（`removedPendingGrants`）、同域恢复保留和恢复的授权数（`preservedGrants`、`restoredGrants`），以及因保留资产已不存在而跳过的授权列表（`skippedGrants`，每条含 `table`、`row`（1 起始）、`policyId`、`targetKind`、`targetKey`、`verb`、`scope`）。脚本仅据此输出对应通知，不自行从包内容推算授权与跳过。
- 包内任意表出现未知列、非法行、引用缺失或事务失败时，导入报错并指明具体表名与 1 起始行号；配置修改、此次新建的账号和新增的域成员关系一起回滚，目标库不变。导入备份时保留已有账号及 Key。
- 权限缓存失效由后端在事务成功提交后统一持有，脚本不再单独调用角色保存接口。
- HTTP 超时或提交状态不明时停止，先读取目标实际状态；不自动重试，也不自动导入备份。
- 恢复的是本包配置范围；A/B 业务数据和连接由使用方配合恢复。用户已有历史保留，跨域发布后直接资产 ID 引用仍需按导入报告中的 `idMap` 处理。

交付时给出包、备份、报告位置及实际验证结果，不输出密码、token 或 Key。按本次约定，用目标域读取本体、资产、组织权限，并用原有 API Key 确认接入保持有效；不把只完成导出说成已发布。
