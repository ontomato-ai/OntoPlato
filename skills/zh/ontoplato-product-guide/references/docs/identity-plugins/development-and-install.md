# 身份插件开发与安装

需要为 OntoPlato 接入外部账密认证（如 LDAP）、外部单点跳转登录（如 CAS、OIDC、OAuth2、企业微信）或组织与花名册目录同步，或为客户开发、构建自定义身份插件时，读本页。

## 身份插件是什么

OntoPlato 自带本地账号登录。需要对接客户现有的身份源或组织花名册时，可通过**身份插件**扩展以下三种能力中的一种或多种，无需修改产品源码，也无需单独运行插件容器：

- **账密认证（`password`）**：用户在 OntoPlato 登录页输入账号密码，本地验密未通过且账号不是内置管理员时，交由外部身份源验证。
- **跳转登录（`redirect`）**：用户点击登录页按钮或从外部门户直达平台入口，跳转到外部认证系统完成登录后回到平台。
- **目录同步（`directory`）**：定时或由超级管理员手动从外部系统读取组织架构、成员与属性快照，由平台统一预检和对账落地。

身份插件以 **Java JAR** 形式安装在部署目录中，由数据引擎（`data-engine`）启动时通过标准 Java SPI 加载，并与数据适配器插件共用一套目录扫描、接口版本校验和独立类加载器机制。

