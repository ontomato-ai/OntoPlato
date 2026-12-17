---
name: ontoplato-identity-plugin-builder
description: 为 OntoPlato 开发、构建、测试并安装身份插件（Java SPI `IdentityPlugin`），用于平台尚无现成插件的外部账密认证、单点跳转登录（如 CAS、OIDC、OAuth2）或组织与花名册目录同步，产出可放进 `backend_data/identity-plugins/` 的插件目录并核对加载，需要时打成市场包提交上架。连接 LDAP 或企业微信时直接安装公开插件仓的官方插件并按文档配置，无需开发；配置成员、角色与权限用 ontoplato-permission；接入新数据源类型用 ontoplato-adapter-builder。
compatibility: 需要 Java 21+、Git 与目标版本的 OntoPlato 源码（用于安装 io.ontomato:data-engine-core 并阅读同版本文档）；装进部署目录并重启验证需要部署目录与 docker compose 的操作权限。
---

# 身份插件开发

本技能用于把客户现有的身份源接入 OntoPlato：写一个身份插件，构建出插件目录 `<plugin-id>/`（插件主 JAR 加私有依赖 JAR），装进部署目录并确认平台加载。外部认证只证明“是谁”，进哪些域、有什么权限仍由平台的开户策略、角色与权限策略决定，插件不参与。

分工以拥有者为准，本技能只写开发流程、关键判断、常见错误与完成依据：

