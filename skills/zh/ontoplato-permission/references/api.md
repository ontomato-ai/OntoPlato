# API 参考

本文件说明具备成员保护锁、组织共享相对范围、岗位删除连同自身授权等能力的接口契约；使用时核对目标部署的实际返回。所需实现包括：通用用户批量接口、组织授权清单、平等多组织成员关系，以及可读参数行条件。按任务核对相关接口：新组织快照含 `grantScopes`、成员含 `locked`，不再有 `primaryOrg/manual/synced`；新参数目录的 `account` 元素含 `reference/type`，旧版为字符串。返回形状或入口不符时报告版本差异，不转换成语义不同的旧写请求。所有路径经前端转发：`<envUrl>/api/data-query<下表路径>`；使用已授权的 OntoPlato 环境。

按需阅读：用户批量/Key看“通用用户与凭据接口”，树和归属看“组织结构与成员”，岗位和范围看“组织授权与岗位”，属性及 DSL 看后续同名段落。通用接口只执行明确命令；公司来源同步另见文末同名段落，不据此改变通用命令语义。

## 连接与身份

使用已授权的 OntoPlato 环境和域内管理身份，请求头为 `tk`。有现成有效 token 时直接复用；否则先向目标实例调用 `GET /sso/publicKey`（不需登录，网关亦透传 `GET /api/auth/publicKey`）取得本次部署的 X.509 SPKI Base64 公钥（位于 `data.publicKey`），再将 `loginCode`、`password` 分别以该公钥做 RSA 加密后提交 `POST /sso/doLogin`（并携带 `domainId`）。RSA 使用 PKCS#1 v1.5、UTF-8 输入和 Base64 输出，不能用 OAEP 或明文。每套部署在进程启动时生成独立 RSA-2048 密钥对；若提交时返回 `success:false` 且 `data:"AUTH_KEY_EXPIRED"`（说明服务端刚重启换钥），应重新调用 `GET /sso/publicKey` 刷新公钥后重试一次。

将 `data.publicKey` 包装为标准 PEM（`-----BEGIN PUBLIC KEY-----\n<publicKey>\n-----END PUBLIC KEY-----`）后，Node 的 `crypto.publicEncrypt({key, padding: crypto.constants.RSA_PKCS1_PADDING}, Buffer.from(value, "utf8")).toString("base64")` 可生成对应密文。只在内存使用凭据，不在命令输出或交付中打印密文、密码或 token。

登录成功的 `data.tk` 是后续令牌。`data.requiresDomainSelection=true` 时没有 token，按返回的 `data.domains` 选择本次目标域重新登录。用 `GET /user/getCur` 核对当前域。域内 API 以凭据中的域为准，不能靠请求体换域。全局查询、全局删除和账号启停必须使用无域 superAdmin 身份，不能把普通域管理员当成全局管理员。

请求体为 JSON。HTTP 非 2xx 或响应 `success:false` 均是失败；不要只凭 HTTP 200 判断成功。遇到 401/403 处理身份/权限，不自动升级管理员或反复重试。

## 读取

| 操作 | 方法与路径 | 请求体与结果 |
| --- | --- | --- |
| 当前身份 | GET `/user/getCur` | 无请求体 |
| 当前域成员 | POST `/user/getUserInfoPage` | `{"pageNum":1,"pageSize":50,"cdt":""}`；成员在 `data.data`，按 `data.totalPages` 继续分页 |
| 精确查全局账号 | POST `/user/findAccount` | `{"loginCode":"zhangsan"}`；返回 id/loginCode/userName 或空，不代表已加入当前域 |
| 超管查全局账号 | POST `/user/searchGlobalAccounts` | `{"keyword":"张","pageNum":1,"pageSize":50}`；分页元素含 id/loginCode/userName/enabled/domains，仅无域 superAdmin；分页结构见下文 |
| 可用参数目录 | GET `/user/getPermissionAttributeNames` | `data` 为 `{account:[参数],custom:[参数]}`，参数是 `{name, reference, type}`，见下节 |
| 数据字段元信息 | POST `/admin/getMetas` | `{}`；读取 `data.classDef` 中类及字段 |
| 策略列表 | POST `/post/getPostInfoPage` | 同分页格式；`postType=1` 管理操作策略、`postType=2` 业务数据策略、`postType=3` 入口与对象策略 |
| 一份策略资料 | POST `/post/getPostById` | `{"id":"策略ID"}` |
| 接口功能组目录 | GET `/platform/governance/policy-configuration/management-catalog` | 返回属主声明的功能组清单（`groupId`、本地化名称、支持档位 `levels`、含操作数与操作明细） |
| 策略接口功能组 | POST `/platform/governance/policy-configuration/management` | `{"policyId":"策略ID"}`；返回该 `postType=1` 策略已授予的 `{groupId, access}` 列表 |
| 替换策略接口功能组 | POST `/platform/governance/policy-configuration/management/replace` | `{"policyId":"策略ID","groups":[{"groupId":"members","access":"READ"}]}`；全量替换 |
| 策略行列规则 | POST `/platform/governance/policy-configuration/data` | `{"policyId":"策略ID"}`；`data` 为规则数组 |
| 策略对象授权 | POST `/platform/governance/policy-configuration/objects` | `{"policyId":"策略ID"}`；返回该 `postType=3` 策略的全部入口与对象授权 |
| 角色列表 | POST `/role/getRoleInfoPage` | 同分页格式 |
| 角色关联策略 | POST `/role/getRolePosts` | `{"id":"角色ID"}`；返回关系数组，读取 postId |
| 角色直接关联人员 | POST `/role/getRoleUsers` | `{"id":"角色ID"}`；返回关系数组，读取 userId |
| 组织关系 | GET `/organization/snapshot` | 含 units、memberships、positions、assignments、roleGrants、grantScopes；memberships 含 locked（1锁定、0未锁定）；assignments 不分来源；成员关系无主次 |
| 有效权限 | POST `/user/getEffectivePermissions` | `{"userId":"目标用户ID"}`；读取本人、组织汇总、最终数据权限及来源 |