两个官方身份插件——标准 LDAP（`ontoplato:identity-plugin:standard-ldap`）与通用企业微信自建应用（`ontoplato:identity-plugin:wecom`，支持 Web 登录、企业微信内置 WebView 免登与部门/成员全量同步）——均已内置 `identity-plugins.example.yaml` 占位配置模板，由官方发布者 `ontoplato` 正式发布在公开插件市场；普通安装直接通过 **超管控制台 → 市场** 取件安装，无需自行编译。公开插件仓 [`ontomato-ai/ontoplato-plugins`](https://github.com/ontomato-ai/ontoplato-plugins) 保留为官方插件源码仓与开发自定义身份插件的参考示例。

---

## 安装与运行

> **安装 JAR 等同于允许它以数据引擎进程的权限运行。**
>
> 类加载器用于隔离插件依赖，部署方应只安装来自可信来源的插件产物。

### 1. 从市场安装与卸载

对于已运行的 5.0 实例，推荐由无域 `superAdmin` 在 **超管控制台 → 市场** 浏览公开市场来源（官方发布者 `ontoplato`，已正式发布 `standard-ldap` 与 `wecom` 等）及站点配置的私有来源直接在线安装，或先按目标平台版本下载离线包/离线组合包 ZIP 再在离线现场通过 **从文件安装** 上传，不用手工放目录；市场包怎样制作见[制作与提交市场包](../capabilities/market-packages.md)。市场只管插件目录，`identity-plugins.yaml` 和 `.env` 仍按第 3 节手工维护，每一步都要重启 `data-engine` 才生效，所以从安装到卸载共要重启（或重建）`data-engine` 三次：安装登记后、停用后、卸载后。

**安装**：

1. 安装后插件文件写入 `backend_data/identity-plugins/<插件 ID>/`，目录里还有一份 `ontoplato-market.json`，即市场包的统一清单。市场凭这份文件把该目录识别为已安装的市场包，不要删除或修改它。
2. 把页面给出的登记示例（官方包已内置 `identity-plugins.example.yaml`）按现场改好，加进 `backend_data/identity-plugins.yaml`。示例中的 `${大写变量名}` 在部署目录 `.env` 中设值，不要把值直接写进 `identity-plugins.yaml`。`data-engine` 启动时先展开整个登记文件，任一引用的变量未设置或为空时 `data-engine` 无法启动；只为试装、还没有真实凭据时，在 `.env` 中给这些变量填 `change-me` 一类的占位值，登录、同步等实际效果换上真实凭据后再验证。
3. 改了 `.env` 时执行 `docker compose up -d --force-recreate data-engine`，只改了登记文件时执行 `docker compose restart data-engine`，然后在身份插件页确认状态。

**卸载**：在 **超管控制台 → 市场 → 已安装** 卸载。卸载前平台同时检查正在运行的 `data-engine` 和磁盘上当前的 `identity-plugins.yaml`：插件在运行中已加载并启用，或登记文件中它的登记段仍为启用（不写 `enabled` 按启用算），都会拒绝卸载并提示先停用。

1. 在 `identity-plugins.yaml` 中把该插件的登记段改为 `enabled: false`，或删除整段登记。保留的登记段里引用的 `${变量}` 仍要在 `.env` 中有值。
2. 执行 `docker compose restart data-engine`，身份插件页显示该插件为 `DISABLED`（改为 `enabled: false`）或 `UNCONFIGURED`（删除了登记段）。
3. 回到市场卸载。卸载只删除 `backend_data/identity-plugins/<插件 ID>/`，不改 `identity-plugins.yaml` 和 `.env`。
4. 再执行一次 `docker compose restart data-engine` 卸下插件。保留了 `enabled: false` 登记段的，重启后插件显示为 `MISSING`，不再需要时把这一段和 `.env` 中只供它用的变量一起删掉。

### 2. 启动前离线目录放置与手工放置

数据引擎（`data-engine`）启动时自动扫描工作目录下的 `identity-plugins/`（对应部署目录的 `backend_data/identity-plugins/`，容器内挂载为 `/deploy/identity-plugins/`）。

**每个插件独占一个子目录，子目录名就是插件 ID**（须符合 `[a-z0-9][a-z0-9-]{1,62}`，即 2～63 位小写字母、数字或连字符，以字母或数字开头）。把插件主 JAR 和它自带的私有第三方依赖 JAR 一起放在这个子目录里：

```text
backend_data/
├── identity-plugins/
│   └── <plugin-id>/
│       ├── ontoplato-market.json  # 市场包统一清单（市场安装或预置市场原制品时保留）
│       ├── <plugin>.jar           # 插件主 JAR（含 SPI 声明与接口版本清单头）
│       └── <dependency>.jar       # 有独立运行依赖时放在同一子目录
└── identity-plugins.yaml          # 站点统一的身份插件登记清单
```

- **启动前离线目录放置（全新离线部署启动前或跨代离线迁移前）**：需要在 `data-engine` 首次启动前就绪时，可直接将从市场下载的对应原制品 ZIP 解压至 `<部署目录>/backend_data/identity-plugins/<插件ID>/`，**保留包内的 `ontoplato-market.json` 及全部 JAR 文件**（包内附带的 `identity-plugins.example.yaml` 可直接作为登记参考），再按第 3 节配好 `backend_data/identity-plugins.yaml` 与 `.env` 后启动或重建 `data-engine`。启动后服务自动加载，并在 **超管控制台 → 市场** 凭磁盘目录中的 `ontoplato-market.json` 自动识别，无需额外纳管步骤。
- 升级或更换未通过市场管理的自研插件版本时，**整目录替换** `<plugin-id>/`；无 `ontoplato-market.json` 的手工目录照常运行，不会纳入市场受管列表。
- 直接散落在 `backend_data/identity-plugins/` 根目录下的 JAR 会被忽略并记录告警日志。
- 每个插件子目录只能声明一个 `IdentityPlugin` 实现类。

### 3. 配置登记清单与 `.env`

1. 参考插件包内置的 `identity-plugins.example.yaml`（市场安装后可在页面直接复制）或仓库模板 `deploy/identity-plugins.example.yaml`，创建或更新部署目录的 `backend_data/identity-plugins.yaml`，按现场填写各插件配置。
2. 在部署目录的 `.env` 中启用清单路径，并填入清单通过 `${ENV_VAR}` 引用的凭据变量：

```dotenv
ONTOMATO_IDENTITY_PLUGINS_CONFIG=/deploy/identity-plugins.yaml
LDAP_BIND_PASSWORD=change-me
```

- 凭据填写在部署目录 `.env`，插件清单通过 `${ENV_VAR}` 引用。后端容器由 Compose 的 `env_file: .env` 读取这些变量。
- 仅安装、替换 JAR 或修改 `backend_data/identity-plugins.yaml` 时，重启数据引擎即可生效：

```bash
docker compose restart data-engine
```

- **新增或修改 `.env` 中的环境变量（包括凭据）后，必须重建 `data-engine` 容器**，使新变量注入容器进程（`docker compose restart` 不会重新读取 `.env`）：

```bash
docker compose up -d --force-recreate data-engine
```

### 4. 核对加载状态

启动完成后，查看 `data-engine` 启动日志，或使用 `superAdmin` 登录打开 **超管控制台 → 身份插件**。页面只展示加载状态、JAR 文件名、声明/期望接口版本、生效能力、平台策略、目录同步操作和失败原因；`settings` 中的现场参数与凭据保留在部署目录，页面和报错均不回显凭据。

| 状态 | 含义 |
| --- | --- |
| `READY` | 清单版本匹配，初始化成功，生效能力已就绪 |
| `DISABLED` | 目录中存在有效插件 JAR，但 `identity-plugins.yaml` 中 `enabled: false` |
| `UNCONFIGURED` | 目录中存在有效插件 JAR，但未在 `identity-plugins.yaml` 中登记（或未设置 `ONTOMATO_IDENTITY_PLUGINS_CONFIG`） |
| `INCOMPATIBLE` | 插件 JAR 声明的接口版本与当前数据引擎期望版本不一致，已跳过加载 |
| `FAILED` | JAR 损坏、缺少清单头或 SPI 声明、引用了不可见的内部类，或启动初始化超时/抛错 |
| `MISSING` | `identity-plugins.yaml` 中登记了该 ID，但 `backend_data/identity-plugins/<id>/` 下未找到插件 JAR |

页面上插件的名称取自插件 `describe()` 返回的 `displayName`（没有调用 `describe()` 时显示插件 ID），从市场安装的插件在市场里显示的是市场包清单的 `title`，两者可以不同。

---

## 登记文件 `identity-plugins.yaml`

一个站点只维护一份 `backend_data/identity-plugins.yaml`，在 `plugins` 列表中登记需要启用的插件。示例如下（按需只保留实际使用的条目）：

```yaml
plugins:
  - id: standard-ldap
    enabled: true
    order: 10
    allowedCapabilities: [password]
    authPolicy:
      autoProvision: false
      provisionDomainIds: []
      provisionRoleNames: []
      allowedDomains: []
    timeoutsMs:
      create: 5000
      password: 5000
    settings:
      url: ldaps://directory.example.com
      searchBase: dc=example,dc=com
      bindDn: uid=reader,ou=service,dc=example,dc=com
      bindPassword: "${LDAP_BIND_PASSWORD}"

  - id: corp-sso
    enabled: true
    order: 20
    allowedCapabilities: [redirect]
    authPolicy:
      autoProvision: true
      provisionDomainIds: ["domain-a"]
      provisionRoleNames: ["member"]
      allowedDomains: ["domain-a", "domain-b"]
    timeoutsMs:
      create: 5000
      beginLogin: 5000
      completeLogin: 10000
    settings:
      issuerUrl: https://sso.example.com
      clientId: ontoplato-web
      clientSecret: "${SSO_CLIENT_SECRET}"

  - id: corp-directory
    enabled: true
    order: 30
    allowedCapabilities: [directory]
    directoryPolicy:
      cron: "0 0 2 * * *"
      targetDomainIds: ["domain-a"]
      allowDomainMembershipRevoke: false
      allowGlobalAccountDelete: false
    timeoutsMs:
      create: 5000
      directory: 60000
    settings:
      apiBaseUrl: https://hr.example.com/api
      apiToken: "${HR_API_TOKEN}"
```

### 字段说明

| 字段 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `id` | 字符串 | 必填 | 插件 ID，必须与子目录名 `backend_data/identity-plugins/<id>/` 一致，符合 `[a-z0-9][a-z0-9-]{1,62}`，清单内不可重复 |
| `enabled` | 布尔 | `true` | 是否启用；设为 `false` 时不调用 `describe()`/`create()`，仅展示为 `DISABLED` |
| `order` | 整数 | `0` | 登录页按钮和超管列表的排序权重，数值越小越靠前 |
| `allowedCapabilities` | 字符串列表 | 启用时必填 | 部署方授权启用的能力集合，可选 `password`、`redirect`、`directory`。实际生效能力为“插件实例提供的处理器”与本项的交集 |
| `timeoutsMs` | 对象 | 见下表 | 平台对每次插件调用的时限（正整数毫秒） |
| `authPolicy` | 对象 | 全关/空 | 登录与首次开户策略，完全由平台执行（插件不决定域或角色） |
| `directoryPolicy` | 对象 | 不定时/空/全关 | 目录同步计划、目标域及高危清理开关 |
| `upstreamCredentialTargets` | 对象列表 | `[]` | 仅对 `redirect` 生效：运维侧显式允许本登录插件返回的上游数据凭据流向哪些目标服务、适配器类型与基址前缀 |
| `settings` | 键值对象 | `{}` | 传给 `IdentityPlugin.create(settings)` 的现场参数；字符串值支持 `${ENV_VAR}` 占位符 |

配置校验硬规则：

- **唯一账密插件**：整个部署中最多只能有一个已启用插件在 `allowedCapabilities` 中包含 `password`，同时启用多个会直接阻止后端启动并报出冲突的插件 ID。
- **启用插件必须声明能力**：`enabled: true` 且 `allowedCapabilities` 为空时，后端启动报错。
- **环境变量引用**：`${ENV_VAR}` 的变量名须匹配 `[A-Z_][A-Z0-9_]*`；引用的变量未设置或为空白时，后端启动报错。不符合该格式的 `${...}`（如 LDAP 插件的 `${username}`）不做替换，原样传给插件。
- **目录缺失不阻断启动**：清单登记了某 `id` 但目录下暂无 JAR 时，状态记为 `MISSING` 并打印告警日志，不影响后端和其他插件启动。

### 缺省时限（`timeoutsMs`）

每个字段均须为正整数（毫秒）。平台自行计时，超时后立即结束等待并中断插件执行线程，不同入口的超时响应形态如下：

- **目录管理接口**：返回 HTTP `504`，响应体 `code` 为字符串 `PLUGIN_TIMEOUT`。
- **账密登录等经通用异常处理器返回的接口**：返回 HTTP `504` 与数字错误码 `504`。
- **浏览器跳转回调（`/callback`）**：回调中触发的插件异常（含超时）会转换为 `302` 跳转至登录完成页并附带对应 `errorCode`。

| 字段 | 默认值（毫秒） | 覆盖范围 |
| --- | --- | --- |
| `create` | `5000` | 启动时的类初始化、SPI 实例化、`describe()` 和 `create()` 共用此时限；后端停止时的 `close()` 同样受此时限约束 |
| `password` | `5000` | 单次 `verifyPassword` 调用 |
| `beginLogin` | `5000` | 单次 `beginLogin` 调用 |
| `completeLogin` | `10000` | 单次 `completeLogin` 调用 |
| `directory` | `60000` | 单次 `readDirectory` 调用 |

### 登录与开户策略（`authPolicy`）

| 字段 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `autoProvision` | 布尔 | `false` | 外部认证通过但本地不存在该 `loginCode` 时，是否首次自动创建无密码本地账号 |
| `provisionDomainIds` | 字符串列表 | `[]` | 仅在首次自动开户时加入的初始域 ID，后续登录不会重放 |
| `provisionRoleNames` | 字符串列表 | `[]` | 仅在首次自动开户时在初始域授予的角色名，后续登录不会重放 |
| `allowedDomains` | 字符串列表 | `[]` | 限制该插件可进入的域 ID 集合；留空时按账号当前全部有效域成员资格处理 |

平台硬规则：`superAdmin` 和任意域的内置管理员永远只走本地密码登录，绝不会把口令发给插件或允许外部认证接管；已有有效账号直接复用且不覆写资料或角色；停用或已删除账号一律拒绝。

### 目录同步策略（`directoryPolicy`）

| 字段 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `cron` | 字符串 | `"-"` | Spring Cron 定时表达式（例如 `"0 0 2 * * *"`）；设为 `"-"` 或留空表示仅手动触发 |
| `targetDomainIds` | 字符串列表 | `[]` | 允许本插件同步的目标域 ID 集合；未配置目标域时无法运行目录同步 |
| `allowDomainMembershipRevoke` | 布尔 | `false` | 是否允许快照中的 `REVOKE_DOMAIN` 策略将缺席成员移出本域 |
| `allowGlobalAccountDelete` | 布尔 | `false` | 是否允许快照中的 `globalDepartures` 执行全局删号 |

### 上游数据凭据受信目标（`upstreamCredentialTargets`）

当外部单点跳转登录同时需要向受信任的外部数据适配器提供当前用户的上游数据 API 凭据（如外部本体库 `apiToken`）时，部署方必须在 `identity-plugins.yaml` 中显式声明允许接收该凭据的目标绑定：

```yaml
  - id: partner-sso
    enabled: true
    order: 20
    allowedCapabilities: [redirect]
    upstreamCredentialTargets:
      - target: partner-ontology
        adapterTypes: ["partner-api"]
        allowedBaseUrls:
          - "https://ontology.partner.example/api/v1"
```

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `target` | 字符串 | 上游凭据目标名，须与身份插件返回的 `UpstreamCredential.target()` 及数据适配器声明的 `UpstreamCredentialRequest.target()` 一致，同一插件内不可重复 |
| `adapterTypes` | 字符串列表 | 允许接收该目标凭据的数据适配器类型集合（与 `DataAdapterProvider.type()` 一致） |
| `allowedBaseUrls` | 字符串列表 | 允许接收该目标凭据的外部服务基址前缀（仅允许 `http`/`https`，禁止 `userinfo`、查询串、片段和 `..` 路径段），按协议、主机、端口与完整路径段前缀精确校验，防止数据源编辑者改写连接地址窃取登录凭据 |

安全与生命周期约定：

- 仅当 `target`、`adapterType` 与叶子适配器本次实际访问的 `destination` 同时命中 `upstreamCredentialTargets` 时，平台才把**这一份**上游凭据交给对应叶子适配器；多源与知识库路由后的无关适配器永远收不到凭据。
- 上游凭据仅保存在 `data-engine` 进程内存中，**绝不**写入 `LoginTicketStore`、`SaSession`、PostgreSQL 或签名 `QueryGrant`；待选域期间随选域票据原子交接（不延长上游过期时间），未兑现、过期、退出登录或 `data-engine` 进程重启后自动清空。重启后本地会话若仍有效，依赖外部用户凭据的查询将返回明确错码引导用户重新走 SSO，不会清空本地登录，也不会自动改用服务凭据。

---

## 跳转登录路径与回调地址

跳转认证由数据引擎直接承接，复用网关已有的 `/api/data-query` 转发，无需在 Nginx 中为插件单独配置路由。设站点前缀 `P` 为 `PUBLIC_BASE_PATH`（未配置时为空）：

| 入口 | 方法与路径 | 说明 |
| --- | --- | --- |
| 发起登录 | `GET P/api/data-query/sso/identity-plugins/<id>/login` | 登录页按钮和外部门户共用此地址。可选 `?redirect=<站内相对路径>`（例如 `/#/workspace`；须以 `/` 开头、不能以 `//` 开头、不含 `\` 与控制字符、长度不超过 2048） |
| 外部回调 | `GET P/api/data-query/sso/identity-plugins/<id>/callback` | 在外部 IdP 登记的固定回调路径（当前版本仅支持 GET 回跳） |
| 公开提供方列表 | `GET P/api/data-query/sso/providers` | 登录页读取已就绪跳转插件的展示名、按钮文案、图标及固定 `/login` 入口地址 |

### 回调地址出处

跳转认证使用站点的对外地址，完整回调地址由“对外来源 + `PUBLIC_BASE_PATH` + `/api/data-query/sso/identity-plugins/<id>/callback`”拼出：

1. **优先使用 `ONTOMATO_PUBLIC_ORIGIN`**：在 `.env` 中显式设置对外来源（只包含协议、主机和可选端口，不含路径、查询串或片段，例如 `https://platform.example.com` 或 `https://platform.example.com:8443`）时，平台直接使用它，路径前缀单独取 `PUBLIC_BASE_PATH`。
2. **未设置时只信任可信网关**：未设置 `ONTOMATO_PUBLIC_ORIGIN` 时，数据引擎只接受来自直连可信网关重写的 `X-Forwarded-Proto` 和 `X-Forwarded-Host`。默认 Docker Compose 通过 `ONTOMATO_TRUSTED_GATEWAY`（默认 `gateway`）解析可信网关地址；若使用自定义网络或反向代理拓扑且未设置 `ONTOMATO_PUBLIC_ORIGIN`，须将 `ONTOMATO_TRUSTED_GATEWAY` 设为实际直连网关的主机名或地址。
3. **来源不可信即拒绝**：既未配置 `ONTOMATO_PUBLIC_ORIGIN`，请求来源又不是可信网关（或缺少转发头）时，平台直接返回 `400` 拒绝发起登录。

### 跳转认证流程

1. 浏览器访问 `/login`，平台校验可选的 `redirect` 参数，生成独立的浏览器凭据和本次发起的公开关联值 `flowId`，调用插件的 `beginLogin`。
2. 平台在进程内存中记录本次发起上下文（含插件 ID、浏览器凭据、`flowId`、`flowParameter`、站内返回路径和插件返回的 `protocolState`，10 分钟有效、取出即作废、进程重启失效），下发只含浏览器凭据的 Cookie `ontomato_identity_flow`（`Path` 限于该插件完整 `/callback` 路径，`HttpOnly`、`SameSite=Lax`，HTTPS 下带 `Secure`），并 `302` 跳转到外部认证地址。
3. 外部 IdP 验证完成后回跳 `/callback`。平台核对 Cookie、路径中的插件 ID 与回调 GET 参数中的 `flowId`；任意一项不匹配、过期或已消费，平台直接返回 `302` 跳转至登录完成页（`P/#/auth/callback?errorCode=INVALID_LOGIN_FLOW`），不会执行插件代码。
4. 核对通过后平台原子消费发起记录，把回调查询参数和 `protocolState` 交给插件的 `completeLogin`。
5. 插件完成协议验证并返回身份后，平台按账号有效域成员资格与 `allowedDomains` 的交集签发一次性登录票据或选域票据（300 秒有效、单次消费、重启失效），清除流程 Cookie 并 `302` 跳转至 `P/#/auth/callback` 完成登录；认证被拒或插件抛出 `IdentityPluginException`（含超时）时，同样 `302` 带 `errorCode` 跳回完成页展示错误。

### 可信域名校验文件（`WW_verify_*.txt`）

企业微信等外部提供方要求在站点根路径提供纯文本归属校验文件（`https://<host>/WW_verify_<token>.txt`）：

- **OntoPlato 自带 `gateway` 直接对外服务时**：将存放 `WW_verify_*.txt` 的目录只读挂载到 `/etc/nginx/site-verify`（例如在 `docker-compose.override.yml` 中为 `gateway` 添加卷 `- ./gateway_verify:/etc/nginx/site-verify:ro`）并重建 `gateway`。无论是否配置 `PUBLIC_BASE_PATH`，网关都会在站点根精确响应 `^/WW_verify_[A-Za-z0-9_-]+\.txt$`（`text/plain`、`X-Content-Type-Options: nosniff`），未挂载或文件不存在时返回 `404`。
- **前方存在外层反向代理 / Ingress 终结 HTTPS 时**：直接由外层代理在站点根返回 `WW_verify_*.txt`，或将 `GET /WW_verify_*.txt` 转发到 OntoPlato 的 `gateway`。

---

## 插件开发指南（Java SPI）

由 Agent 开发、构建和安装身份插件时，读 `ontoplato-identity-plugin-builder` 技能：在 OntoPlato 源码仓中是 `skills/zh/ontoplato-identity-plugin-builder/SKILL.md`，在下载的外部 Agent 技能包中是包根下的 `ontoplato-identity-plugin-builder/SKILL.md`。

### 1. 清单头、接口版本与 SPI 声明

身份插件不绑定产品小版本号，而是按**身份插件接口版本号**（唯一定义在 `io.ontomato.dataengine.identity.spi.IdentityPluginApi.VERSION`，当前为 **`1`**）做兼容校验：

1. **JAR 清单头**：插件主 JAR 的 `META-INF/MANIFEST.MF` 必须声明：

   ```text
   OntoPlato-Identity-Api-Version: 1
   ```

2. **Java SPI 声明**：在插件主 JAR 中放入文件：

   ```text
   META-INF/services/io.ontomato.dataengine.identity.spi.IdentityPlugin
   ```

   文件内容为实现类全限定名（每行一条，且每个插件子目录只允许声明 **1 个**实现类；实现类必须有 `public` 无参构造器）。

3. **启动前版本拒载**：数据引擎会在**加载任何插件字节码之前**读取清单头并比对版本号。缺少清单头、版本不匹配或缺少 SPI 声明时，直接跳过该子目录，在日志和超管页给出目录名、JAR 文件名、声明版本、期望版本和原因，不影响后端启动。

核对镜像与插件的接口版本是否一致：

```bash
# 查看插件 JAR 声明的接口版本
unzip -p <plugin>.jar META-INF/MANIFEST.MF | grep -E 'OntoPlato-Identity-Api-Version|Implementation-Version'

# 查看数据引擎镜像期望的接口版本
docker inspect --format '{{ index .Config.Labels "io.ontomato.identity-api-version" }}' <data-engine镜像>
```

### 2. 类加载器隔离边界

数据引擎为每个通过版本检查的插件子目录创建独立类加载器，**仅向插件开放 JDK 标准库和 `io.ontomato.dataengine.identity.spi` 包**；数据引擎的内部服务类、DAO、Spring Bean 以及它自带的第三方库（包括 `org.slf4j`）均不可见。这些类经 `provided` 范围的 `data-engine-core` 传递进插件工程，编译能通过，但运行到引用处会抛出 `NoClassDefFoundError`：发生在类初始化、`describe()` 或 `create()` 中时插件标记为 `FAILED`，发生在处理器调用中时该次调用失败。插件自有第三方依赖（如 LDAP 客户端、HTTP 客户端、JSON 库、日志库等）全部以普通 JAR 放在同一插件子目录下。平台调用插件的线程以插件类加载器作为线程上下文类加载器。

### 3. 公开接口与三类处理器

公开 SPI 位于 `packages/data-engine-core` 的 `io.ontomato.dataengine.identity.spi` 包（仅依赖 JDK 21，编译依赖 `io.ontomato:data-engine-core`，`<scope>provided</scope>`）。

#### 入口与生命周期：`IdentityPlugin` 与 `IdentityPlugin.Instance`

```java
package io.ontomato.dataengine.identity.spi;

public interface IdentityPlugin {
    Description describe();
    Instance create(Map<String, Object> settings) throws Exception;

    interface Instance extends AutoCloseable {
        default Optional<PasswordHandler> password() { return Optional.empty(); }
        default Optional<RedirectHandler> redirect() { return Optional.empty(); }
        default Optional<DirectoryHandler> directory() { return Optional.empty(); }

        @Override
        void close() throws Exception;
    }
}
```

- **`describe()`**：启动时对已启用插件调用一次，返回 `Description(pluginVersion, displayName, icon, buttonLabel, directoryDescription)`。
  - `displayName`、`buttonLabel`、`directoryDescription` 为语言码到文案的 Map（例如 `Map.of("zh-CN", "企业 LDAP", "en", "Corporate LDAP")`）。
  - `icon` 可为 `null`；非空时为 `Icon(type, name, dataUrl)`：
    - `type = "builtin"`：`name` 必须是 `shield`、`key`、`building`、`globe`、`lock`、`users` 之一；
    - `type = "dataUrl"`：`dataUrl` 须匹配 `^data:image/(png|jpeg|webp);base64,[A-Za-z0-9+/=]+$` 且长度不超过 `45000`。
- **`create(Map<String, Object> settings)`**：启动时对已启用插件调用一次。`settings` 为 `identity-plugins.yaml` 中本插件的 `settings`（其中的 `${ENV_VAR}` 已替换为真实值）。返回配置完成的 `Instance`，按能力覆盖 `password()`、`redirect()`、`directory()` 中的一种或多种。

#### 账密处理器：`PasswordHandler`

```java
@FunctionalInterface
interface PasswordHandler {
    Optional<VerifiedExternalIdentity> verifyPassword(String loginCode, String password) throws Exception;
}
```

- 输入：解密后的 `loginCode` 和明文 `password`。
- 返回：
  - 验证通过：返回 `Optional.of(new VerifiedExternalIdentity(loginCode, userName, email, mobileNumber, imsAddress, notes))`。`loginCode` 必填，是同一部署内关联同一自然人的唯一键；其余资料字段仅用于首次自动开户，无值可传 `null`。
  - 账号不存在或密码错误：返回 `Optional.empty()`。
  - 外部目录不可达、超时或协议错误：抛出异常（平台将其作为调用错误返回，**不要在异常信息或日志中输出密码或配置凭据**）。

#### 跳转处理器：`RedirectHandler`

```java
interface RedirectHandler {
    BeginResult beginLogin(BeginRequest request) throws Exception;
    Optional<RedirectIdentity> completeLogin(CompleteRequest request) throws Exception;
}
```

- **`beginLogin(BeginRequest(callbackUri, flowId, locale, userAgent))`**：
  - 输入：平台生成的固定绝对回调地址 `callbackUri`、本次发起的公开关联值 `flowId`（32 位小写十六进制串，仅含字母与数字以兼容企业微信等 OAuth2 `state` 约束）、浏览器语言标签 `locale` 与 `userAgent` 请求头（缺失时为空串，供企业微信等插件区分客户端内置 WebView 与系统浏览器）。
  - 返回：`BeginResult(authorizationUri, flowParameter, protocolState)`。
    - `authorizationUri`：要跳转到的外部认证地址，须为合法的 `http` 或 `https` URL（不含 `userinfo`）。
    - `flowParameter`：必填非空，声明回调时原样带回 `flowId` 的 GET 查询参数名（可作为回调参数或复用协议字段承载）。
    - `protocolState`：本次发起需要平台暂存的协议临时值（如协议 `state`、nonce、PKCE verifier）。**不可返回 `null`，键值也不可为 `null`**；无临时值时返回 `Map.of()`。
- **`completeLogin(CompleteRequest(callbackUri, parameters, protocolState))`**：
  - 输入：与发起时一致的 `callbackUri`、回调请求的所有 GET 查询参数 `parameters`（`Map<String, List<String>>`）、发起时保存的 `protocolState`。
  - 返回：认证通过返回 `Optional.of(new RedirectIdentity(identity, domainHint))`，或当插件同时为数据适配器换取了上游 API 凭据时返回 `Optional.of(new RedirectIdentity(identity, domainHint, List.of(new UpstreamCredential(target, token, expiresAt))))`（`domainHint` 与 `expiresAt` 均可为 `null`；平台仍按有效域成员资格和 `allowedDomains` 裁决，并仅保留已在 `upstreamCredentialTargets` 登记的目标凭据）；认证被拒返回 `Optional.empty()`；外部交互失败抛出异常。
  - **禁止复用非数据凭据**：插件必须按协议取得上游数据 API 明确认可的凭据，不得默认将 OIDC ID Token、UserInfo `access_token`、refresh token 或 CAS 登录票据当作上游数据凭据透传。
  - **最低宿主版本说明**：`UpstreamCredential` 与三参 `RedirectIdentity` 属于 `OntoPlato-Identity-Api-Version: 1` 的向后兼容增量（既有二参构造器继续有效）；使用了该增量能力的插件在分发说明中应标明所需的最低平台版本，不可仅凭 `api1` 假定可在更早宿主上运行。
- **协议安全与防重放由插件负责**：平台的发起绑定只验证回调属于本浏览器和本次插件发起；**协议本身的 `state` 核对、nonce/PKCE 校验、外部票据或授权码验证以及防重放，必须由插件在 `beginLogin` 和 `completeLogin` 中完成**。

#### 目录处理器：`DirectoryHandler` 与 `DirectorySnapshot`

```java
@FunctionalInterface
interface DirectoryHandler {
    DirectorySnapshot readDirectory(Set<String> targetDomainIds) throws Exception;
}
```

- `readDirectory` **始终只读**；平台预览（`preview`）和正式同步（`sync`）调用同一个方法，由平台的 `DirectorySyncEngine` 统一校验快照并执行落地。建议单次快照不超过 10,000 成员 / 20 MB。
- 返回 `DirectorySnapshot(snapshotId, generatedAt, domains, globalDepartures, skipped)`：
  - `domains`（`List<DomainDirectorySnapshot>`）：每项含 `domainId`、`managedScope`、`organizations`、`members`、`skipped`。
    - `domainId` 必须属于传入的 `targetDomainIds` 且不能重复。
    - `managedScope`（`ManagedScope(rootOrgPaths, managedAttributeKeys, absencePolicy)`）：
      - `rootOrgPaths` 必填非空：`List.of(List.of())` 表示受管整个域组织树；`List.of(List.of("研发中心"), List.of("产品部"))` 表示仅受管所列子树。
      - `managedAttributeKeys` 声明由本源管理的行权限属性键。
      - `absencePolicy` 为 `AbsencePolicy.IGNORE`（默认）或 `AbsencePolicy.REVOKE_DOMAIN`（需平台同时开启 `allowDomainMembershipRevoke` 才生效，且跳过本地已停用账号）。
    - `organizations`（`List<SnapshotOrganization(path)>`）：组织路径列表（支持空组织），每条路径必须落在 `rootOrgPaths` 下，路径段不可为空白。
    - `members`（`List<SnapshotMember(loginCode, profile, orgPaths, attributes)>`）：
      - `loginCode` 必填且域内唯一；
      - `orgPaths == null` 表示跳过该成员的组织归属对账（存活组织中的已有归属保持不变）；`orgPaths == List.of()` 表示清空受管范围内未锁定关系；具体路径列表须落在 `rootOrgPaths` 下（当 `rootOrgPaths` 包含 `List.of()` 时允许成员携带空路径 `List.of()`，表示直属目标域根组织）；
      - `attributes` 的键必须包含在 `managedAttributeKeys` 内。
  - `globalDepartures`（`List<GlobalDeparture(matchBy, loginCode, userName)>`）：明确离职名单，`matchBy` 可选 `LOGIN_CODE`（默认）或 `USER_NAME`（仅平台开启 `allowGlobalAccountDelete` 时生效；按 `USER_NAME` 匹配时仅在目标域非内置账号中严格唯一命中才删除，重名记入 `skipped`）。
  - `skipped`（`List<PluginSkipped(who, reason)>`）：插件侧跳过的人员及原因（如账号不唯一）。
- **平台对账不变量**：目录同步不会重新启用本地已停用账号，也不重放初始授权；组织存在时人工锁定的成员归属（`locked=1`）始终保留；`managedScope.rootOrgPaths` 之外的手工组织与成员关系不动；已存在的受管范围锚点（含域根组织）不会被删除，其下在快照中消失的受管组织会单事务自底向上级联删除，连带清理成员归属（含已锁定）、岗位与任职、组织授权及外部共享范围引用（计入 `organizationsDeleted`）；目标域缺少域根组织时（含手工删除域根清空整棵组织树后的情形）按域报错回滚（绝不自动建根），需先重建域根组织再同步；对保留在域内的成员，平台不授予也不清除其直接角色（但按 `REVOKE_DOMAIN` 撤销域成员资格时会一并清理该用户在本域的全部域内关系，含直接角色）；上游读取或快照校验失败时立即中止，本地零改动。

### 4. 并发、超时与 `close()` 约定

- **线程安全**：同一 `Instance` 及其处理器会被多个线程同时调用，插件必须保证线程安全。
- **并发上限与隔离**：每个插件使用独立的有界线程池，最多 **32 个并发调用、零排队**；满额时新调用立即失败（`503 PLUGIN_BUSY`），确保外部系统故障不拖垮本地账号登录或后端其他请求。
- **超时与中断**：每次调用受 `timeoutsMs` 限制。超时后平台立刻结束等待并中断执行线程；插件应正确响应 `InterruptedException` 或中断标志，及时中止底层网络/数据库操作。
- **启动与关闭**：
  - 启动时，类初始化、实例化、`describe()` 和 `create()` 共用 `timeoutsMs.create` 时限，超时或抛错只把该插件标为 `FAILED`，不影响后端继续启动。
  - 后端停止时，平台先停止派发新调用并向在途调用发送中断信号，再在独立关闭线程中按 `timeoutsMs.create` 时限调用 `instance.close()`，最后关闭插件类加载器。插件必须在 `close()` 中释放连接池、线程、文件句柄等自有资源。

---

## 怎样构建一个身份插件

普通安装无需自行编译官方身份插件（直接从 **超管控制台 → 市场** 获取即可）。需要开发自定义身份插件或基于源码自定义构建时，可参考公开插件仓 [`ontomato-ai/ontoplato-plugins`](https://github.com/ontomato-ai/ontoplato-plugins)（托管官方标准 LDAP `standard-ldap` 与企业微信自建应用 `wecom` 源码），其构建方式与该仓数据适配器一致：以目标 OntoPlato 的 tag 或提交编译安装公开 SPI，再用 Java 21 编译插件并输出独立插件目录。

该仓的 `scripts/build-plugin.sh <插件工程目录> --product-ref <OntoPlato 标签>` 也能构建仓外的自定义插件工程，一次完成下面三步并打出离线 `.tar.gz`（用法见该仓 README）。用它构建时，插件 `pom.xml` 须在工程根部显式写出 `<artifactId>` 与 `<version>`，并按第 2 步设置 `<finalName>`；插件 ID 取属性 `ontoplato.plugin.id`，未设置时取工程目录名。

### 1. 按目标标签编译安装公开 SPI

环境要求：Java 21+、Git，以及 OntoPlato 仓库自带的 `./mvnw`（无需预先安装全局 Maven）。

按目标发行标签（例如 `v5.0.0`）检出 OntoPlato，将 `io.ontomato:data-engine-core` 安装到本地 Maven 仓库（如需按指定提交构建，可先普通克隆仓库后再 `git checkout <commit>`）：

```bash
git clone --depth 1 --branch v5.0.0 https://github.com/ontomato-ai/OntoPlato.git
cd OntoPlato
./mvnw -B -ntp -pl packages/data-engine-core -am -DskipTests install
```

记下该标签根目录 `pom.xml` 中 `<revision>` 的实际版本号（例如 `v5.0.0` 为 `5.0.0`，`develop` 上可能为 `5.1.0-dev`），供下一步插件 `pom.xml` 使用。

Maven 安装到本地仓库的 POM 保留了 `${revision}` 占位符，插件工程解析依赖时会报 `Could not collect dependencies` 和 `io.ontomato:ontomato:pom:${revision}`。安装后把这两个 POM 中的占位符替换为实际版本号（`REVISION` 填上面记下的值；使用自定义本地仓库时相应修改 `M2`）：

```bash
REVISION=5.0.0
M2="$HOME/.m2/repository"
for pom in "$M2/io/ontomato/ontomato/$REVISION/ontomato-$REVISION.pom" \
           "$M2/io/ontomato/data-engine-core/$REVISION/data-engine-core-$REVISION.pom"; do
  sed -i.bak "s/\${revision}/$REVISION/g" "$pom" && rm "$pom.bak"
done
```

### 2. 配置插件 Maven 工程

在插件模块的 `pom.xml` 中：

- 以 `<scope>provided</scope>` 依赖 `io.ontomato:data-engine-core`（`<ontomato.core.version>` **必须与第 1 步实际安装到本地 Maven 仓库的 OntoPlato `<revision>` 完全一致**，否则编译会找不到依赖）；
- 在 `maven-jar-plugin` 中写入清单头 `OntoPlato-Identity-Api-Version: 1`；
- 用 `<finalName>` 把插件主 JAR 命名为 `<artifactId>-<version>-api<接口版本>.jar`，与官方插件一致，从文件名即可看出接口版本；
- 用 `maven-dependency-plugin` 把 `runtime` 范围的第三方私有依赖复制到独立目录（`provided` 范围的 `data-engine-core` 不会被复制）。

关键配置片段示例（示例按 `v5.0.0` 填写 `<ontomato.core.version>`；如第 1 步安装的是其他标签或分支，请改为对应 `<revision>`）：

```xml
<properties>
  <maven.compiler.release>21</maven.compiler.release>
  <ontomato.core.version>5.0.0</ontomato.core.version>
  <identity.api.version>1</identity.api.version>
</properties>

<dependencies>
  <dependency>
    <groupId>io.ontomato</groupId>
    <artifactId>data-engine-core</artifactId>
    <version>${ontomato.core.version}</version>
    <scope>provided</scope>
  </dependency>
  <!-- 在此添加插件自己的 runtime 依赖（例如 LDAP 客户端、OIDC 库等） -->
</dependencies>

<build>
  <finalName>${project.artifactId}-${project.version}-api${identity.api.version}</finalName>
  <plugins>
    <plugin>
      <groupId>org.apache.maven.plugins</groupId>
      <artifactId>maven-jar-plugin</artifactId>
      <version>3.4.2</version>
      <configuration>
        <archive>
          <manifestEntries>
            <OntoPlato-Identity-Api-Version>${identity.api.version}</OntoPlato-Identity-Api-Version>
            <Implementation-Version>${project.version}</Implementation-Version>
          </manifestEntries>
        </archive>
      </configuration>
    </plugin>
    <plugin>
      <groupId>org.apache.maven.plugins</groupId>
      <artifactId>maven-dependency-plugin</artifactId>
      <version>3.8.1</version>
      <executions>
        <execution>
          <id>copy-runtime-deps</id>
          <phase>package</phase>
          <goals>
            <goal>copy-dependencies</goal>
          </goals>
          <configuration>
            <includeScope>runtime</includeScope>
            <outputDirectory>${project.build.directory}/plugin-libs</outputDirectory>
          </configuration>
        </execution>
      </executions>
    </plugin>
  </plugins>
</build>
```

在 `src/main/resources/META-INF/services/io.ontomato.dataengine.identity.spi.IdentityPlugin` 中写入实现类全限定名：

```text
com.example.ontoplato.ldap.StandardLdapIdentityPlugin
```

### 3. 测试、组装目录并安装验证

1. 运行插件单元测试并打包：若插件仓库自带 Maven Wrapper，在插件工程目录执行：

   ```bash
   ./mvnw -B -ntp clean test package
   ```

   若自建插件工程没有自带 Wrapper，可直接调用第 1 步检出的 OntoPlato 仓库里的 `mvnw`（产品 Wrapper 会从自身所在目录读取配置，例如两仓目录并列时）：

   ```bash
   ../OntoPlato/mvnw -B -ntp clean test package
   ```

2. 将插件主 JAR（以及存在时的 `target/plugin-libs/*.jar`）放进同一个子目录 `<plugin-id>/`（例如 `standard-ldap/`）。纯 Java 产物与 CPU 架构无关，`amd64` 和 `arm64` 通用。若要打成 `.tar.gz` 分发包，在 macOS 上打包时请加上 `COPYFILE_DISABLE=1`，避免把 `._*.jar` 副文件带进压缩包：

   ```bash
   mkdir -p dist/standard-ldap
   cp target/<plugin>.jar dist/standard-ldap/
   if [ -d target/plugin-libs ]; then
     find target/plugin-libs -maxdepth 1 -name '*.jar' -exec cp {} dist/standard-ldap/ \;
   fi
   COPYFILE_DISABLE=1 tar -czf dist/standard-ldap.tar.gz -C dist standard-ldap
   ```

3. 把 `standard-ldap/` 放进部署目录的 `backend_data/identity-plugins/`，配好 `backend_data/identity-plugins.yaml` 和 `.env`，执行 `docker compose up -d --force-recreate data-engine`，在启动日志和 **超管控制台 → 身份插件** 确认插件状态为 `READY` 后，按能力验证实际效果：账密和跳转插件到登录页实际登录一次；目录插件先在身份插件页点 **预览同步** 核对计划新建、删除的组织与成员，确认后再点 **立即同步**。

---

## 边界与限制

- **同进程信任边界**：身份插件运行在数据引擎进程内，部署方应仅安装可信产物，不要安装来源不明的 JAR。
- **内置账号保护**：`superAdmin` 与域内置管理员永远只走本地密码登录，外部插件无法接管。
- **跳转回调范围**：当前版本仅支持外部 IdP 通过 **GET** 回调到 `/callback`；一次性发起上下文 10 分钟有效、单次消费、重启失效；平台签发的一次性登录票据 300 秒有效、单次消费、重启失效。
- **无热加载配置**：安装或替换 JAR、修改 `identity-plugins.yaml` 需重启 `data-engine`；修改 `.env` 需重建 `data-engine` 容器。插件如在运行时自行热读外部业务规则文件，属于插件自身行为。