- **安装、登记文件、回调地址、接口语义与构建命令**：以目标版本 OntoPlato 源码中的文档《身份插件开发与安装》（`docs/zh/identity-plugins/development-and-install.md`，下称“文档”）为准，按需读对应章节。
- **打包、校验与提交到市场**：以产品文档《制作与提交市场包》（下称“上架文档”）为准。同目录装有 `ontoplato-product-guide` 时（平台内的应用构建智能体总带着它）读 `<this-skill>/../ontoplato-product-guide/references/docs/capabilities/market-packages.md`，否则读目标版本源码的 `docs/zh/capabilities/market-packages.md`。
- **接口签名**：以同一版本 `packages/data-engine-core/src/main/java/io/ontomato/dataengine/identity/spi/` 下的源码为准，当前只有 `IdentityPlugin`、`DirectorySnapshot`、`IdentityPluginApi` 三个文件，动手前通读。
- **真实样例**：公开插件仓 [`ontomato-ai/ontoplato-plugins`](https://github.com/ontomato-ai/ontoplato-plugins) 的 `identity/ldap`（只有账密能力、无运行依赖）与 `identity/wecom`（跳转加目录、带 Gson 运行依赖），以及仓内 `scripts/build-plugin.sh`。

## 按要求做到哪一步

| 用户目的 | 做法与完成依据 |
| --- | --- |
| 接入 LDAP/LDAPS 账密或企业微信自建应用 | 不写代码。用公开插件仓的 `standard-ldap` 或 `wecom`，按该插件 README 与文档安装登记；以超管控制台身份插件页显示就绪并能登录为完成。 |
| 官方插件差一点（如字段映射、登录名规则） | 先查该插件 `settings` 能否配置解决。通用的改进向公开插件仓提 PR；只属于某个客户的改动放进客户自己的工程，另用包名和插件 ID，不覆盖官方插件目录。 |
| 新身份源：开发插件 | 按下方流程完成实现与测试，交付插件工程和构建出的插件目录，附单元测试结果和 JAR 清单头核对结果。 |
| 把插件放进市场或经市场安装 | 在开发完成的基础上按下方第 7 步打成市场包、校验并提交到用户选定的来源，以 `market-cli stage` 通过和测试实例上从文件安装后“就绪”为完成。 |
| 新身份源：装到现场验证 | 在上一行基础上按文档装进部署目录并重启，以超管控制台身份插件页状态为“就绪”、生效能力符合预期，并按能力做一次真实登录或目录同步预览为完成。没有部署目录或 docker compose 权限时，交付插件目录与安装步骤，说明尚未在现场加载验证。 |

## 不可让步的规则

1. **只用公开 SPI 与自带依赖。** 插件类加载器只能看到 JDK 和 `io.ontomato.dataengine.identity.spi` 包。`data-engine-core` 以 `provided` 依赖传递来的 Spring、Jackson、fastjson2、`org.slf4j` 等在编译期可用，运行时一律不可见，引用到就会抛 `NoClassDefFoundError`。插件需要的第三方库全部声明为运行依赖并放进插件目录。
2. **拒绝与故障分开。** 账号不存在、密码错误、用户拒绝授权、授权码无效时返回 `Optional.empty()`；外部系统不可达、超时、响应格式不对时抛异常。把故障当拒绝返回，会让管理员只看到“密码错误”，查不到外部系统故障。
3. **异常信息和日志不带秘密。** 平台会把异常类型和消息写进数据引擎日志和超管页的失败原因。密码、令牌、`clientSecret` 和外部接口返回的原始响应体不得进入异常信息。
4. **`loginCode` 规则一次定好。** `loginCode` 是平台把外部身份对到本地账号的唯一键。同一个人经账密、跳转、目录三条路进来必须得到同一个 `loginCode`，大小写、前后缀和取哪个外部字段在第一次上线前定下。上线后再改会让同一个人生成第二个账号。
5. **目录同步宁可失败，不交残缺快照。** 平台按快照对账，快照里缺席的受管组织会被删除，开启 `REVOKE_DOMAIN` 时缺席成员会被移出本域。上游分页、部门或成员任何一部分没读全时必须抛异常，不能返回已经读到的部分。

## 开发流程

### 1. 先定能力与外部协议的对应

跟用户确认以下几件事，缺了就问，其余自己查：

- **目标版本**：现场 OntoPlato 的发行标签。它决定检出哪份源码、读哪一版文档和 SPI，以及清单头里的接口版本号。开发构建（如开发环境）没有发行标签时，用实例 `GET /api/health` 返回的 `build.sources` 中 `ontoplato` 的 `revision` 提交号作目标版本，检出和构建都用这个提交。
- **要哪几种能力**：登录页输账号密码由外部校验用 `password`；跳到外部认证页或从外部门户直达用 `redirect`；同步组织和成员用 `directory`。一个插件可提供多种能力，生效能力是插件实现的处理器与登记文件 `allowedCapabilities` 的交集。整个部署最多一个启用的账密插件；现场已启用账密插件（如 `standard-ldap`）时，再启用一个会导致后端无法启动。
- **外部身份源的接口与凭据**：协议类型（OIDC、OAuth2、CAS、私有 HTTP 接口、LDAP 等）、测试环境地址、应用凭据的申请人。凭据只进部署目录 `.env`，由登记文件以 `${ENV_VAR}` 引用。
- **`loginCode` 取哪个字段**：例如工号、邮箱前缀或外部用户 ID，以及大小写规则（见规则 4）。

跳转登录和目录同步各有协议与快照上的判断，开发这两种能力前读[跳转登录与目录同步的实现判断](references/redirect-and-directory.md)。

### 2. 建工程

- 用客户或供应商自己的包名（如 `com.example.identity.<name>`），不用 `io.ontomato` 包名。
- `pom.xml` 按文档“配置插件 Maven 工程”写：`data-engine-core` 用 `provided`，清单头 `OntoPlato-Identity-Api-Version` 取目标版本 `IdentityPluginApi.VERSION`，运行依赖复制到 `target/plugin-libs`，`finalName` 带接口版本。工程根部显式写出 `artifactId` 与 `version`（不从父 POM 继承），并用属性 `ontoplato.plugin.id` 写插件 ID，这样才能交给 `build-plugin.sh` 构建。
- 插件 ID 即部署目录下的子目录名，也是跳转回调路径的一段，须符合 `[a-z0-9][a-z0-9-]{1,62}`。外部系统登记了回调地址后再改 ID，回调就会失效。
- `META-INF/services/io.ontomato.dataengine.identity.spi.IdentityPlugin` 只写一个实现类，实现类要有 `public` 无参构造器。

### 3. 实现

- **`describe()`**：`pluginVersion` 取 JAR 清单的 `Implementation-Version`（`getClass().getPackage().getImplementationVersion()`）。`displayName`、`buttonLabel` 等按语言码给 `zh-CN` 与 `en` 文案，跳转插件给出登录按钮文案 `buttonLabel`。图标只能用文档列出的内置名或符合限制的 `dataUrl`，否则插件标为失败。
- **`create(settings)`**：在这里一次性解析并校验 `settings`，缺项或取值非法时抛 `IllegalArgumentException`，消息写出配置键名，不写取值。`settings` 是 YAML 解析后的原值，数字和布尔可能是 `Integer`、`Boolean`，经 `${ENV_VAR}` 替换的值总是字符串，两种写法都要能解析。只有大写变量名的 `${...}` 会被平台替换，插件自己的模板占位符（如 LDAP 的 `${username}`）用小写名即可原样收到。
- **网络与线程**：同一实例会被多个线程并发调用，客户端对象在 `create()` 里建好并保证线程安全。插件自己的连接、读取超时要短于登记文件 `timeoutsMs` 中对应的时限，超时后平台会中断调用线程，阻塞调用要能响应中断。JDK 的 `java.net.http.HttpClient` 与 JNDI 都可直接使用，不必引入额外依赖。
- **`close()`**：释放 `create()` 建的客户端、线程池和连接。

### 4. 测试

插件工程的单元测试至少覆盖以下内容，外部系统用测试替身（JDK `com.sun.net.httpserver.HttpServer` 模拟 HTTP 接口，UnboundID 内存目录模拟 LDAP，均为测试依赖）：

- **隔离加载**：仿照 `identity/ldap` 测试中的 `worksInsideRestrictedPluginClassLoaderWithLdapsTrustAll`，建一个只放行 `io.ontomato.dataengine.identity.spi.` 的父类加载器，用 `URLClassLoader` 加载插件类（有运行依赖时把依赖 JAR 一并加入），经 `ServiceLoader` 找到恰好一个实现，再走一遍 `describe()`、`create()` 和各处理器。它能发现规则 1 中编译通过、运行时找不到类的问题。
- **各能力的正反例**：账密的通过、拒绝、外部故障三种结果；跳转的发起地址、回调成功、回调被拒和协议校验失败；目录快照的组织路径、成员归属，以及上游读不全时抛异常。
- **配置校验**：缺项或非法取值时 `create()` 抛异常，且消息里没有秘密值。

### 5. 构建插件目录

两种方式产出同样的 `<plugin-id>/` 目录：

- **公开插件仓脚本**：有 GitHub 与 Maven Central 网络时，用公开插件仓的 `scripts/build-plugin.sh <插件工程目录> --product-ref <目标标签或提交号> --out <输出目录>`，脚本会安装 `data-engine-core`、跑单元测试、组装目录并打 `.tar.gz`。用法见该仓 README。
- **按文档手工构建**：按文档“怎样构建一个身份插件”的三步执行。第 1 步装好 `data-engine-core` 后，必须执行文档中替换已安装 POM 版本占位符的命令，否则插件工程解析依赖时会报 `io.ontomato:ontomato:pom:${revision}`。

构建后核对：

```bash
unzip -p <plugin-id>/<插件主 JAR> META-INF/MANIFEST.MF | grep -E 'OntoPlato-Identity-Api-Version|Implementation-Version'
unzip -l <plugin-id>/<插件主 JAR> | grep META-INF/services/io.ontomato.dataengine.identity.spi.IdentityPlugin
ls <plugin-id>/
```

目录里应只有插件主 JAR 和插件的运行依赖 JAR；运行依赖自己的传递依赖也会一起复制进来，属正常。出现 `data-engine-core`、Spring 或 `slf4j` 的 JAR 说明依赖范围写错了。

### 6. 安装与验证

按文档“安装与运行”放置目录、登记 `identity-plugins.yaml`、把凭据写进 `.env`，再按文档区分重启 `data-engine` 还是重建容器。随后以 `superAdmin` 打开 **超管控制台 → 身份插件** 核对：

- 状态为“就绪”，生效能力与预期一致，版本与 JAR 名是刚装的那一份；其他状态按文档“核对加载状态”的表格排查。
- 账密：在登录页用外部账号登录一次，再用错误密码确认被拒。
- 跳转：先在外部系统登记文档“回调地址出处”拼出的回调地址，再从登录页按钮完整走一遍登录。
- 目录：先点 **预览同步** 核对计划新建、删除的组织和成员，确认后再 **立即同步**。

### 7. 上架到市场

只在用户要把插件放进公开或私有市场，或要经 **超管控制台 → 市场** 安装时做；只装一个现场时，按第 6 步手工安装即可。打包、校验与提交的步骤按上架文档，这里只写身份插件特有的判断：

- **选来源**：通用、源码可以公开的插件提交到公开来源；只服务某个客户或带有客户系统细节的插件只进私有来源。拿不准时问用户，不要默认公开。
- **包标识与版本**：包标识的名称段必须等于插件 ID。市场版本与插件工程 `version`（即 JAR 的 `Implementation-Version`）保持一致，安装后才能在运行态里对上；改动后两者一起升，已发布的版本不能覆写。
- **`provides`**：只写插件实际实现的能力。`market-cli` 只核对写法、不核对实现，多写的能力会误导安装的人。
- **载荷**：就是第 5 步构建出的插件目录。建议附一份 `identity-plugins.example.yaml`，写出该插件在 `identity-plugins.yaml` 中的登记段，凭据只用 `${ENV_VAR}` 占位，安装后超管控制台会把它展示给管理员；它放在哪一层按上架文档。
- **完成依据**：`market-cli stage` 退出码为 0 并列出该包；在测试实例的 **超管控制台 → 市场** 用生成的包 **从文件安装**，按文档“从市场安装与卸载”登记、设好 `.env` 变量并重启后，身份插件页显示“就绪”。用户要求验证卸载的，按同一节停用、重启、卸载、再重启，并报告每次重启后的状态。提交到来源的，交付拉取请求链接，并说明合入、发布之前市场目录里还看不到。

## 常见错误

| 现象 | 原因与处理 |
| --- | --- |
| 插件工程报 `Could not collect dependencies`、`io.ontomato:ontomato:pom:${revision}` | 安装 `data-engine-core` 后没有替换已安装 POM 中的版本占位符，按文档补做；或 `ontomato.core.version` 与安装的 `<revision>` 不一致。 |
| 状态“失败”，原因含 `NoClassDefFoundError` | 引用了平台内部类或未随插件打包的第三方库（常见是 `org.slf4j`）。改用 JDK 或把依赖放进插件目录，并补上隔离加载测试。 |
| 状态“不兼容” | 清单头声明的接口版本与数据引擎期望的不一致，按目标版本 `IdentityPluginApi.VERSION` 重新构建。 |
| 状态“未登记”或“缺失” | 登记文件中没有该 ID、没设 `ONTOMATO_IDENTITY_PLUGINS_CONFIG`，或目录名与登记的 `id` 不一致。 |
| 登录完成页报 `INVALID_LOGIN_FLOW` | 回调没有原样带回 `flowId`：`flowParameter` 写的参数名与外部系统回传的不一致，或外部系统改写了回调地址。见参考中的回传方式。 |
| 外部系统报回调地址不匹配 | 外部系统登记的回调地址与平台实际使用的对外来源、`PUBLIC_BASE_PATH` 或插件 ID 不一致。 |
| 后端启动失败并提示多个账密插件 | 部署里已有启用的账密插件，同一部署只能启用一个。 |

## 交付前核对

- [ ] 插件 ID、`loginCode` 规则和能力范围已与用户确认，并写进插件 README。
- [ ] 单元测试含隔离加载，全部通过，附 Surefire 统计。
- [ ] 插件目录只含插件主 JAR 与运行依赖，清单头接口版本与目标版本一致，SPI 声明恰好一个实现类。
- [ ] 代码、测试、README 与示例只用 `*.example.com`、`192.0.2.x` 等占位地址和 `change-me` 等假凭据，没有真实地址、客户名和凭据。
- [ ] 装到现场的，已在超管控制台身份插件页看到“就绪”并完成对应能力的真实验证；没装的，明确说明未做现场验证。
- [ ] 要上架的，来源已与用户确认，`market-cli stage` 通过并在测试实例从文件安装验证过。