上述分页查询均返回 `data: {pageNum,pageSize,totalRows,totalPages,data:[记录]}`。从 `data.data` 读取本页，遍历至 `data.totalPages`；全局账号的 keyword 是候选检索，仍按 id 或 loginCode 精确核对。

成员列表的 `cdt` 按姓名检索，不是精确登录名查询。按分页取得候选后，用 `id` 或 `loginCode` 精确核对；不能把第一条模糊匹配当作目标，也不能把查到全局账号当作已经加入本域。

## 通用用户与凭据接口

### 批量用户资料与加入域

`POST /user/importUserBatch` 的请求是非空数组，一条或多条使用同一通道：

```json
[
  {"loginCode":"zhangsan","userName":"张三","email":"zhangsan@corp.example"},
  {"loginCode":"lisi","notes":"本次明确更新的备注"}
]
```

`loginCode` 必填且不能空白，同批不能重复，按现有账号精确匹配。可选资料为 `userName/mobileNumber/email/imsAdress/notes`：已有账号的缺失或 null 字段保持，明确 `""` 清空可选资料；userName 提供时不能空白。新账号未提供 userName 时以 loginCode 显示。

不存在的账号被预建并作为普通成员加入当前域；已有账号复用，需要时加入当前域。新账号没有默认本地密码，已有账号的密码、角色、组织、任职、权限属性、管理员身份不改。禁用、已删除账号或内置系统账号等不允许通过此入口恢复/扩权。密码、角色、组织等不属于该 DTO 的字段由框架忽略，不产生修改，不能用成功响应推断这些字段已处理。

一批整体成功或失败，错误包含对应账号或输入位置。未出现的人不变，不推断离职。返回示例：

```json
{"success":true,"data":[
  {"loginCode":"zhangsan","userId":"u1","created":true,"joined":true},
  {"loginCode":"lisi","userId":"u2","created":false,"joined":false}
]}
```

created 表示新账号，joined 表示新加入当前域。相同输入重试不会复制账号或域成员；保存后按目标 ID 读取实际资料核对。

### 显式身份与成员操作

| 操作 | 方法与路径 | 请求体与边界 |
| --- | --- | --- |
| 已有账号加入当前域 | POST `/user/addMember` | `{"userId":"u1","roleIds":[]}`；本次明确加入，已是成员时报错；角色须属本域 |
| 移出当前域 | POST `/user/deleteByIds` | `["u1"]`；撤本域准入、组织、任职、属性与直接授权，保留全局账号和其他域；内置域管理员受保护 |
| 设置本地密码 | POST `/user/resetUserPasswdByAdmin` | `{"userId":"u1","newPasswd":"RSA密文"}`；沿用上文RSA协议，密码影响该账号各域登录 |
| 全局启停 | POST `/user/setGlobalUserEnabled` | `{"userId":"u1","enabled":false}`；enabled 必须显式 JSON 布尔，缺失/null/字符串/数字均失败；仅无域 superAdmin，内置账号不能停用 |
| 全局删除 | POST `/user/deleteGlobalByIds` | `["u1"]`；仅无域 superAdmin，沿用原全局删除保护，不是本域移出 |

停用保留组织关系、会话和 Key 哈希，但后续 token/Key 身份准入失败。重新启用后，仍有效且未撤销的原凭据可恢复。用 searchGlobalAccounts 按稳定ID核对 enabled，停用账号的实际域关系仍会返回。这只能核对账号状态和域成员关系。要核对具体组织及岗位关系是否保留，使用对应域合法凭据比较启停前后的 `/organization/snapshot`；无域查询不返回组织/岗位。吊销 Key 使用下节撤销接口；不要用资料导入隐式修改 enabled。

原 `/user/saveOrUpdate` 仍供完整成员表单保存/手工创建使用，会写完整资料与直接角色，创建需要加密密码。零散资料修改使用新批量入口，不以遗漏字段的完整表单覆盖无关状态。

### API Key

每个成员在每个域可有多个 Key，Key 以本人在该域的身份与权限执行（请求头 `X-API-Key`）。成员自己的 Key 由本人管理：

| 操作 | 方法与路径 | 请求体与说明 |
| --- | --- | --- |
| 列出自己在本域的 Key | GET `/user/apiKeys` | 返回 `id`、`name`、`createdAt`、`lastUsedAt`，不含明文 |
| 新建 | POST `/user/apiKeys/create` | `{"name":"脚本"}`；响应含 `apiKey` 明文，仅此一次 |
| 删除 | POST `/user/apiKeys/delete` | `{"id":"k1"}`；立即失效 |

新建、删除只接受交互登录，API Key 会话与智能体执行都会被拒绝；替他人取得 Key 只能由管理员批量签发，批量签发同样只接受管理员的交互登录（`tk`）。

管理员批量签发 `POST /user/issueApiKeyBatch`：

```json
{"userIds":["u1","u2"],"regenerate":false}
```

