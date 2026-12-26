---
name: ontoplato-adapter-builder
description: 按 OntoPlato 插件化架构设计、开发、打包或修复数据适配器实现（Java SPI、接口版本门控、独立插件子目录、DSL 读写契约、Interface 读展开、向量属性与契约测试），需要时打成市场包提交上架。仅用于新增数据源引擎类型或修复适配器实现；连接已支持的数据库请用 ontoplato-model-builder 或数据适配器设置页。
compatibility: 需要 Java 21+、Maven、OntoPlato 源码工作区（或本地已安装的 io.ontomato:data-engine-core 与 io.ontomato:data-adapter-test-support 依赖）及可用的目标测试引擎。
---

# 适配器开发

本技能用于为 OntoPlato 设计、开发或修复数据源适配器，使本体对象、关系与 DSL 读写契约在目标引擎上可靠运行。如果只是连接已支持的数据库类型，直接使用 `ontoplato-model-builder` 或系统设置的数据适配器页面登记连接，无需开发新适配器。

## 按要求做到哪一步

| 用户目的 | 做法与完成依据 |
| --- | --- |
| 连接已支持的数据库 | 转 `ontoplato-model-builder` 或数据适配器设置页，不在本技能写代码。 |
| 设计新适配器或排查适配器缺陷 | 按下方架构与读写契约核对差异、规划 SPI / 只读或读写能力与测试边界，只改动约定范围。 |
| 开发、修复并交付外部插件或内置适配器 | 完成实现、通过真实引擎上的共享契约测试 `AbstractDataAdapterTest` 及 `DataAdapterPluginLoader` 隔离加载校验，交付独立插件子目录或模块改动，并附 Surefire 统计与跳过说明。 |
| 把外部插件放进市场或经市场安装 | 在开发完成的基础上按下方“上架到市场”打成市场包、校验并提交到用户选定的来源，以 `market-cli stage` 通过和测试实例上从文件安装、重启后能选到该类型为完成。 |
| 在无源码仓或无目标引擎的隔离环境打包 | 按[插件契约与接口签名](references/plugin-contract.md)完成编码、打包、SPI 与 `DataAdapterPluginLoader` 校验；如实声明共享契约套件尚未在真实引擎运行，不把编译通过说成真机验收通过。 |

## 不可让步的设计规则

1. **绝不静默丢弃、忽略或截断任何 DSL 构造。** 要么忠实渲染，要么抛出带 `Code` 与 `dslPath` 的 `DslContractViolationException`。漏掉条件的查询会返回看似正常的错误答案。
2. **规划器对适配器保持无感。** 不把适配器能力差异写进提示词；差异只在适配器内强制校验（抛异常）或通过测试能力声明体现。
3. **编译通过不等于真机验收完成。** 交付真机可用的适配器时，共享契约套件 `AbstractDataAdapterTest` 必须在真实引擎上跑通，并给出 Surefire 计数（`tests run / failures / errors / skipped`）及每条跳过的理由。
4. **外部插件交付独立子目录，不改产品仓模块清单。** 打包为独立子目录 `<name>/`（内含插件 JAR 与未重打包的 JDBC 驱动 JAR），部署到 `backend_data/adapters/<name>/`（容器内 `/deploy/adapters/<name>/`）并重启 `data-engine`；不要修改产品仓 POM 或构建脚本，也不存在旧的 `backend_data/drivers/` 目录。
5. **只读适配器必须显式拒绝写操作。** 所有不支持的写方法统一抛 `UnsupportedDataAdapterOperationException`，绝不留返回成功的空实现。
6. **可写 JDBC 适配器先复用共享底座。** 继承 `JdbcDataAdapter`，不要在插件内重新实现表结构探查、DDL 或批量写入；当前共享方言覆盖 PostgreSQL、MySQL/MariaDB、SQL Server、DuckDB、GaussDB/openGauss、Oracle、达梦 DM8 与 IBM DB2，其他方言未实现时必须显式拒绝而不是猜测 SQL。

