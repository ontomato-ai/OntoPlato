# 数据适配器插件

需要接入 OntoPlato 尚未内置的数据源，或在产品之外独立维护、分发自定义数据适配器时，读本页。

OntoPlato 内置 PostgreSQL、MySQL、SQL Server、GaussDB、ClickHouse、DuckDB、MongoDB、ArangoDB、Neo4j、Elasticsearch、OpenSearch、M3 适配器。官方外部数据适配器（达梦 `dm`、IBM DB2 `db2`、Oracle `oracle`）及其构建脚本托管在公开插件仓 [`ontomato-ai/ontoplato-plugins`](https://github.com/ontomato-ai/ontoplato-plugins)（JDBC 驱动在构建时下载，不随源码提交）。

## 目录怎么放

后端（`data-engine`）启动时从工作目录下的 `adapters/`（对应部署目录的 `backend_data/adapters/`，容器内挂载为 `/deploy/adapters/`）扫描外部适配器插件；可通过环境变量 `ONTOMATO_ADAPTER_PLUGINS_DIR` 覆盖目录路径。

**每个插件独占一个子目录**，把适配器插件 JAR 和它依赖的 JDBC 驱动（或其他私有第三方依赖 JAR）一起放在这个子目录里：

```text
backend_data/adapters/
└── <plugin-name>/
    ├── ontoplato-adapter-<plugin-name>-api1.jar
    └── <vendor-jdbc-driver>.jar
```

- **安装**：将插件子目录放入 `backend_data/adapters/`，重启 `data-engine` 后生效。
- **卸载**：删除对应的 `<plugin-name>/` 子目录，重启 `data-engine`。
- 厂商自带签名的 JDBC 驱动保持独立 JAR 放在同一子目录下，不要重打包（shade）进适配器 JAR，以免破坏签名。
- 直接散落在 `backend_data/adapters/` 根目录下的 JAR 会被忽略并记录告警日志。

## 怎么被发现与隔离

内置适配器与外部插件使用**同一套标准 Java SPI 机制**，不使用 Spring `@Component` 扫描：

1. 在适配器插件 JAR 中提供服务登记文件 `META-INF/services/io.ontomato.dataengine.dataAdapter.DataAdapterProvider`，写入实现类的全限定名（每行一个，须提供无参构造方法，不注入 Spring Bean）。
2. `data-engine` 启动时为每个通过版本检查的插件子目录创建**独立的 `URLClassLoader`**，彼此隔离；加载器会通过标准 JDBC SPI（`ServiceLoader<Driver>`，即驱动 JAR 内的 `META-INF/services/java.sql.Driver`）初始化同子目录内声明的 `java.sql.Driver`，使适配器可直接调用标准 `DriverManager.getConnection(...)` 且各插件子目录的驱动互不可见。注意：缺少有效 `META-INF/services/java.sql.Driver` 声明的驱动 JAR 不会被自动注册；若驱动 SPI 初始化出错，加载器会记录告警日志但适配器仍可能完成登记，直到实际建连时才会报错，排障时请同时查看启动日志。
3. 任意插件子目录在接口版本校验、适配器提供方（`DataAdapterProvider`）加载实例化或 `type()` 类型注册（如返回空类型或与已安装类型重名）阶段失败时，仅跳过该插件并在启动日志中记录明确原因，后端照常启动，不影响其他内置和外部适配器。

## 接口版本与兼容规则

适配器插件不按产品小版本号绑定，而是按**适配器接口版本号**匹配（唯一定义在 `io.ontomato.dataengine.dataAdapter.DataAdapterPluginApi.VERSION`，当前版本为 **`1`**）：

- 插件 JAR 必须在 `META-INF/MANIFEST.MF` 中声明：

```text
OntoPlato-Adapter-Api-Version: 1
```

- 后端启动时会先在**不加载任何类字节码的前提下**读取该清单头并比对接口版本号：
  - 版本一致：继续创建类加载器并注册适配器。
  - 版本不一致或缺少声明：跳过整个插件子目录，在启动日志中明确报出目录名、JAR 文件名、插件声明版本与当前产品期望的接口版本；运行期如果业务域请求该数据源类型，接口会明确返回“适配器未安装或插件接口版本不匹配”的提示。
- 只要产品没有对适配器公开契约做破坏性变更，`VERSION` 保持不变，已有插件在产品升级后无需重新构建；一旦发生破坏性变更，`VERSION` 会递增（由契约签名测试守护）。
- `DataAdapter` 对文本检索条件（`handlesTextCondition()`）和时序条件（`supportsTimeseriesCondition()`）提供默认返回 `false` 的能力方法，保持接口版本 `1` 兼容：关系型适配器无需改写即可由平台统一将 `conditions.text`（`operator: "match"`、`boost: 1.0`）改写为已授权文本列的 `like` 查询；不支持的文本选项或时序条件将明确返回 422（`UNSUPPORTED_CONSTRUCT`），不会静默忽略。
- `DataAdapter` 同时提供保持接口版本 `1` 兼容的只读调用上下文扩展方法：`executeDsl(..., DataAdapterExecutionContext)`（默认转调原四参 `executeDsl`）、`upstreamCredentialRequest()`（默认返回 `Optional.empty()`）与 `resultsDependOnCaller()`（默认等同于 `upstreamCredentialRequest().isPresent()`）。使用这些增量能力的插件应在分发说明中注明所需的最低 OntoPlato 宿主版本，不能仅凭 `api1` 标签假定在旧宿主上能获得用户上下文。

## 调用者身份与上游用户凭据（可选）

外部数据源需要按当前查询用户执行上游数据鉴权或透传单点登录换取的上游凭据时，数据适配器可覆写以下方法：

- **`executeDsl(queryJson, sessionId, mode, generatedMqls, context)`**：接收显式传入的 `DataAdapterExecutionContext`，包含 `domainId()`、`invocationKind()`（`INTERACTIVE_USER`、`DELEGATED_USER`、`NON_INTERACTIVE_USER`、`SYSTEM`）、可选的 `caller()`（`DataAdapterCaller(domainId, userId, loginCode)`，不包含 `userName`）以及可选的单个 `upstreamCredential()`（`DataAdapterUpstreamCredential(pluginId, target, token, expiresAt)`）。上下文按次显式传递，不得缓存在适配器实例、连接对象或 `ThreadLocal` 中。
- **`upstreamCredentialRequest()`**：声明本叶子适配器所需的单个 `UpstreamCredentialRequest(target, destination)`。平台仅在多源与知识库路由后的最终叶子适配器上按 `identity-plugins.yaml` 中的 `upstreamCredentialTargets` 校验并下发匹配凭据；无匹配时 `context.upstreamCredential()` 为空。
- **`resultsDependOnCaller()`**：若上游返回结果随调用身份变化，必须返回 `true`（声明了 `upstreamCredentialRequest()` 时默认已为 `true`；使用服务凭据 + `caller` 标识查数的适配器需显式覆写为 `true`），以便平台绕过跨请求结果缓存、图样本复用与跨身份并发合并。
- **严禁静默降级与统一错误分类**：需要本人上游凭据的连接在凭据缺失、过期、非交互调用（API Key、独立执行账号、后台任务、`SYSTEM`）或被上游拒绝时，**严禁**回退到服务账号重试，必须抛出 `DataAdapterUpstreamAuthException` 区分 `CREDENTIAL_REQUIRED`、`CREDENTIAL_EXPIRED`、`AUTHENTICATION_REJECTED`、`ACCESS_DENIED` 与 `SERVICE_UNAVAILABLE`（异常消息与日志中不得输出任何令牌明文）。平台将以非 `401` 状态码（`422`/`403`/`503`）返回结构化错误，不强制清除仍有效的本地登录态。

## 插件允许使用的产品类

开发外部适配器插件时，以 `<scope>provided</scope>` 编译依赖 `io.ontomato:data-engine-core`（不要将产品 JAR、`fastjson2` 或 `slf4j` 打入插件目录，运行期由后端提供）。插件**只允许使用**以下产品公开契约类，不得依赖 `service.*`、`controller.*`、`dao.*`（除签名参数 `VectorResourceDao`）、产品私有模块或 Spring 容器 Bean：

| 分类 | 允许使用的类 |
| --- | --- |
| 核心扩展点 | `io.ontomato.dataengine.dataAdapter.DataAdapterProvider`、`DataAdapter`、`DataAdapterConnection`、`DataAdapterConnectionField`、`DataAdapterPluginApi` |
| 调用者与上游凭据上下文（可选） | `io.ontomato.dataengine.dataAdapter.DataAdapterExecutionContext`、`DataAdapterCaller`、`DataAdapterUpstreamCredential`、`UpstreamCredentialRequest`、`DataAdapterUpstreamAuthException` |
| DSL 与校验辅助 | `io.ontomato.dataengine.dataAdapter.DslExecutionMode`、`DslRowLimit`、`DslGrammarValidator`、`SqlDslChecks`、`LikePattern`、`DslContractViolationException`、`UnsupportedDataAdapterOperationException`、`ConfigurationProblem` |
| 写动作与沙箱契约（可选） | `io.ontomato.dataengine.dataAdapter.SandboxDataAdapter`、`SandboxTarget`、`SandboxCapability`、`JdbcSandboxArtifacts`、`KeyFieldGraphContract`、`OntologyRelation` |
| 接口签名参数与工具 | `io.ontomato.dataengine.config.DataRagConfig`、`BusinessConfig`、`io.ontomato.dataengine.dao.VectorResourceDao`、`io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission`、`io.ontomato.dataengine.util.DslUtil`（`getPrimaryKey`、`parseVectorAttr`、`setConditionTimeColumnToCorrectFormat`） |
| 运行期已提供三方库 | `com.alibaba.fastjson2.*`、`org.slf4j.*` |

完整的实现规范、DSL 语义与测试流程见本仓 `skills/zh/ontoplato-adapter-builder/SKILL.md` 技能。
