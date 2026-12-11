---
name: ontoplato-permission
description: "维护 OntoPlato 域内访问权限与身份治理：组织树、成员与保护锁、岗位、角色、三类权限策略（接口权限/业务数据/入口与对象）、组织授权、用户属性行权限、批量 API Key，以及已登记外部身份插件的目录预检与同步触发。"
---

# 权限配置

## 围绕同一本体工作

OntoPlato 是本体平台：它描述一个业务领域，并用这套共同语义连接数据、回答问题、提供业务操作。本技能维护谁能进入 OntoPlato 本体上下文，以及能使用哪些管理操作、入口对象、属性列与数据行。这些是本体数据之上的访问规则，不是要加进 ontomap 的业务关系。

- 本体模型与数据写入见 `ontoplato-model-builder`；
- 流程编排与工作流步骤授权衔接见 `ontoplato-workflow-admin`；
- 域配置跨环境迁移见 `ontoplato-domain-config`。

本包在本地参考中提供完整 HTTP 契约（无独立 CLI 脚本，使用可用 HTTP 客户端与已授权身份调用，不需要产品源码）：

- [API 参考](references/api.md)：完整接口路径、认证与请求示例；
- [权限体系配置指南](references/permission-guide.md)：面向管理员的组织、岗位、授权与 API Key 配置手册；
- [用户属性行权限操作手册](references/user-attribute-row-permissions.md)：动态参数行权限规则与排查。

所有 HTTP 路径均经平台前端基础地址转发：`<envUrl>/api/data-query<接口路径>`。按需核对目标部署的返回契约：组织快照应含 `grantScopes` 且成员行含 `locked`（`0`/`1`，无主次之分），参数目录 `account` 项含 `reference`/`type`；外部认证与花名册同步统一通过部署目录 JAR 身份插件（`backend_data/identity-plugins/<id>/` 与 `backend_data/identity-plugins.yaml`）接入。

## 权限模型总览

```text
组织单位（sys_org_unit：每域一棵树、单个根）
  ├── 成员（sys_org_membership：userId ↔ orgId，平等多组织，可 locked）
  ├── 岗位（sys_org_position：隶属某组织，assigneeIds 必填且须已为该组织成员）
  └── 组织授权（sys_org_role_grant）
        recipient = organization | subtree | position
        roleIds   = 赋予的有效角色集合
        scopes    = 共享哪些组织数据（organization / subtree / position / member / self_*）

角色（sys_role）
  ├── 直接成员（sys_role_user_rlt）
  └── 关联策略（sys_role_post_rlt）

权限策略（sys_post / PolicyTypes）
  ├── 接口权限策略（postType=1）：按属主声明的功能组授予查看（READ）或更改（CHANGE）；混合组授更改同时满足查看
  ├── 业务数据策略（postType=2）：sys_data_permission 行（dataType=1）/ 字段（dataType=2）权限；fullData=1 为全量业务数据
  └── 入口与对象策略（postType=3）：授予具体入口及入口带出的面板、投影、组件、智能体、动作与指标
```

关键硬约束：

- **每域仅一棵组织树**：第一个单位为根，第二个 `parentId` 为空的单位会被拒绝；`unit/save` 忽略客户端传入的 `code` 并自动生成 `org-<uuid>`，不要拿 `code` 当业务主键。
- **角色类型与必填字段**：`roleName` 域内唯一（同时作为工作流步骤的 `roleCode`）；普通业务角色用 `roleType=0`，`roleType=1` 为管理角色（管理员角色按发行规则固定拥有全部接口功能组权限，不要随手新建管理角色）；`role/save` 须携带 `roleDesc`。
- **关联接口为全量替换语义**：`addRoleUserRlt`、`addRolePostRlt` 与接口功能组配置接口底层均为 **replace** 语义（提交什么集合就变成什么集合）；修改前必须先读全量集合再合并提交，防止误删既有绑定。
- **所有来源取并集**：同一资源上增加窄规则不会收窄另一来源的全行授权；删除单位/岗位/授权存在引用保护，须先清子项、成员与授权。

## 准备与身份

授权引用当前 ontomap 的类名、属性名和行条件，不修改业务对象之间的关系。先通过元数据和有效权限入口查清事实，再落到现有规则；模型改名后核对引用，绝不为消除名称不匹配而扩大授权。