## 1. 插件化架构与边界

内置适配器与外部插件共用同一套标准 Java SPI 发现机制：

- **公开仓内置适配器**（`packages/data-adapters/`）：`postgresql`、`mysql`、`sqlserver`、`gaussdb`、`duckdb`、`neo4j`、`elasticsearch`（同时提供 `elasticsearch` 与 `opensearch`）、`mongodb`、`clickhouse`、`arangodb`、`m3` 与 `tdengine`。
- **独立外部插件**（如官方公开插件仓 [`ontomato-ai/ontoplato-plugins`](https://github.com/ontomato-ai/ontoplato-plugins) 中的达梦 DM、DB2、Oracle，或客户自定义数据源）：建为独立 Maven 工程，交付插件子目录即可热插拔接入，不侵入产品仓。

外部插件工程使用供应商自有包名（如 `com.example.adapter.<name>`），通过 `META-INF/services/io.ontomato.dataengine.dataAdapter.DataAdapterProvider` 暴露提供者，并在 `META-INF/MANIFEST.MF` 写入与目标版本 `DataAdapterPluginApi.VERSION` 对齐的 `OntoPlato-Adapter-Api-Version` 头。`DataAdapterPluginLoader` 先验版本再为每个插件子目录创建独立 `URLClassLoader` 并注册同目录 `java.sql.Driver`；版本不匹配、加载失败或 `type()` 重名时仅跳过该插件，不影响后端启动。

完整的插件目录布局、`<scope>provided</scope>` 依赖对齐规则、允许使用的产品公开契约类、Manifest Maven 配置、`DataAdapter` 必需/默认方法清单与 `DataAdapterPluginLoader` 测试签名见[插件契约与接口签名](references/plugin-contract.md)；实际依赖版本与接口版本号以目标 OntoPlato 版本的根 `pom.xml` 和 `DataAdapterPluginApi.VERSION` 为准。

## 2. Java SPI 提供者（`DataAdapterProvider`）与连接测试

内置与外部适配器统一通过标准 Java SPI 注册：**严禁使用 Spring `@Component`** 或注入 Spring Bean；提供者必须具备 `public` 无参构造方法。

```java
public class FooAdapterProvider implements DataAdapterProvider {
    @Override public String type() { return "foo"; }
    @Override public String label() { return "FooDB"; }
    @Override public boolean requiresJoinFields() { return true; }
    @Override public boolean supportsInterfaceReads() { return false; }

    @Override public List<String> connectionFields() {
        return List.of("url", "user", "password");
    }

    @Override public Map<String, String> connectionExamples() {
        return Map.of("url", "jdbc:foo://db.example.com:5432/app", "user", "reader");
    }

    @Override public DataAdapter create(DataAdapterConnection connection,
            DataRagConfig config, Map<String, Object> jsonRule) {
        return new FooAdapter(connection, jsonRule);
    }
}
```

关键判断：

- `type()` 为持久化的稳定小写标识，发布后不可改名；多个 `type()` 可共用同一适配器实现（如 `elasticsearch` / `opensearch`）。
- `requiresJoinFields()`：关系依赖 `fromField`/`toField` 连接字段时返回 `true`（关系型、搜索引擎）；原生关系边引擎（如 Neo4j）返回 `false`。
- `supportsInterfaceReads()`：默认 `false`，保持旧插件源码兼容，也用于保存模型和切换数据源时的能力校验；只有真正完成源侧 Interface 展开、关系映射、身份字段和分支权限后再同时把 provider 与 adapter 的同名方法覆写为 `true`。当前 M3、Elasticsearch、OpenSearch 明确保持 `false`。
- `connectionFields()` 与 `connectionFieldDefinitions()`：支持任意自定义字段键；默认由 `connectionFields()` 与 `connectionExamples()` 派生并通过 `DataAdapterConnectionField.isSecretName(name)` 自动脱敏。需要自定义标签、必填标记或 `fullWidth` 时覆盖 `connectionFieldDefinitions()`，绝不改前端面板分支代码。
- `connectionExamples()` 只放公开占位示例（`*.example.com` 或 `192.0.2.x`，绝不含真实凭据或内网地址）。
- `create(...)` 必须透传真实 `jsonRule`，不得按连接缓存实例或用空规则替代。多数据源组合适配器才覆盖 `create(BusinessConfig, ...)`。
- `testConnection()` 返回体由 `dataAdapterTestResultSchema` 严格校验，必须二选一（JDBC 默认由 `DataAdapterConnectionTester` 实现，非 JDBC 自行覆盖）：
  - **目录式数据源（JDBC、图引擎）**：`kind: "catalog"`，含 `elapsedMs`、`databaseProduct`、`databaseVersion`、`driverName`、`driverVersion`、`catalog`、`schema`、`tables: [{name, type}]`。
  - **搜索式数据源（Elasticsearch / OpenSearch）**：`kind: "search"`，含 `elapsedMs`、`databaseProduct`、`databaseVersion`（可空）、`clusterName`（可空）、`indices: [...]`（不含 `driverName`/`catalog`/`schema`/`tables`）。

## 3. 读路径契约（DSL 执行与限制）

- **请求与响应信封**：`executeDsl(queryJson, sessionId, mode, generatedMqls)` 接收 DSL 文档的 JSON **数组**（取索引 `0`），根在 `answer.steps`：`objects[]` 含 `class`（读路径解析后的物理名）、`variable`、`idx`、`conditions.properties`；`relationship[]` 含 `from`/`to`（均为 `idx` 下标，非类名）与 `type` 数组（图引擎支持 `["*"]`）；两步查询由 `steps[0]` 过滤投影、`steps[1]` 聚合排序分页。将生成的原生语句追加到 `generatedMqls`，响应格式为 JSON 数组 `[{ "answer": [...], "mqls": [...], "truncated"?: true, "rowLimit"?: 20000, "truncationHint"?: "..." }]`，序列化必须启用 `WriteMapNullValue` 保留空值列。
- **错误边界**：`executeDsl()` 遇错抛异常（`catch` 中必须先原样重抛 `DslContractViolationException`）；`query()` 捕获执行失败并在返回 map 中放入 `error` 而不抛异常，两者不得混并。
- **Interface 读展开**：声明支持 Interface 读时，`executeDsl()` 必须把 Interface 节点按 `interfaceImplementations` 在同一源内展开为 `UNION ALL`，输出 `__ontomato_interface`、`__ontomato_class`、`__ontomato_key`，并把 Interface 声明属性和关系契约通过映射落到各实现类；行级与列级权限必须在每个实现类分支内应用后再合并。关系契约的 `direction` 缺省为 `outgoing`，可为 `incoming`；`incoming` 时具体关系的 `toclass` 是实现类、`fromclass` 是映射的 `targetClass` 对端类，展开边时仍应按 DSL 的 `from`/`to` 方向输出两端身份。内置 SQL 适配器复用核心 `SqlInterfaceReadCompiler`，保持语义一致。Interface 与具体类可在同一模式中连接，具体关系只用于具体类边，Interface 关系边使用契约名。
- **条件、投影与默认行上限**：
  - 支持 `and`/`or`/`not` 任意嵌套及 `=`、`!=`、`<`、`<=`、`>`、`>=`、`in`、`not_in`、`between`、`like`（读路径无通配符时补 `%...%`，用 `LikePattern` 转义）、`is_null`、`is_not_null`、`text`（默认由引擎改写为 `like` 条件；自处理时覆写 `handlesTextCondition()`）；不支持的构造或类型不匹配操作符必须抛 `DslContractViolationException`。
  - 支持 `fields`（`as`、`count`/`sum`/`avg`/`min`/`max`、`distinct`）、`group_by`（含 `having`）、`sort`、`limit`（`count`/`offset`）。
  - 未显式声明 `limit` 时，在终止步骤按 `DslRowLimit.defaultRowLimit()`（默认 `20000`）以 `cap + 1` 探测，超出时裁掉探测行并设置 `truncated: true`、`rowLimit` 与 `truncationHint`；显式 `limit` 不记为截断。
  - `timeConditionsAsEpochMillis()` 默认 `false`（按字面量透传并交由数据源原生比较）；仅当底层存储强制要求毫秒时间戳（如 M3）时覆盖为 `true` 并按需实现 `timeConditionZone()`。

## 4. 写路径、沙箱与向量属性契约

- **`jsonRule` 与命名空间语义**：`jsonRule` 含 `classDef`（`className` 为裸类名，`attrs[]` 含 `name`/`type`/`primaryKey`/`enable`）与 `relationship_rule`（`fromclass`/`toclass`，键字段引擎另含 `fromField`/`toField`）。读路径用物理名，写路径必须按裸类名查 `classDef`。命名空间是表/集合名前缀而非数据库 Schema：`truncateNamespace`/`dropNamespace` 仅清空或删除当前 schema 下匹配小写前缀的表（MySQL/SQL Server 需将 `TABLE_NAME` 别名为小写 `table_name`）。
- **类型与 CRUD**：按方言准确映射 `varchar`、`text`、`int`、`long`、`double`、`date`、`timestamp`、`vector`（关系型引擎中 `vector` 一律存文本列，如 PostgreSQL `text`、MySQL `longtext`、SQL Server `nvarchar(max)`、DuckDB `varchar`）。`createClass` 跳过 `enable == false` 与不支持类型；`insertObjects` 校验主键非空并正确转义引号与日期/时间戳（`yyyy-MM-dd` / `yyyy-MM-dd HH:mm:ss`）；`updateObjects` 拒绝改主键或未知字段；`deleteObjects` 无条件时清空该类；`createEdge`/`deleteEdge` 在键字段引擎更新 `fromField`，在图引擎操作真实边。
- **沙箱写动作（可选）**：支持 Action 沙箱试跑的适配器实现 `forSandbox(SandboxTarget)`、`supportsSandbox()`、`sandboxClassName`、`sandboxObjectId`；关系需要独立物理载体时覆盖 `requiresSandboxEdgeResource`、`sandboxEdgeArtifact` 与 `dropRecordedResource`。
- **显式物化与数据接入（可选）**：`materialize` 只增建缺失表、可空列和 `n:n` 中间表；`migrate` 只执行显式技术改名/改类型；`batchUpsertObjects` / `batchDeleteObjects` / `batchUpsertRelations` / `batchDeleteRelations` 按声明键批量写入并接收结构化回执。JDBC 适配器通过 `JdbcDataAdapter` 继承这组实现；体量较大或键/关系语义特殊时仍须保证按主键幂等、参数绑定和事务回滚，不接受裸 SQL 或目标库凭据入参。
- **向量属性契约（含 `name` 字段）**：数据源文本列中存为 JSON 数组字符串 `[{"path": "...", "text": "...", "name": "original-filename.pdf"}]`（无原始文件名时省略 `name`）。适配器不提供 `appendVector`/`updateVector`/`deleteVector`，只实现 `queryVectorAttr(classDef, attrName, objectId)`：用 `DslUtil.parseVectorAttr(value)` 解析为 `JSONArray`（空或空白返回空数组）；目标 `objectId` 不存在时必须抛 `IllegalArgumentException`。

## 5. 交付前核对

交付或提交适配器实现前，按本次任务范围核对：

- [ ] **SPI 与清单完整**：存在 `META-INF/services/io.ontomato.dataengine.dataAdapter.DataAdapterProvider` 且无 Spring `@Component`；插件 JAR 的 `META-INF/MANIFEST.MF` 声明与目标 `DataAdapterPluginApi.VERSION` 一致的 `OntoPlato-Adapter-Api-Version`。
- [ ] **插件目录规范**：外部插件交付独立子目录 `<name>/`（插件 JAR + 未重打包的 JDBC 驱动 JAR），未将 `data-engine-core` / `fastjson2` / `slf4j` 打入目录，未修改产品仓 POM。
- [ ] **无静默降级**：不支持的 DSL 构造、操作符与只读写操作均显式抛 `DslContractViolationException` 或 `UnsupportedDataAdapterOperationException`。
- [ ] **Interface 能力一致**：若声明 `supportsInterfaceReads() = true`，provider 与 adapter 返回值一致，并在真实引擎运行共享 Interface 契约测试；未实现时保持默认 `false`，不得伪装支持。
- [ ] **关键边界覆盖**：`DslRowLimit` `cap+1` 截断探测、`queryVectorAttr`（含 `name` 字段解析与对象不存在抛异常）、`testConnection()` 严格匹配 `catalog` / `search` 结构。
- [ ] **物化与批量写入覆盖**：声明支持该能力时，在真实引擎运行 `JdbcDataMaterializationContract`，覆盖幂等建表/补列、批量 upsert/delete、`n:n` 中间表、列改名、类型迁移与失败转换保留原数据。
- [ ] **真实引擎验证留痕**：交付真机可用版本时，附上测试引擎版本、Surefire XML 统计（`run / failures / errors / skipped` 及跳过原因），并清理临时命名空间与容器；未具备测试引擎时明确标注未跑共享契约套件。
- [ ] **公开仓卫生**：无真实凭据、内网 IP/域名或客户专有标识进入代码、示例或测试。

## 6. 上架到市场

只在用户要把外部插件放进公开或私有市场，或要经 **超管控制台 → 市场** 安装时做；内置适配器随产品发布，不单独上架。打包、校验与提交的步骤以产品文档《制作与提交市场包》为准：同目录装有 `ontoplato-product-guide` 时（平台内的应用构建智能体总带着它）读 `<this-skill>/../ontoplato-product-guide/references/docs/capabilities/market-packages.md`，否则读目标版本源码的 `docs/zh/capabilities/market-packages.md`。这里只写数据适配器特有的判断：

- **选来源与驱动许可**：载荷里的 JDBC 驱动 JAR 会随市场包一起分发。驱动许可不允许再分发、或插件只服务某个客户时只进私有来源；拿不准时问用户，不要默认公开。
- **包标识与版本**：包标识的名称段就是插件子目录名，安装后即 `backend_data/adapters/<name>/`。改动后发新版本号，已发布的版本不能覆写。
- **`provides`**：写插件提供的全部 `type()`；JAR 清单声明了 `OntoPlato-Adapter-Types` 时两者必须完全一致。`type()` 发布后不可改名，改名等于换了一种数据源类型。
- **完成依据**：`market-cli stage` 退出码为 0 并列出该包；在测试实例的 **超管控制台 → 市场** 用生成的包 **从文件安装**，重启 `data-engine` 后数据适配器设置页能选到该类型。提交到来源的，交付拉取请求链接，并说明合入、发布之前市场目录里还看不到。

## 按需参考

- 查看外部插件目录结构、依赖范围、允许使用的产品契约类、Manifest Maven 配置、`DataAdapterProvider`/`DataAdapter` 完整接口签名与 `DataAdapterPluginLoader` 验证用法时，阅读[插件契约与接口签名](references/plugin-contract.md)。
- 实现非 JDBC 引擎（Elasticsearch/OpenSearch、Neo4j、M3）、编写 `AbstractDataAdapterTest` / `JdbcDataMaterializationContract` 契约测试或执行单仓/独立插件 Maven 编译测试命令时，阅读[非 JDBC 引擎与契约测试](references/testing-and-engines.md)。