userIds 为非空且不重复的当前域有效成员 ID；签发出的 Key 由服务端按请求语言命名为“管理员签发”。regenerate 缺省/false 时只给没有任何 Key 的成员签发一个，已有者跳过；true 先吊销所列成员已有的全部 Key，再各签发一个新的。无效目标整批不写。并发默认签发不会相互覆盖。

```json
{"success":true,"data":[
  {"userId":"u1","loginCode":"zhangsan","issued":true,"apiKey":"本次返回的明文"},
  {"userId":"u2","loginCode":"lisi","issued":false,"apiKey":null}
]}
```

仅 issued=true 的结果含明文。直接将结果写入本地交付文件：有用户指定路径则使用，否则在非公开任务输出目录创建仅当前用户可读的文件并报告位置，不因文件名缺失阻塞签发；不要在控制台展开；服务器不保存可恢复明文。响应丢失时再次默认调用可能显示跳过，不能从哈希恢复，明确重签才得到新明文。

`POST /user/revokeApiKey` 接收 `{"userId":"u1"}`，吊销该成员在当前域的全部 Key，其他域不受影响。

## 组织结构与成员

`GET /organization/snapshot` 返回本域组织、成员、岗位、任职、角色授权和共享范围。组织/岗位 ID 从该快照取得；成员 userId 从用户接口取得。

| 操作 | 方法与路径 | 请求体 |
| --- | --- | --- |
| 新建/编辑组织 | POST `/organization/unit/save` | `{"id":null,"parentId":"0","name":"公司","description":"","sort":0}`；返回组织ID；编辑带原id，新建下级填真实父组织ID |
| 删除组织 | POST `/organization/unit/delete` | `{"id":"组织ID"}`；须先清理下级、岗位和授权引用；删除会清理全部成员关系，含锁定关系 |
| 加入组织 | POST `/organization/membership/save` | `{"userId":"u1","orgId":"sales"}`；新关系未锁定；重复加入保留锁与任职 |
| 移出组织 | POST `/organization/membership/remove` | `{"userId":"u1","orgId":"sales"}`；锁定或不存在时报错，否则同事务移出并解除该组织全部任职，返回 `data:true` |
| 锁定/解锁 | POST `/organization/membership/lock` | `{"userId":"u1","orgId":"sales","locked":true}`；locked 必填，true锁定、false解锁；缺失/null报错，关系须已存在；返回 `data:true` |

一个域一棵树，根 parentId 是字符串 `"0"`。改 parentId 表达明确移动，不能成环。组织关系平等，没有 primary 或 newPrimaryOrgId；新增组织不自动产生授权。独立接口调用之间没有隐式整轮同步事务，失败后须读回已有成功操作再决定下一步。

## 完整组织归属替换

`POST /organization/membership/replace` 接收已确定的完整组织清单，不读取或解释外部来源。使用当前域具备该接口权限的身份。

```json
[
  {"userId":"u1","orgIds":["north","sales"]},
  {"userId":"u2","orgIds":[]}
]
```

每项都是该用户在当前域的完整集合：仍列出的关系保留锁和任职，新增关系未锁定，未列出的关系移出并联动解除该组织的任职。省略任何锁定关系，整批拒绝。上例若u1的sales关系已锁定，仍列出它即可保留；u2只有在全部关系未锁定时才能被清空。

请求数组非空，userId不重复，orgIds必须提供且非null；用户须为本域有效成员、组织须属本域，ID不能空白。未列出的用户不受影响，一次请求一个事务，成功返回成员关系实际变化的用户数（上例最多为2，原集合相同计0）。多次独立请求没有整轮事务。

源数据缺席、读取失败或关系不完整不能用 `[]` 代替。新账号先用importUserBatch取得userId并加入域；此接口不安排任职、不建号、不推断离职。新锁仅通过lock接口设置，请求体中的其他字段不产生效果。

原 `/organization/sync/memberships/save` 已删除，无旧请求别名。服务启动刷新接口目录，非域管理员调用者需明确取得新接口权限。

## 组织授权与岗位

### 岗位任职

`POST /organization/position/state/save` 保存完整岗位状态，返回岗位ID：

```json
{"id":null,"orgId":"sales","name":"副总经理","description":"负责华东","assigneeIds":["u1"]}
```

编辑使用原 id、orgId，岗位不能直接改到另一组织。assigneeIds 是完整任职人集合，`[]` 清空任职；应从 snapshot 取初值并保留本次未要求修改的人。任职不分来源，不支持同步任职。

任职人必须已属于本组织，保存或撤销任职不改变成员关系或锁。成员关系仍有效则任职保留；移出组织时联动解除该组织全部任职。岗位不接收 roleIds 或 aggregatesSubtreeOrgRows。删除使用 `POST /organization/position/delete {"id":"岗位ID"}`：岗位自己的授权（角色与范围）在同一事务里一并删除；仍有任职人，或被其他授权的范围引用时拒绝删除。

### 接收对象与共享范围

每个接收对象只有一条授权，可能同时包含角色与共享数据。

| 接收对象 grantType | sourceId | 谁取得授权 |
| --- | --- | --- |
| organization | 组织ID | 该组织直属成员 |
| subtree | 组织ID | 该组织及其下级成员 |
| position | 岗位ID | 该岗位当前任职者 |

| 范围 scopeType | targetId | userId | 共享的组织来源 |
| --- | --- | --- | --- |
| organization | 组织ID | null | 该组织直属成员 |
| subtree | 组织ID | null | 该组织及下级成员 |
| position | 岗位ID | null | 任职人在该岗位所属组织获得的组织授权 |
| member | 组织ID | 成员ID | 该人在指定组织获得的组织授权 |
| self_descendants | null | null | 以接收人所在组织为基准，其下级组织的成员 |
| self_subtree | null | null | 基准组织及其下级的成员 |
| self_organization | null | null | 基准组织的直属成员 |