域内操作使用当前域管理凭据（`tk` 请求头，或先调 `GET /sso/publicKey` 用 RSA PKCS#1 v1.5 加密后调 `POST /sso/doLogin` 获取；无域 `superAdmin` 仅用于全局账号启停/删除与目录插件同步）。先调 `GET /user/getCur` 确认身份与当前域，不通过请求体换域，也不自动提权。

通用管理命令以 `loginCode` 或稳定 `userId` 精确识别，不凭重名猜测账号；组织和岗位使用服务端 ID，重名时核对完整组织路径。账号资料全局共用，成员归属、组织授权、权限属性与 API Key 按域管理。

## 用户与 API Key

- **批量账号资料（`POST /user/importUserBatch`）**：按 `loginCode` 复用或预建并加入当前域；仅更新本次明确提交的字段（未提交保留，可选字段传 `""` 清空），不改已有密码、角色、组织、岗位或权限属性。新账号无默认本地密码，需密码时明确调用重置密码接口。单批整体成功或失败。
- **成员自助 API Key**：每个成员在每个域可有多个 Key，由本人在账号菜单（左下角头像 → API Key）新建和删除，Key 以本人在该域的身份与权限执行。新建、删除只接受交互登录，API Key 会话与智能体执行都会被拒绝；需要替他人取得 Key 时只能用下面的批量签发。
- **批量签发 API Key（`POST /user/issueApiKeyBatch`）**：只接受管理员的交互登录（`tk` 登录令牌），用 API Key 或由智能体代办调用都会被拒绝（403）；签发出的 Key 由服务端命名为“管理员签发”；默认 `regenerate: false` 只给没有任何 Key 的成员签发一个；仅在明确要求换 Key 时设为 `true`（先吊销该成员已有的全部 Key，再签发一个新的）。明文仅返回一次，保存至用户指定路径或非公开受限权限文件并报告路径，不在对话、日志或仓库中打印凭据；响应丢失时先读回状态，不能盲目重签。
- **全局账号启停与删除**：由无域 `superAdmin` 调用 `setGlobalUserEnabled`（显式传布尔 `enabled`）或全局删除。停用保留组织与凭据记录，重启用恢复未过期未撤销凭据；要吊销某成员在本域的全部 Key 用 `POST /user/revokeApiKey`。

## 组织树、成员、岗位与组织授权

