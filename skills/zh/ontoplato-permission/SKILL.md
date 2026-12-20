---
name: ontoplato-permission
description: "排查和配置 OntoPlato 域内谁能看、能用、能改什么：用户问“为什么看不到某数据或页面”“为什么没法保存或执行”“给某成员、部门或岗位开通或收回权限”“只让他看本部门的数据”时使用。覆盖组织树、成员、岗位、角色、权限策略、组织授权、按用户属性限定数据行、批量签发 API Key，以及已登记外部身份插件的目录预检与同步。改业务模型用 ontoplato-model-builder，改流程审批人用 ontoplato-workflow-admin，跨域复制配置用 ontoplato-domain-config。"
---

# 权限配置

## 用途与接力

本技能维护本域访问规则：谁能进入哪些页面和应用、使用哪些管理操作与对象、看到哪些数据列和行。这些规则建立在业务模型之上，不改业务对象之间的关系。

- 业务模型与业务数据写入用 `ontoplato-model-builder`；
- 流程步骤的审批人与承办人用 `ontoplato-workflow-admin`，办理待办用 `ontoplato-workflow-operator`；
- 智能体的使用范围与自动化执行身份用 `ontoplato-agent-builder`；
- 域配置跨域迁移用 `ontoplato-domain-config`。

动作授权与接口权限用下方随包命令。其他任务按需查阅对应参考。

- [API 参考](references/api.md)：完整接口路径、认证与请求示例；
- [权限体系配置指南](references/permission-guide.md)：面向管理员的组织、岗位、授权与 API Key 配置手册；
- [用户属性行权限操作手册](references/user-attribute-row-permissions.md)：动态参数行权限规则与排查。