相对范围（self_*）的基准：organization/subtree 接收对象取每个被覆盖成员自己的成员组织，position 取岗位所属组织；一人属于多个组织时分别展开再取并集。targetId 和 userId 必须为 null，空字符串会被拒绝。新建根组织时，系统在同一事务里为该根创建一条预置授权：`{grantType:"subtree", sourceId:<根ID>}`，范围是 `self_descendants`，没有角色。这是普通授权，可以编辑或删除，删除后不会再补建。

范围可组合本域任意组织、岗位或指定成员，不改变接收者的组织归属。角色定义与所有引用须属本域。新增 member 范围要求当前成员关系存在；原授权已有但成员已离开的范围可原样保留，暂不生效，重入恢复。被停用或不再属于本域的覆盖主体不贡献共享行，其他有效主体继续计算。

### 新建、编辑与删除授权

`POST /organization/grant/save`，例如给总经理岗位共享整个销售部：

```json
{
  "original":null,
  "recipient":{"grantType":"position","sourceId":"gm"},
  "roleIds":[],
  "scopes":[{"scopeType":"subtree","targetId":"sales","userId":null}]
}
```

给副总岗位共享华东和另一个组织中的指定成员：

```json
{
  "original":null,
  "recipient":{"grantType":"position","sourceId":"deputy"},
  "roleIds":[],
  "scopes":[
    {"scopeType":"subtree","targetId":"east","userId":null},
    {"scopeType":"member","targetId":"presales","userId":"u2"}
  ]
}
```

original 为 null 表示新建，接收对象已有授权会拒绝。编辑填写原授权完整 `{grantType,sourceId}`，其余字段提供新状态；recipient 可以改为另一个尚无授权的本域对象，移除原授权与写入新授权在同一事务内完成。original 为 `{}`、缺类型/ID或不对应本域已有授权都会失败，不是通配选择。

roleIds、scopes 是**完整清单**且均必填，`[]` 明确清空对应部分，二者不能同时为空。先从 snapshot 的 roleGrants/grantScopes 按 grantType+sourceId 聚合原清单，再做本次增减，保留未要求改变的部分。删除整条用 `POST /organization/grant/delete`：

```json
{"grantType":"position","sourceId":"deputy"}
```

把“直属成员看全部”改成岗位分工时，应编辑那条共同授权的 recipient；不能保留宽授权却报告副总已被窄范围限制。角色赋给接收者本人，共享范围取覆盖人员真实的组织授权行，二者不是把经理角色套到下属参数。

已删除的 `/organization/subtree/roles/replace` 等 URI 不再使用。保留 URI 上已删除的主兼职、岗位角色/职责旧字段不被读取，框架可能忽略它们；不能根据 200 推断旧字段产生了作用。

## 批量导入用户属性数组

`POST /user/importPermissionAttributes` 接受 JSON 数组；一次请求直接保存，不需要第二次提交。使用具备该接口权限的域内管理身份。服务启动时自动刷新 API 目录；域管理员角色拥有已启用的新接口，其他调用身份需要在其管理策略中明确授予该接口，不能通过更换为管理员凭据绕过既定授权范围。

```json
[
  {"userId":"u1","attributes":{"负责区域":["华东","华南"]}},
  {"userId":"u2","attributes":{"工号":["E002"],"负责区域":[]}}
]
```

响应 `data` 为更新用户数，示例成功为 `2`。只操作当前身份绑定的域，不允许请求体指定其他域。

- 每个 userId 必须是已有本域成员，同一请求不得重复。attributes 是非空对象，值为字符串数组；单值也是数组。
- 只替换请求提供的属性键；未提供键保留，`[]` 清空对应键。不会删除名单之外人员的属性。
- 属性名去首尾空白，不能空白或重复，`id/name` 保持既有保留规则。值去首尾空白、空值和重复值。
- 一次请求整体成功或失败。接口不修改账号资料、密码、角色、组织，不自动建号或入域。
- 页面手工编辑仍保存同一份本域属性，导入和手工写入共用持久化边界。成功后读取成员列表核对实际值。

不要再用 `/user/saveOrUpdate` 承担 Skill 的批量属性维护：它同时保存完整资料和直接角色，遗漏字段可能清空无关数据。页面原成员编辑继续使用该完整保存接口，但 Skill 的属性任务只用专用导入入口。

## 从本体类派生用户属性

值已经在本体某个类里（例如员工类同时有“工号”和“企业微信账号”）时，不导入属性副本，而是定义派生属性：判断权限时按当前账号从这个类里读出值。只操作当前身份绑定的域。

- `GET /user/getPermissionAttributeSources`：列出本域定义（与参数目录同一查看权限）。
- `POST /user/savePermissionAttributeSource`：新建，或替换同名定义。需要“定义派生的成员权限属性”管理操作，且调用者必须是域管理员或持有全数据权限：定义会以全数据读取来源类，权限更窄的人不能借它读出自己看不到的字段。
- `POST /user/deletePermissionAttributeSource`，请求体 `{"attrName":"工号"}`：删除定义，权限同上。
- 权限管理的“用户属性”页面维护的是同一份定义、同一套校验；被拒时的原因按请求的界面语言给出，页面把它显示在对应字段下。