1. **组织单位与成员**：先读 `GET /organization/snapshot`。一人可平等加入多个组织（`{userId, orgId}`），无主职/兼职之分；新加入默认未锁定，需长期保留的归属调用 `membership/lock` 显式锁定。普通移出锁定关系会失败，严禁为跑通批量操作擅自解锁。移出组织时原子解除该组织的全部任职。完整替换某人全部归属使用[完整组织归属替换](references/api.md#完整组织归属替换)，遗漏锁定关系会整批拒绝。
2. **岗位（`/organization/position/state/save`）**：`assigneeIds` 必填（空数组清空任职，缺字段报错），任职人必须已属于该组织。先读快照保留未改动的任职人；岗位本身不保存角色或汇总开关。
3. **组织授权（`/organization/grant/save`）**：把角色与组织共享数据范围授予组织直属成员（`organization`）、组织及下级成员（`subtree`）或岗位任职人（`position`）。新建时 `original: null`，编辑时填原 `{grantType, sourceId}`，`roleIds` 与 `scopes` 均为完整集合；删除用 `grant/delete`，不用空集合模拟删除。
   - `scopes` 可组合 `organization`、`subtree`、`position`、`member`（须带所属组织上下文，不带入个人特批或其他组织授权）以及相对范围 `self_organization` / `self_subtree` / `self_descendants`（按每个接收人自身基组织解析，不填 `targetId`/`userId`）。
   - 若某人仅应看部分下级，须按用户要求收窄宽的共同授权，不能靠叠加窄岗位范围来“抵消”宽授权。

## 策略与用户属性行权限

- **接口权限策略（`postType=1`）**：先查属主声明的接口功能组目录（`GET /platform/governance/policy-configuration/management-catalog`），按全量替换语义提交各功能组的显式最高档（`READ` / `CHANGE`，仅提交该组实际声明的档位）。
- **业务数据策略（`postType=2`）**：行规则（`dataType=1`）与字段规则（`dataType=2`，`0` 不可见 / `1` 可见 / `2` 仅分组）的 `permission` 为 JSON 字符串，配置入口见 [API 参考](references/api.md#保存行列规则)。
- **入口与对象策略（`postType=3`）**：在策略详情统一用「入口」和「对象」两个页签管理页面入口及十类对象授权（面板、投影、基础组件、应用、智能体、指标、读函数、写函数、动作、流程、任务触发），以及可新建对象类型（`CREATE`）和已发布 `ACTION` 的执行范围（`EXECUTE`）。对象档位按阶梯展开（面板/投影/基础组件/指标/读函数/任务触发：使用→编辑；智能体：使用→查看→编辑；应用/流程/写函数：仅编辑；动作：执行（范围）与编辑两维独立）。授权变更须经人确认，通过治理页 `/permissions/policies` 或各对象详情页统一的「权限」页签（`permissionPolicies.changeObjectPermission`，平台内配合 `ontoplato-page-operator`）完成，不提供数据引擎直调写接口；详见 [API 参考](references/api.md#管理入口与对象策略posttype3)。
- **用户属性行权限**：账号已有字段直接引用 `{{account.*}}`；额外业务值按域保存为用户属性数组（`POST /user/importPermissionAttributes`，仅提交变更键，`[]` 清空，不通过完整账号接口维护单个属性）。按参数目录原样使用单值/数组引用，不固化具体人名或值。缺值按比较未知处理（`or` 中其他成立分支仍有效，`and` 不成立，`not` 不因缺值放行）；名单字符串使用精确名单四分支写法，禁止用 `%姓名%` 误命中重前缀姓名。共享组织数据按覆盖成员各自绑定整条条件再合并，不混配不同人参数。对应关系已在本体类里（如员工类的工号 ↔ 企业微信账号）时，定义派生属性（`POST /user/savePermissionAttributeSource`）由平台按账号现读，不导入副本；同一属性名不能既派生又存储。

## 外部身份插件目录同步

仅当用户明确要求查看或触发已登记的身份/目录插件同步时，调用[目录插件同步接口](references/api.md#目录插件同步)（仅限无域 `superAdmin`）。目标域、定时策略、缺席撤域（`allowDomainMembershipRevoke`）与全局删号（`allowGlobalAccountDelete`）均由部署侧 `backend_data/identity-plugins.yaml` 固定，请求体不接受越权覆盖，严禁把普通导入请求扩大为一次目录同步。

触发正式同步的标准顺序：

1. 先查 `GET /platform/identity-plugins` 确认插件状态与策略；
2. **先运行只读预检** `POST /platform/identity-plugins/{pluginId}/directory/preview`，核对各域变更计数、`orgsWithoutRoleGrants` 提示、告警与 `skipped` 清单；
3. 经用户确认后再执行 `POST /platform/identity-plugins/{pluginId}/directory/sync`（并发执行返回 `409 SYNC_ALREADY_RUNNING`）；
4. 如实报告各域状态（`SUCCESS` / `PARTIAL` / `FAILED`）与 `skipped` 明细，绝不把部分成功当全部成功，也不为跳过人员补宽权限。

目录同步唯一规则：锁定关系（`locked=1`）永远保留，受管范围（`managedScope.rootOrgPaths`）内未锁定关系跟随快照，范围外手工组织关系一律不动；目标域缺根组织按域报错回滚，不静默建根，也不自动清除本域直接角色。

## 核对与交付

每次写入后回读实际账号、组织或授权状态，并调用 `POST /user/getEffectivePermissions` 核对本人数据权限、共享组织数据行、最终有效权限与来源（同时检查 `fullData` 与 `fullRowPermissions`，不要在 Agent 内自行推演替代服务端结果）。

HTTP 非 2xx 或响应 `success: false` 均为失败：立即停止依赖该结果的后续写入，报告已成功项，重试前先回读，绝不自动提权修错。持有目标普通成员合法凭据时，从其真实查询入口验证结果；无凭据时明确说明仅完成了配置读回与有效权限视图核对。交付变更对象、核对结果、凭据文件位置和未完成项，不输出明文密码或 token。