只问影响结果、现有信息也无法确定的业务条件。用户只问现状或“为什么看不到”时只读排查：动作用 `inspect`，数据行列查有效权限（见[核对与交付](#核对与交付)），页面或对象查对应策略与对象协作者。要求办理且接收者、目标和范围明确时直接办，自行定位，不让用户选择策略类型、重复确认或手动提交。

## 直接办理动作和接口授权

先分清用户要配置独立动作还是流程待办。待办由流程步骤和实际承办人决定，按 `ontoplato-workflow-admin` 或 `ontoplato-workflow-operator` 处理。不要给待办补独立执行权。

使用 `node <this-skill>/scripts/permission.mjs`，平台内沿用本轮身份，平台外用 `ONTOMATO_URL` 加 `ONTOMATO_TK` 或 `ONTOMATO_API_KEY`。角色、策略、动作都能按准确名称或 ID 定位。

**按目的选命令，下面的示例彼此独立。** 只查现状用 `inspect`。增加用 `grant`，撤销用 `revoke`。两条写命令已包含定位、读取原授权、仅增减指定项和回读。参数齐全时直接运行一次。只在缺参数时查目录，动作名不确定用 `actions`，缺字段名用 `fields`，缺接口操作 ID 用 `operations`。

```sh
node <this-skill>/scripts/permission.mjs actions "审批订单"
node <this-skill>/scripts/permission.mjs fields --action "审批订单"
node <this-skill>/scripts/permission.mjs inspect --role "销售经理" --action "审批订单"
node <this-skill>/scripts/permission.mjs grant --role "销售经理" --action "审批订单" --scope self_organization --field department
node <this-skill>/scripts/permission.mjs revoke --policy "订单维护" --action "审批订单" --edit
node <this-skill>/scripts/permission.mjs operations "流程"
node <this-skill>/scripts/permission.mjs grant --role "流程设计者" --operation workflow.save
```

- 只给某角色时传 `--role`。脚本读取角色策略及全域来源，必要时创建并关联独享策略，撤销只改独享来源。用户点名改某策略时才用 `--policy`，注意它会影响全部关联角色。`--everyone` 只用于明确面向本域全员的授权。传 `--operation "*"` 可启停全部管理操作通配；传 `--action "*"` 可配置全部动作执行（仅限 `--scope all`）或全部动作编辑（`--edit`）。撤销具体接口或具体动作只删除对应的原始精确行，绝不改动或清空 `*` 通配行；若策略或并集来源仍存在通配覆盖，回执会返回 `stillEffective: true` 与 `wildcardNotice` 提示，需明确传 `--operation "*"` 或 `--action "*"` 才能撤销通配。
- 执行权用 `--scope`，编辑权用 `--edit`，互不替代。仅在明确要求全部记录时用 `all`。组织范围 `self_organization`、`self_subtree`、`self_descendants` 和个人范围 `initiated_by_self`、`assigned_to_self` 要从 `fields` 查目标字段。角色经多个组织生效时，不能把本部门解释为固定的单个部门。无法判断按哪个业务字段划分时再问。
- **看回执即可判断本次变化**。`changedPolicies` 列出实际修改的策略，空数组表示没有修改。`sources` 是所选受众的策略来源，列出关联角色 `audience`、全员标记 `domainWide`、执行范围 `scopes` 和编辑权 `edit`。角色方式会同时列出共享及全域来源。管理员固有接口权限见 `fixedAccess`。
- 各来源取并集。若仍有 `all`，增加或移除部门范围都不会收窄这项执行授权。只报告查到的授权范围，不能据此承诺实际业务一定能执行。用户只要求配置和判断授权时，无需另写请求、查全域成员或读取实际业务记录。只有核验具体成员或数据时才进一步查对应证据。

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
  ├── 接口权限策略（postType=1）：逐项授予管理操作，或开启全部管理操作通配（operation_id='*' / allManagementOperations=true）
  ├── 业务数据策略（postType=2）：sys_data_permission 行（dataType=1）/ 字段（dataType=2）权限，或开启全部业务数据通配（fullData=1，含未来新增类）
  └── 入口与对象策略（postType=3）：具体入口/对象授权，或配置通配（ENTRY:*、ENTRY:<appId>/* 及各类对象 <KIND>:*）
```

关键硬约束：

- **每域仅一棵组织树**：第一个单位为根，第二个 `parentId` 为空的单位会被拒绝；`unit/save` 忽略客户端传入的 `code` 并自动生成 `org-<uuid>`，不要拿 `code` 当业务主键。
- **角色**：域内唯一的 `roleName` 也用作流程步骤的 `roleCode`。普通业务角色用 `roleType=0`，保存时传 `roleDesc`。管理角色（`roleType=1`）拥有全部接口权限，不为单项需求授予管理角色。
- **集合替换**：角色成员、接口操作及每个提交的对象授权字段均按各自的完整集合替换。先读原集合，只增减本次指定项，保留其他授权。
- **所有来源取并集**：同一资源上增加窄规则不会收窄另一来源的全行授权；删除单位/岗位/授权存在引用保护，须先清子项、成员与授权。

## 准备与身份

授权引用当前业务模型（ontomap）的类名、属性名和行条件，不修改业务对象之间的关系。先通过元数据和有效权限入口查清事实，再落到现有规则；模型改名后核对引用，绝不为消除名称不匹配而扩大授权。

手动调用 HTTP 接口时按[连接与身份](references/api.md#连接与身份)连接，先调 `GET /user/getCur` 核对身份和域。平台内沿用本次运行的身份，不要求用户提供登录凭据。账号全局启停、删除与目录同步需要无域 `superAdmin`。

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

- **新建或保存定义**：在[接口权限策略](references/api.md#接口权限策略)里按操作 ID 配置。修改已有对象还要相应的对象编辑权。
- **对象协作编辑（双轨优先协作者）**：所有 11 类可保存对象（应用、面板、投影、基础组件、智能体、指标视图、读函数、写函数、动作、流程、任务触发）均支持**对象协作者**与**权限策略 `EDIT`** 双轨。**非必要的情况下，编辑权限不要通过权限策略进行授予**——多人协作或交接维护（含应用交接）应优先在对象详情「权限」页签或 `POST /platform/object-coauthors` 添加协作者（对象创建者保持不可修改，凡具备该类保存权且持有当前编辑权者均可增删协作者，无需策略管理权限）；应用专属面板/投影读时继承所属应用的创建者与协作者，引用外部面板不会赋予外部面板的编辑权。仅当存在跨对象的全局维护角色（例如需要编辑全部同类对象的管理员策略）等明确必要场景时，才在入口与对象策略中授予 `EDIT`。
- **三类策略通配开关与默认边界**：
  - **接口权限（`postType=1`）**：`/allManagementOperations: true` 保存为 `operation_id = '*'`，覆盖本域全部已登记及未来新增管理操作（不授予管理员身份、超管权或跨域权）；关闭时按最终精确列表保存，不暗中恢复旧项。
  - **业务数据（`postType=2`）**：`/fullData: true` 保存 `full_data = 1` 并清理旧明细行，覆盖本域全部及未来新增数据类的全行全列；关闭后可按类重新配置。
  - **入口与对象（`postType=3`）**：入口支持 `"*"`（全部应用入口，含未来新增）与 `"<appId>/*"`（该应用全部入口，含未来新增）；各类对象支持 `targetKey = "*"`（遵循该种类及目标策略既有档位限制，如「本域全员」仅允许使用、不可授查看或编辑；动作通配将「执行（全部数据）」与「编辑」独立开关）。未发布草稿始终仅创建者与协作者可见、内置产品不可经通配获得 `EDIT`，入口通配不绕过 `PANEL:USE`、动作执行或业务数据行列校验。
  - **新域默认规则**：域管理员（内置 `admin` 角色）默认拥有三类策略完整通配权限；普通用户（`user` 角色）与保留角色「本域全员」默认**不授予任何通配权限**。
- **目标存在性与类型校验**：保存或导入对象与入口授权时，服务端在写入边界校验新增或变更项须指向当前域内真实已登记目标且读写函数类型匹配（`READ_FUNCTION` / `WRITE_FUNCTION`），仅删除既有悬空项时放行。
- **业务数据策略（`postType=2`）**：行规则（`dataType=1`）与字段规则（`dataType=2`，`0` 不可见 / `1` 可见 / `2` 仅分组）的 `permission` 为 JSON 字符串，配置入口见 [API 参考](references/api.md#保存行列规则)。
- **进入页面、使用或编辑具体对象**：动作使用上方命令。其他对象和入口见[入口与对象策略](references/api.md#入口与对象策略)。需要操作页面时由平台按会话设置处理确认，收到 `awaiting_confirmation` 按 `ontoplato-page-operator` 处理。
- **用户属性行权限**：账号已有字段直接引用 `{{account.*}}`；额外业务值按域保存为用户属性数组（`POST /user/importPermissionAttributes`，仅提交变更键，`[]` 清空，不通过完整账号接口维护单个属性）。按参数目录原样使用单值/数组引用，不固化具体人名或值。缺值按比较未知处理（`or` 中其他成立分支仍有效，`and` 不成立，`not` 不因缺值放行）；名单字符串使用精确名单四分支写法，禁止用 `%姓名%` 误命中重前缀姓名。共享组织数据按覆盖成员各自绑定整条条件再合并，不混配不同人参数。对应关系已在本体类里（如员工类的工号 ↔ 企业微信账号）时，定义派生属性（`POST /user/savePermissionAttributeSource`）由平台按账号现读，不导入副本；同一属性名不能既派生又存储。

## 外部身份插件目录同步

仅当用户明确要求查看或触发已登记的身份/目录插件同步时，调用[目录插件同步接口](references/api.md#目录插件同步)（仅限无域 `superAdmin`）。目标域、定时策略、缺席撤域（`allowDomainMembershipRevoke`）与全局删号（`allowGlobalAccountDelete`）均由部署侧 `backend_data/identity-plugins.yaml` 固定，请求体不接受越权覆盖，严禁把普通导入请求扩大为一次目录同步。

触发正式同步的标准顺序：

1. 先查 `GET /platform/identity-plugins` 确认插件状态与策略；
2. **先运行只读预检** `POST /platform/identity-plugins/{pluginId}/directory/preview`，核对各域变更计数、`orgsWithoutRoleGrants` 提示、告警与 `skipped` 清单；
3. 用户已明确要求正式同步时，执行 `POST /platform/identity-plugins/{pluginId}/directory/sync`（并发执行返回 `409 SYNC_ALREADY_RUNNING`）。若预检发现超出请求范围的变更，先说明影响并澄清范围。
4. 如实报告各域状态（`SUCCESS` / `PARTIAL` / `FAILED`）与 `skipped` 明细，绝不把部分成功当全部成功，也不为跳过人员补宽权限。

目录同步唯一规则：锁定关系（`locked=1`）永远保留，受管范围（`managedScope.rootOrgPaths`）内未锁定关系跟随快照，范围外手工组织关系一律不动；目标域缺根组织按域报错回滚，不静默建根，也不自动清除本域直接角色。

## 核对与交付

随包命令以回执为准。手工调用接口时回读本次修改的授权和关联关系。涉及行列权限时，另查 `POST /user/getEffectivePermissions` 核对本人、组织共享、最终权限及来源（同时检查 `fullData` 与 `fullRowPermissions`）。

HTTP 非 2xx、`success: false` 或操作拒绝均为失败。停止依赖该结果的写入，说明已完成项和拒绝原因，不自行提权、换身份或扩大授权。凭据只交付文件位置，不输出明文密码或令牌。

### 看懂被拒并指路

平台各处的 403 拒绝都按返回的原因码和参数（如操作名、对象类型与动作）判断该找谁，其他技能遇到 403 也按此指路：

- **缺某个对象的编辑权**（`OBJECT_FORBIDDEN` 且动作为编辑），或**查看、编辑他人的私有草稿**（`PRIVATE_DRAFT`）：请该对象的作者或现有协作者把用户加为协作者；需要统一维护整类对象时才由本域管理员调整策略。
- **正式执行尚未发布的动作**（同样返回 `PRIVATE_DRAFT`）：未发布的动作不能在正式环境运行，加为协作者也不行。须由作者试跑通过并正式发布后再执行。
- **缺管理操作**（`MANAGEMENT_FORBIDDEN`，如某类定义的保存）、**应用入口**（`ENTRY_FORBIDDEN`）、**对象或应用使用权**（`OBJECT_FORBIDDEN` 的使用或查看、`PRODUCT_FORBIDDEN`）及**业务数据行列权限**：请本域管理员授权。当前用户本身能管权限时，可按本技能直接办理。
- 说清已完成的步骤、卡在哪一步、缺的具体权限名称和该找谁。返回里没写清的不猜；不说出原本因无权而看不到的资源名称、路径、成员身份或字段。权限不足不是平台缺陷，不转产品反馈。

**向用户汇报**：用日常用语简要说清这次给谁增加或收回了什么能力、适用范围和还缺什么。除非用户问技术细节，省去权限码、原因码、策略类型、内部表名与字段名（如 `sys_org_unit`、`postType`）、接口、内部编号和操作过程。只报告证据覆盖的范围。查了一份策略就只说这份策略的影响，成员也可能从别处获得权限。比如“已给门店员工策略加上查看商品目录的权限。这份策略还没分配给角色，所以这次没有人新增权限。”