```json
{"attrName":"工号","className":"员工","matchField":"企业微信账号","accountField":"loginCode","valueField":"工号","match":"ignoreCase"}
```

含义：成员的“工号”取员工类中“企业微信账号”与该成员登录名忽略大小写后相等的全部记录的“工号”；多条记录都算，作为数组。

- `accountField` 只能是唯一标识账号的 `loginCode` 或 `id`：姓名、邮箱等可能重复，会让一个人拿到另一个人的值；`matchField`、`valueField` 必须是该类已有的 varchar/text 字段，保存时校验。
- 同一属性名只有一种来源：本域还有成员存着同名属性时拒绝定义，先用导入接口对这些成员传 `[]` 清空；定义后，导入、页面编辑和身份插件目录同步写同名属性都会被拒绝。
- 条件照旧写 `{{principal.工号}}`。值在判断权限时读取，来源类的记录改了，下一次请求就按新值生效，不需要同步。
- 读来源类不受当前用户自己的数据权限限制；读到的值只代入条件，不返回给用户。
- `match` 是匹配方式：`exact`（区分大小写，省略时默认）或 `ignoreCase`（两边转小写后比较，不改存储的值；只差大小写的多条记录都算）。企业微信插件默认把登录名转成小写，来源类里的企微账号常保留原大小写，这时选 `ignoreCase`。`ignoreCase` 要读取来源类的全部记录再比较（一次权限计算里每个派生属性只读一次），记录数超过单次读取上限时报错，报错写明是哪个属性、哪个类；这时改用 `exact`，或把来源字段统一存成小写后用 `exact`。
- 来源类读不出（数据源故障、类或字段已删、匹配记录超过单次读取上限）时，引用它的查询报错，不当作缺值。
- 成员页“角色与组织”只读显示派生属性的来源；查看者对来源字段有列权限时才同时显示值。页面上不能修改。

## 用户参数目录

```json
{
  "account": [
    {"name":"id","reference":"{{account.id}}","type":"string"},
    {"name":"loginCode","reference":"{{account.loginCode}}","type":"string"},
    {"name":"userName","reference":"{{account.userName}}","type":"string"}
  ],
  "custom": [
    {"name":"负责区域","reference":"{{principal.负责区域}}","type":"array"}
  ],
  "derived": [
    {"name":"工号","reference":"{{principal.工号}}","type":"array",
     "source":{"attrName":"工号","className":"员工","matchField":"企业微信账号","accountField":"loginCode","valueField":"工号","match":"ignoreCase"}}
  ]
}
```

`account` 固定为 `id/loginCode/userName/mobileNumber/email/imsAdress/notes` 七个账号字段（示例只列前三个），`type:"string"`，取主体账号的全局资料，去首尾空白，空白视为缺值。`custom` 是当前域已有成员保存过的自定义属性，`type:"array"`，取主体在规则所在域的属性值数组，空数组视为缺值；没有人保存过的属性名不会出现在目录里，但仍可写入条件，届时按缺值处理。`derived` 是本域定义的派生属性，引用写法与 `custom` 相同，`source` 说明从哪个类的哪个字段读出。`reference` 已对 `{`、`}`、`\` 转义，原样写入条件，不要自己拼。

两种来源独立，自定义 `email` 不会被账号的 email 覆盖。`principal` 的 `id`、`name`（不分大小写）保留不可用，应引用 `{{account.id}}`、`{{account.userName}}`。

## 保存行列规则

如果需要新建策略，`POST /post/saveOrUpdate` 使用 `{"id":null,"postName":"本次数据策略名","postType":2,"postDesc":"用途","parentId":"0","sort":0}`，取响应 `data` 为策略 ID。先查是否已有本次目标，失败后先读回避免重复创建；更新现有资料时保留其他字段。

`POST /platform/governance/policy-configuration/data/save` 保存一个“策略 + 资源 + 权限维度”。先取该策略已有记录，更新时带对应记录 id，保持其他资源及维度不变。`permission` 是 JSON **字符串**，由 JSON 序列化生成，不能手拼转义。

行规则请求（`permission` 为下文条件序列化后的字符串）：

```json
{
  "postId": "策略ID",
  "className": "资源类名",
  "dataType": 1,
  "permission": "{\"operator\":\"logic\",\"or\":[{\"field\":\"owner\",\"operator\":\"=\",\"value\":\"{{account.userName}}\"},{\"operator\":\"logic\",\"and\":[{\"field\":\"region\",\"operator\":\"in\",\"value\":\"{{principal.负责区域}}\"},{\"operator\":\"logic\",\"or\":[{\"field\":\"supporters\",\"operator\":\"=\",\"value\":\"{{account.userName}}\"},{\"field\":\"supporters\",\"operator\":\"like\",\"value\":\"{{account.userName}}、%\"},{\"field\":\"supporters\",\"operator\":\"like\",\"value\":\"%、{{account.userName}}、%\"},{\"field\":\"supporters\",\"operator\":\"like\",\"value\":\"%、{{account.userName}}\"}]}]}]}"
}
```

即条件（负责人 owner 存姓名；支持售前 supporters 存以顿号分隔、无空格的姓名名单，如 `张三、李四`）：本人负责的全部记录，加上负责区域内、名单中有本人的记录：

```json
{"operator":"logic","or":[
  {"field":"owner","operator":"=","value":"{{account.userName}}"},
  {"operator":"logic","and":[
    {"field":"region","operator":"in","value":"{{principal.负责区域}}"},
    {"operator":"logic","or":[
      {"field":"supporters","operator":"=","value":"{{account.userName}}"},
      {"field":"supporters","operator":"like","value":"{{account.userName}}、%"},
      {"field":"supporters","operator":"like","value":"%、{{account.userName}}、%"},
      {"field":"supporters","operator":"like","value":"%、{{account.userName}}"}]}]}]}
```

名单的四个分支对应“只有一人、排第一、在中间、排最后”，因此只命中完整姓名；`"%{{account.userName}}%"` 是包含匹配，会让张三命中只列了张三丰的记录，不能用于名单授权。分隔符不同则按实际数据替换。

条件结构沿用普通 DSL：顶层 `operator:"logic"`；逻辑节点恰好有 and、or、not 之一且非空，not 只能包一个条件；比较节点为 `field`、`operator`、`value`，运算符为 `=`、`!=`、`>`、`>=`、`<`、`<=`、`between`、`like`、`in`、`is`、`is not`。参数写在字符串值里：

| 位置 | 账号参数（string） | 自定义属性（array） |
| --- | --- | --- |
| 整个值：`"value":"{{…}}"` | 用于 `=`、`!=`、like、比较等；用于 `in`/`between` 须写成列表 | 只能用于 `in`，保留为数组 |
| 拼在文本里：`"%{{…}}%"` | 可以，可拼多个参数 | 拒绝 |
| 列表元素：`["华东","{{…}}"]` | 可以，与固定值混写 | 拒绝 |

- 引用参数的字段必须存在且为 varchar/text；不需要字段打标。
- 未转义的 `{{` 必须是合法引用。字面字符：`{`、`}`、`\` 前加 `\`，如字面 `{{` 写 `\{{`，JSON 字符串里为 `"\\{{"`；其他 `\` 原样保留。
- 主体的值按原文作为数据代入，不再解析其中的 `{{`、引号或运算符。like 文本中，代入值里的 `%`、`_` 和转义字符只匹配字符本身，模板里自己写的 `%`、`_` 才是通配符。
- like 条件可以带普通 DSL 的 `"escape"`：恰好一个字符，转义字符后的下一个字符按字面匹配，与 SQL 的 `LIKE … ESCAPE` 相同。固定条件写了它就按它执行；引用参数的 like 不写时，后端使用 `"escape":"\\"`（`\` 转义后一个字符，字面 `%` 写 `\%`），写了就用所写字符转义代入值。转义后的条件在有效权限的 rowPermissions 中可见。`escape` 不是一个字符、不在 like 上或值不是文本，保存时报错；在参数前或末尾落单的转义字符也报错。
- M3 数据源无法确认支持转义：只有在条件里没有字面 `%`、`_`、`\` 时才去掉转义执行，否则该查询报错（“cannot match a literal %, _ or \”），不会放大范围。没有 `escape` 的固定 like 和 `in` 等条件不受影响。
- 缺值的比较结果是“未知”（与 SQL 中和 NULL 比较相同），既不算成立也不算不成立：or 中别的部分成立即给行，and 不会成立，not 包住未知仍是未知、不放行。列表 `in ["华东","{{account.notes}}"]` 在 notes 缺值时，华东的行成立、其他行为未知；外面再包 not 不给任何行，不等于 `not in ["华东"]`。空值不会代成空字符串或 `%%`。
- not 由各数据源原生执行：关系型数据库中字段本身为 NULL 的行在 not 下仍是未知、不返回；Elasticsearch 的 not 与 `!=` 一样按 must_not 执行，字段不存在的文档会被返回。这只关乎数据里字段缺失；用户参数缺值仍按上条处理，不会因此放行。
- 保存失败的 `message` 指出位置、字段、参数和原因，例如把上例区域条件写成 `=` 时：`Row condition or[1].and[0] (field region): {{principal.负责区域}} is an array and can only be the whole value of an in condition, not =`。按提示修改，不改运算或删条件凑通过。
- 旧对象写法 `{"source":…,"attribute":…}` 会被拒绝；存量规则由升级一次转换，新写入一律用占位符。4.0 条件上的 `escape` 键当时不起作用，升级时被删除以保持原匹配范围；读回升级前就存在的规则时看不到它属于正常结果，不要补回。升级后写入的 `escape` 正常保存和执行。

规则中只保存参数引用，**不要把张三的具体数组固化到共享规则中**。

列规则使用同一入口、`dataType:2`，`permission` 为如 `{"region":1,"amount":1}` 的 JSON 字符串。字段级别 0=不可见、1=可见、2=仅分组。按用户要求配置，保留未要求改变的字段；仅列授权、无行规则可能形成全行来源。

字段打标前置条件及 `/admin/setClassAttrPermissionField` 已从本次契约移除；只要字段存在、类型和规则结构有效即可配置。不要删除行条件以绕过真实校验错误。

保存后重新调用策略规则读取接口核对。现有前端的“保存全部配置”也分次保存行列，失败不代表先前成功项回滚。

## 将策略授予用户或组织

需要新建普通角色时，`POST /role/saveOrUpdate` 请求为 `{"id":null,"roleName":"本次角色名","roleType":0,"roleDesc":"用途"}`，响应 `data` 为角色 ID；roleDesc 不能省成 null。先读取现有角色防止重复新建。这个数据角色不自动提供菜单/API，也不要为补功能直接授予管理员角色。

下列都是**替换整组关联**，先读完整原集合，加入或移除本次指定 ID，保留其余内容：

| 操作 | 方法与路径 | 请求体 |
| --- | --- | --- |
| 角色关联策略 | POST `/role/addRolePostRlt` | `{"roleId":"角色ID","postIds":["保留的策略ID","目标策略ID"]}` |
| 角色直接授予人员 | POST `/role/addRoleUserRlt` | `{"roleId":"角色ID","userIds":["保留的用户ID","目标用户ID"]}` |

组织共用及岗位授予统一使用上文 grant/save。读取 roleGrants 时同时按 grantType 与 sourceId 匹配，不能混用“仅直属”和“含下级”，也不能漏掉同一对象的 grantScopes。只修改一个属性或行条件时，不默认创建账号、组织、岗位或新增授权。

### 其他现有角色与策略操作

| 操作 | 方法与路径 | 请求体/结果 |
| --- | --- | --- |
| 删除角色 | POST `/role/deleteById` | `{"id":"角色ID"}`；先解除角色关联，沿用服务端删除保护 |
| 删除策略 | POST `/post/deleteById` | `{"id":"策略ID"}`；不等于删除组织岗位 |
| 删除一条行/列配置 | POST `/platform/governance/policy-configuration/data/delete` | `{"id":"配置记录ID"}`，先读取定位，不能用资源名代替记录ID |

权限策略分三类（`PolicyTypes`）：接口权限策略用 `postType=1`（按属主声明的功能组授予显式最高档 `READ` 或 `CHANGE`，混合组授 `CHANGE` 同时满足 `READ`），业务数据策略用 `postType=2`（配置域内对象类的行/字段权限，`fullData=1` 表示全部业务数据权限），入口与对象策略用 `postType=3`（授予具体入口及入口带出的面板、投影、组件、智能体、动作与指标）。读取原完整集合后只增减本次明确项目；不要为配置组织范围自动给调用者全部接口或管理员角色。多次策略/规则请求不构成一次整体事务，失败后读回实际状态。

## 结果核对

`getEffectivePermissions` 的 `subjectDataPermission` 为本人来源，`managedOrganizationDataPermission` 为共享的组织数据行，`effectiveDataPermission` 为最终结果。`organizationRoleGrants` 列出角色来源，`organizationPaths/positionPaths/memberAccounts` 提供显示名称。

`organizationShares` 每项的结构是 `{share, organizationIds, coveredUsers, roles:[{roleId, roleName, contributors, rows}]}`：

- `share`：接收对象和范围。相对范围按访问者的每个基准组织各出一项，基准放在 `share.targetId`。
- `organizationIds`、`coveredUsers`：范围实际覆盖的组织和当前人数。
- `roles`：范围内的人获得的组织来源角色，以及每个角色带来的行条件和全行。

`managedOrganizationDataPermission` 就是所有 `rows` 的并集。旧的 managerOrgIds 和 positionNames 已移除。

rowPermissions 中是已代入值的条件。共享组织数据里，每个有效覆盖成员各自代入后用 or 合并；但整条规则只有一个引用、并且只是一个 `=`/`in` 比较时，各成员的值去重合并成一个 `in`。Oracle 适配器会把超过 1000 个值的 `in` 拆成多段再用 or 连接。条件被改写为"结果为真"时的等价形式，所以缺值参数不会以空值出现：or 中只剩可能成立的部分，不可能为真时为 `field is null and field is not null`。核对时同时检查 `fullData`、`fullRowPermissions` 和实际 rowPermissions，避免把被全行来源覆盖的窄规则误报为限制成功。

能取得目标普通成员的合法凭据时，可经该成员实际使用的查询入口验证。使用问数接口时是 `POST /abcHarness`、请求 `{"question":"本次验证问题"}`，响应是 SSE，须读完事件并核对数据结果，不能只看连接 200。管理员的配置 token 不能冒充目标成员的查询 token。无该成员凭据时明确标注只验证了配置和后端权限视图。


## 管理入口与对象策略（`postType=3`）

入口与对象策略（`postType=3`）控制角色能访问的页面入口，以及对 `ACTION`、`WORKFLOW`、`AGENT`、`METRIC`、`APPLICATION`、`PANEL`、`PROJECTION`、`COMPONENT`、`READ_FUNCTION`、`WRITE_FUNCTION`、`TRIGGER` 等对象的创建（`CREATE`）、查看（`VIEW`）、使用（`USE`）、编辑（`EDIT`）和执行（`EXECUTE`）权限。

**核心边界（重要）：**

- 入口与对象授权的变更属于须人工确认的写操作，**不提供面向外部命令行或域管理员直调的数据引擎写接口**（数据引擎侧 `/authorization/policies/{entry-roots,entries:grant,entries:revoke,access:inspect}` 为工作台内部服务接口，外部凭域管理员 `tk` 直调会返回 `403 Workbench service authorization is required`）。
- 维护 `postType=3` 策略内对象与入口授权的唯一正式路径：
  1. **治理页人工操作或平台内页面操作**：打开 `/permissions/policies`（权限管理 → 权限策略；策略详情页为 `/permissions/policies/detail?selected=<policyId>`），选择目标 `postType=3` 策略，通过策略详情页已登记的页面操作授予/撤销入口及对象权限（平台内对话场景配合 `ontoplato-page-operator` 填表并交用户确认提交）。
  2. **产品对象自身授权接口（仅限应用 / 面板 / 投影，基址 `<workbenchUrl>/api`）**：
     - 查询产品对象当前授权：`GET /api/product-{applications|panels|projections}/{id}/grants`
     - 修改单个策略对产品对象的授权：`POST /api/product-{applications|panels|projections}/{id}/grants`，请求体为 `{"policyId":"<policyId>","verb":"USE"|"EDIT","remove":false|true}`（`remove` 为必填布尔字段：`false` 授予、`true` 撤销，省略会返回 HTTP `400`）
     - 切换产品对象的域内共享授权：`POST /api/product-{applications|panels|projections}/{id}/domain-grant`（`{"shared": true|false}`）
- **可经数据引擎 API 直接完成的配套操作**：
  1. **创建或复用 `postType=3` 策略并绑定角色**：
     - 新建策略调用 `POST /post/saveOrUpdate`：`{"id":null,"postName":"对象能力策略","postType":3,"fullData":0,"postDesc":"用途","parentId":"0","sort":0}`，取响应 `data` 为 `policyId`。
     - 先查 `POST /role/getRolePosts`（`{"id":"<roleId>"}`），再把原 `postId` 列表与新 `policyId` 合并后调用 `POST /role/addRolePostRlt`（replace 语义）。
  2. **只读核对策略已有对象授权**：调用 `POST /platform/governance/policy-configuration/objects`，请求 `{"policyId":"<policyId>"}`，查看当前绑定到该策略的对象授权明细。
- **在 `/permissions/policies` 页面配置时的对象授权规则**：
  - 授予对象类型的创建权（`CREATE`，如 `ACTION`、`WORKFLOW`、`AGENT`）作用于对象类型本身，不绑定具体实例 ID 与数据范围；
  - 授予已发布 `ACTION` 的执行权（`EXECUTE`）须选择已处于 `PUBLISHED` 状态的动作并指定执行范围（全量 `all`，或按组织/本人收窄为 `self_organization` / `self_subtree` / `self_descendants` / `initiated_by_self` / `assigned_to_self`）。动作只有被授执行权后，才会进入应用构建 `panel type` / type-table 并允许普通角色或 `ObjectForm` 执行。

## 目录插件同步

适用已安装并登记身份/目录同步 JAR 插件（`backend_data/identity-plugins/<id>/` 与 `backend_data/identity-plugins.yaml`）的 OntoPlato 环境。数据源连接、映射规则与外部协议均封装在插件 JAR 与部署配置内，Agent 无需提交外部凭据或维护字段映射。

所有接口仅限无域 `superAdmin` 调用，响应均不回显任何插件现场参数或外部密钥：

- `GET /platform/identity-plugins`：查询已安装或已登记插件清单、启动加载状态（`READY`/`DISABLED`/`UNCONFIGURED`/`INCOMPATIBLE`/`FAILED`/`MISSING`）、授权能力、生效能力、策略摘要与最近一次同步记录。
- `POST /platform/identity-plugins/{pluginId}/directory/preview`：只读预检同步计划（拉取只读快照并按统一规则计算各域变更计划，**零本地写入**）。
- `POST /platform/identity-plugins/{pluginId}/directory/sync`：执行目录同步（同一插件并发执行返回 HTTP `409 SYNC_ALREADY_RUNNING`）。
- `GET /platform/identity-plugins/{pluginId}/directory/runs?limit=20`：查询该插件最近的预检与同步运行台账。

目标域（`directoryPolicy.targetDomainIds`）、定时策略（`cron`）、缺席撤域（`allowDomainMembershipRevoke`）与全局删号（`allowGlobalAccountDelete`）均由部署侧配置固定，不接受请求体覆盖。只有用户明确要求运行目录同步时才调用，且正式同步前应先运行 `preview` 核对变更计数、`orgsWithoutRoleGrants` 非阻断提示、告警与 `skipped` 清单。

响应示例（合成数据）：

```json
{"success":true,"code":200,"message":null,"data":{"runId":"run-...","pluginId":"corp-directory","mode":"PREVIEW","status":"SUCCESS","snapshotId":"snap-...","startedAt":"2026-12-01T10:00:00Z","finishedAt":"2026-12-01T10:00:01Z","domains":[{"domainId":"A","status":"SUCCESS","organizationsCreated":2,"accountsCreated":1,"accountsJoined":1,"membershipsChanged":3,"attributesChanged":0,"domainMembershipsRevoked":0,"orgsWithoutRoleGrants":[["新部门"]],"warnings":[],"skipped":[],"error":null}],"globalAccountsDeleted":0,"warnings":[],"skipped":[],"errorCode":null,"errorMessage":null}}
```

规则要点：
- **唯一锁定与受管范围规则**：受管范围由快照 `managedScope.rootOrgPaths` 定义（`[[]]` 表示整棵域组织树，具体路径数组表示受管子树）；锁定关系（`locked=1`）永远保留，范围内未锁定关系跟快照走，范围外手工组织关系一律不动。
- **按域事务与缺根护栏**：每个目标域在独立事务中执行；目标域缺少根组织或同级组织重名时该域报错回滚（`domains[].status="FAILED"`），其他域照常执行（整体 `status="PARTIAL"`）。上游拉取失败（`502`）或快照校验失败（`422`）立即中止且本地零改动。
- **缺席撤域边界**：仅当快照声明 `absencePolicy="revoke_domain"` 且平台 `allowDomainMembershipRevoke=true` 时生效；缺席成员若在范围外仍有手工组织关系，只移除范围内未锁定关系并清空受管属性、保留域资格；若范围内有锁定关系则同样保留域资格与锁定关系；仅当范围内无锁定且范围外无组织关系时才移出本域。
- **角色授权边界**：同步不授予、也不清除本域直接角色；对尚无直接或祖先 `subtree` 角色授权覆盖的目标组织，在 `orgsWithoutRoleGrants` 输出非阻断提示，由域管理员按需补充组织授权。
