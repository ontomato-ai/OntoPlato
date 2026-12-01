---
name: ontoplato-adapter-builder
description: "在兼容的源码工作区中开发或修复 Ontomato 数据适配器实现。用于新增引擎类型或处理其 DSL、读写契约、测试和注册；配置部署中已经支持的数据库类型不需要本技能。"
---

# 适配器开发

## Ontomato：围绕同一本体工作

Ontomato 是本体平台：它描述一个业务领域，并用这套共同语义连接数据、回答问题、提供业务操作。

| 概念 | 含义 |
| --- | --- |
| 类与对象 | 类描述业务对象的类型，例如教职工、学院；对象是其中一个实例，由主键值标识。 |
| 属性 | 对象具有的业务信息，包含名称、类型和业务含义。显示名和描述解释字段，不能替代技术名称。 |
| 关系 | 对象之间有方向的业务联系，例如教职工**属于**学院。关系的含义与数据库怎样存储、查询它是不同层次。 |
| ontomap | 类、属性、关系、描述及数据映射的机器可读定义。它描述数据，不是对象记录本身。 |
| 业务知识与资源 | 业务知识补充术语、规则和计算口径；`vector` 属性把文字或文件资源关联到对象，用于语义检索和展示。每个 Skill 只提供自己明确列出的资源操作。 |
| 基于本体的能力 | 查询和分析使用这套定义；MetricView 提供可复用查询，Action 提供明确的业务操作，应用调用这些能力。它们的定义及业务知识与 ontomap JSON 分别管理。 |

类和属性必须映射到当前数据源的真实结构。关系型数据源可以通过字段 JOIN 实现关系，图数据源可以使用已存储的边。存储方式变化本身不意味着业务关系消失。依据事实核对映射、方向和基数，不能只凭列名相似认定关联成立；某些关系可能需要中间表或其他已准备好的映射。

操作必须处于一致的本体上下文中：部署、适用时的域、对象身份及资源引用。沿用会话中已明确的业务意图、访问条件和范围；JOIN 列、已有授权来源等技术事实由 Agent 通过命令、获准的数据工具及随包参考查清。只询问工具无法补齐的业务取舍或访问条件，不要求不懂技术的用户猜技术事实。缺少必要能力时，说明缺少的前提及受影响的业务任务，保留用户要求的结果。

各 Skill 围绕同一平台承担不同任务：`ontoplato-model-builder` 维护定义与映射，`ontoplato-query` 基于它查询、`ontoplato-data-retrieval` 交付数据集，`ontoplato-analyst` 从产品外接入平台，`ontoplato-app-builder` 基于这些能力构建应用；适配器开发和企业权限管理在各自边界内支撑平台。这些名称用于说明分工，不要求已安装其他 Skill。请保持本包文件完整，本地引用的参考随包提供。

## 本 Skill 的位置

开发特定数据源的实现，使本体对象、关系和 DSL 操作能在该引擎上运行。这是开发者扩展流程，不是配置已有数据库连接的方式。需要兼容的 Ontomato 开发工作区、其中的 Maven 模块和测试支撑，以及获准使用的测试引擎。本包提供实现契约，不包含独立 SDK，也没有通过部署接口安装适配器的能力；缺少开发环境时应说明所缺前提，不能承诺只靠本 Skill 完成构建或安装。

若任务只是连接已支持的数据源，使用已有的连接配置能力；第 9 节列出了已部署的 HTTP 入口。具备接口所需的地址、身份和授权时，Agent 可以用可用的 HTTP 客户端调用；缺少专用 CLI 本身不是让用户手工操作的理由。连接后的本体映射仍须核对。预期已支持的类型未出现在安装列表时，先核对部署版本和安装情况，不能仅据此转成开发新适配器。

## 不可让步的规则

1. **绝不静默丢弃、忽略或截断任何 DSL 构造。** 要么忠实渲染，要么抛出带位置的 `DslContractViolationException`。一个漏掉了无法渲染条件的查询，是一个看起来正确的错误答案。
2. **规划器对适配器保持无感。** 不要把适配器能力写进提示词。差异在适配器里强制执行（抛异常），或声明给测试套件（能力）。
3. **能编译不算完成。** 共享契约套件必须对真实引擎跑通，并记录运行计数。跳过的引擎不算通过。
4. **交付独立插件子目录，不改产品仓模块清单。** 新适配器作为独立插件打包成一个子目录（`<name>/`，内含适配器插件 JAR 与对应 JDBC 驱动 JAR），放入 `backend_data/adapters/<name>/`（容器内 `/deploy/adapters/<name>/`）并重启 `datarag` 生效；不要修改产品根 `pom.xml`、`apps/data-engine/pom.xml` 或 `apps/data-engine/build.mjs`。
5. **每个引擎只有一种边表示。** 一侧的键字段，或一条真实关系。绝不能让读路径与写路径各说各话。
6. **不做逐适配器的前端代码。** 配置页面由提供者的元数据驱动。如果你发现自己在为某个适配器改 Vue，那是提供者契约错了。
7. **一个插件子目录只负责一个引擎家族。** 复制最接近的适配器实现；不要跨适配器抽公共基类，各引擎的 JDBC 驱动 JAR 各自留在自己的插件子目录内。

## 1. 契约地图

| 文件 | 作用 |
| --- | --- |
| `packages/data-engine-core/src/main/java/io/ontomato/dataengine/dataAdapter/DataAdapter.java` | 每个适配器都要实现的接口 |
| `.../dataAdapter/DataAdapterProvider.java` | 一个适配器类型：元数据 + 工厂 |
| `.../dataAdapter/DataAdapterPluginApi.java` | 唯一适配器接口版本号 `VERSION`、清单头 `OntoPlato-Adapter-Api-Version` 与 SPI 路径定义 |
| `.../dataAdapter/DataAdapterPluginLoader.java` | 扫描 `backend_data/adapters/<name>/`，先校验清单接口版本再建每子目录独立类加载器 |
| `.../dataAdapter/DataAdapterRegistry.java` | 通过统一 Java SPI 收集内置与外置提供者，按 `type()` 建键 |
| `.../dataAdapter/DataAdapterConnection.java` | 已保存的连接映射（`url`、`user`、`password` 或提供者声明的任意键） |
| `.../dataAdapter/DslContractViolationException.java` | 带位置、机器可读的拒绝 |
| `.../dataAdapter/DslRowLimit.java` | 默认行上限与截断上报 |
| `.../dataAdapter/UnsupportedDataAdapterOperationException.java` | 只读/不支持的操作 |
| `.../dataAdapter/ConfigurationProblem.java` | 带位置的 ontomap/配置问题 |
| `packages/data-adapter-test-support/.../AbstractDataAdapterTest.java` | 共享契约套件 |
| `.../DataAdapterCapability.java` | 套件的能力开关 |
| `backend_data/adapters/<name>/` | 运行期插件子目录，放置适配器插件 JAR 与对应 JDBC 驱动 JAR |
| `packages/workbench-ui/src/features/system/components/business-config/DataAdapterConfigCard.vue` | 元数据驱动的配置卡片 |

## 2. 独立插件工程与目录打包

新适配器应当建成**独立于产品仓的 Maven 插件工程**，最终交付一个独立的插件子目录 `<name>/`（详细契约见 `docs/zh/capabilities/data-adapter-plugins.md`）：

```text
adapter-<name>/
├── pom.xml
└── src/
    ├── main/
    │   ├── java/io/ontomato/dataengine/dataAdapter/
    │   │   ├── <Engine>Adapter.java
    │   │   └── <Engine>AdapterProvider.java
    │   └── resources/META-INF/services/
    │       └── io.ontomato.dataengine.dataAdapter.DataAdapterProvider
    └── test/java/io/ontomato/dataengine/dataAdapter/
        ├── <Engine>AdapterTest.java
        └── <Engine>AdapterProviderTest.java
```

独立插件 `pom.xml` 要点：

- 以 `<scope>provided</scope>` 依赖 `io.ontomato:data-engine-core`（在目标产品源码目录运行一次 `./mvnw -pl packages/data-engine-core -am -DskipTests install` 装入本地 Maven 仓即可；不要把 `data-engine-core`、`fastjson2` 或 `slf4j` 打进插件目录）；
- 需要运行共享契约套件 `AbstractDataAdapterTest` 时，以 `<scope>test</scope>` 依赖 `io.ontomato:data-adapter-test-support`；
- 通过 `maven-jar-plugin` 在插件 JAR 的 `META-INF/MANIFEST.MF` 写入目标接口版本号（与产品 `DataAdapterPluginApi.VERSION` 一致，当前为 `1`）：

```xml
<plugin>
  <groupId>org.apache.maven.plugins</groupId>
  <artifactId>maven-jar-plugin</artifactId>
  <configuration>
    <archive>
      <manifestEntries>
        <OntoPlato-Adapter-Api-Version>1</OntoPlato-Adapter-Api-Version>
      </manifestEntries>
    </archive>
  </configuration>
</plugin>
```

### 运行期插件子目录与安装

每个插件独占 `backend_data/adapters/` 下的一个子目录（容器内 `/deploy/adapters/<name>/`），里面放置该适配器插件 JAR 和它自己的 JDBC 驱动 JAR（以及产品运行期未提供的私有第三方依赖）：

```text
backend_data/adapters/<name>/
├── ontoplato-adapter-<name>-api1.jar
└── <vendor-jdbc-driver>.jar
```

- 厂商自带签名的 JDBC 驱动保持独立 JAR 放在同子目录下，不要重打包（shade）进适配器 JAR。
- `DataAdapterPluginLoader` 为每个子目录建独立 `URLClassLoader`，在加载任何字节码前先校验 `OntoPlato-Adapter-Api-Version`，自动初始化该子目录里的 `java.sql.Driver`（适配器内直接调标准 `DriverManager.getConnection(...)` 即可，各子目录互不干扰），版本不匹配或损坏的插件会打清晰日志并跳过，不带挂后端。
- 安装只需拷入 `<name>/` 并重启 `datarag`；卸载只需删除 `<name>/` 并重启 `datarag`。

## 2b. 内置与外部插件边界

- 产品仓仅内置开源通用适配器及 `m3`（`packages/data-adapters/m3/`），并同样通过标准 Java SPI 发现；
- 达梦、DB2、Oracle 及客户自定义数据源均作为外部插件在独立仓维护与构建，交付上述 `<name>/` 插件子目录，不改产品仓 POM 或镜像构建脚本。

## 3. 提供者：元数据 + 工厂

通过标准 Java SPI 登记提供者——**不要标注 Spring `@Component`**，也不要注入 Spring Bean。在 `src/main/resources/META-INF/services/io.ontomato.dataengine.dataAdapter.DataAdapterProvider` 中写入提供者全限定名：

```text
io.ontomato.dataengine.dataAdapter.FooAdapterProvider
```

```java
public class FooAdapterProvider implements DataAdapterProvider {

    @Override public String type() { return "foo"; }
    @Override public String label() { return "FooDB"; }
    @Override public boolean requiresJoinFields() { return true; }

    @Override public List<String> connectionFields() {
        return List.of("url", "user", "password");
    }

    @Override public Map<String, String> connectionExamples() {
        return Map.of("url", "jdbc:foo://host:5432/db", "user", "foo");
    }

    @Override public DataAdapter create(DataAdapterConnection connection,
            DataRagConfig config, Map<String, Object> jsonRule) {
        return new FooAdapter(connection, jsonRule);
    }
}
```

契约细节：

- `type()` 是存进 `BusinessConfig.dataAdapter` 的稳定值。发布后绝不改名。多个 `type()` 值可共用一个适配器类（Elasticsearch/OpenSearch）。
- `label()` 是配置下拉框中显示的用户可见名称。
- 当关系用 `fromField`/`toField` 指明引擎的连接字段时，`requiresJoinFields()` 为 `true`（关系型、搜索型）；边是真实关系的图引擎为 `false`。
- `connectionFields()` 只包含 `url`、`company`、`user`、`password`。控制器只读取声明过的字段，未声明的字段会被静默丢弃。
- `connectionExamples()` 提供输入提示，绝不包含密钥。
- `create(...)` 必须把调用方真实的 `jsonRule` 传给适配器。不要按连接缓存适配器，也不要用空规则替代：SQL 适配器从 `jsonRule` 读取 `classDef`。
- 默认的 `create(BusinessConfig, ...)` 选取 `type()` 下保存的连接。只有需要多个连接的类型（多数据源适配器）才覆盖它。

各引擎的连接字段：

| 引擎 | `connectionFields()` |
| --- | --- |
| PostgreSQL、MySQL、SQL Server、Neo4j | `url`、`user`、`password` |
| DuckDB | 仅 `url` |
| Elasticsearch、OpenSearch | `url`、`user`、`password` |
| M3 | `url`、`company`、`user`、`password` |
| 多数据源 | 空；它覆盖 `create(BusinessConfig, ...)` |

### 提供者测试

每个提供者都要有一个小测试，钉住前端消费的元数据：

```java
class FooAdapterProviderTest {
    private final FooAdapterProvider provider = new FooAdapterProvider();

    @Test void metadata() {
        assertEquals("foo", provider.type());
        assertEquals("FooDB", provider.label());
        assertTrue(provider.requiresJoinFields());
        assertEquals(List.of("url", "user", "password"), provider.connectionFields());
        assertEquals("jdbc:foo://host:5432/db", provider.connectionExamples().get("url"));
    }
}
```

## 4. `DataAdapter` 接口

实现每一个方法。只读适配器对每个写方法都抛 `UnsupportedDataAdapterOperationException`；不得留下一个报告成功的空方法。

### 连接、元数据与限制

| 方法 | 契约 |
| --- | --- |
| `Connection openConnection() throws SQLException` | JDBC 连接。非 JDBC 适配器抛 `UnsupportedDataAdapterOperationException`。 |
| `JSONObject testConnection() throws Exception` | 在不碰已保存配置的前提下探测。JDBC 默认用 `DataAdapterConnectionTester`；非 JDBC 用原生探测覆盖。 |
| `boolean timeConditionsAsEpochMillis()` | 默认 `false`：把 DSL 的时间值当作字面量透传。只有存储要求 epoch 毫秒（M3）时才覆盖。 |
| `TimeZone timeConditionZone()` | 仅当上一方法为 `true` 时使用的时区；`null` 表示部署时区。 |
| `String getSampleDataFileName(...)` | 示例数据支持，或抛不支持。 |
| `String querySampleDataByClassName(...)` | 示例数据支持，或抛不支持。 |
| `void validateClassNameFormat(String)` | 拒绝引擎无法引用/大小写折叠的名称。 |
| `void validatePrimaryKeyName(String)` | 拒绝引擎无法作为键的属性。管理端已强制恰好一个 `varchar` 主键；多数适配器此方法为空实现。 |
| `String sandboxClassName(String sandboxId, String className)` | 通过已绑定的 `SandboxTarget` 取物理类名。命名空间参数用于环境导入。 |
| `String sandboxObjectId(String sandboxId, String objectId)` | M3 给 id 加前缀；关系型原样返回。 |
| `boolean requiresSandboxEdgeResource(OntologyRelation relation)` | 声明关系是否需要独立物理载体，由沙箱规划器分配并登记名称。 |
| `List<ConfigurationProblem> validateOntoMap(Map<String,Object> jsonRule)` | 默认返回空。只有组合适配器会施加 ontomap 约束。 |

### 查询

| 方法 | 契约 |
| --- | --- |
| `String executeDsl(String queryJson, String sessionId, DslExecutionMode mode, List<String> generatedMqls)` | 翻译并执行一个 DSL。把生成的原生查询追加到 `generatedMqls`。 |
| `Map<String,Object> query(JSONObject dsl, String sandboxId, String domainId, VectorResourceDao vectorResourceDao, DataRagConfig dataRagConfig)` | 上层使用的对象图路径。语义与 `executeDsl` 相同。 |
| `JSONArray queryVectorAttr(Map<String,Object> classDef, String attrName, String objectId)` | 读取一个向量属性；对象不存在时抛 `IllegalArgumentException`。 |

### 写入

| 方法 | 契约 |
| --- | --- |
| `createNamespace`、`truncateNamespace`、`dropNamespace` | 创建 schema/前缀；清空数据；删除 schema 与数据。校验引擎的响应。 |
| `createClass(String namespace, Map<String,Object> classDef)` | 依 `classDef.className` + `classDef.attrs` 创建表/集合/索引。 |
| `createEdgeType(String namespace, String edgeName)` | 仅对关系边引擎有意义；键字段引擎为空实现。 |
| `insertObjects(String namespace, Map<String,Object> classDef, JSONArray objs)` | 只写已声明且启用的属性。 |
| `updateObjects(String namespace, Map<String,Object> classDef, JSONObject setValues, JSONObject where)` | 拒绝改主键和未知字段。 |
| `deleteObjects(String namespace, Map<String,Object> classDef, JSONObject where)` | 无条件即清空该类。 |
| `createEdge`、`deleteEdge` | 键字段引擎更新 `fromField` 指明的一侧；图引擎创建/删除真实关系。 |

## 5. 读路径：精确的 DSL 与响应

### 请求信封

`queryJson` 是一个 DSL 文档的 JSON **数组**。取下标 0。DSL 在 `answer` 下：

```json
[
  {
    "answer": {
      "steps": [
        {
          "graph": {
            "patterns": [
              {
                "objects": [
                  {
                    "class": "person",
                    "variable": "p",
                    "idx": 0,
                    "conditions": {
                      "properties": {
                        "field": "age",
                        "operator": ">",
                        "value": 18
                      }
                    }
                  },
                  {
                    "class": "org",
                    "variable": "o",
                    "idx": 1
                  }
                ],
                "relationship": [
                  { "from": 0, "to": 1, "type": ["works_at"] }
                ]
              }
            ]
          },
          "output": {
            "fields": [
              { "variable": "p", "field": "name", "as": "name" },
              { "variable": "o", "field": "id", "function": "count", "as": "orgs" }
            ],
            "group_by": {
              "fields": [{ "variable": "p", "field": "name" }],
              "having": [
                { "variable": "o", "field": "id", "function": "count", "operator": ">", "value": 1 }
              ]
            },
            "sort": { "fields": [{ "field": "orgs", "order": "desc" }] },
            "limit": { "count": 100, "offset": 0 }
          }
        }
      ]
    }
  }
]
```

由这个形状推出的规则：

- `objects[].class` 是读路径解析的表/集合名。`variable` 是别名。`idx` 标识对象，供关系端点引用。
- `relationship[].from` 与 `to` 是 `idx` 值，不是类名。`type` 是数组；首项是关系名。`type:["*"]` 在图引擎里表示任意类型。
- 省略 `relationship` 表示单对象查询。
- 两步 DSL 有 `steps[1]`。步骤 0 做投影；步骤 1 在这些投影列上聚合。SQL 把步骤 0 包成子查询；Neo4j 先 `WITH` 再 `RETURN`；ES 做物化。

### 条件

条件树位于 `conditions.properties`：

```json
{ "and": [ {"field":"age","operator":">","value":18},
           {"or": [ {"field":"name","operator":"like","value":"Ada"},
                    {"field":"name","operator":"is","value":null} ]} ] }
```

- `and` / `or` / `not` 是条件对象的数组。
- 叶子是 `{field, operator, value}`。`field` 必填；以字段名为键的条件是非法 DSL，必须抛 `INVALID_GRAMMAR`。
- 运算符恰好是：`=`、`!=`、`like`、`not like`、`>`、`>=`、`<=`、`<`、`between`、`in`、`is`、`is not`。
- `conditions.timeseries` 是本适配器不实现的构造（除非引擎支持，如 M3）。在遍历属性树之前抛 `UNSUPPORTED_CONSTRUCT`。
- `conditions.text.query` 是对所有启用字符串属性的全文快捷方式。实现它或拒绝它；绝不忽略它。
- 按类型渲染：字符串运算符要加引号；数值运算符不加引号；日期/时间戳运算符走引擎的时间字面量助手。适配器无法渲染的（运算符，类型）组合抛 `UNSUPPORTED_OPERATOR_FOR_TYPE`，并指明运算符、字段与类型。

### 输出

- `output.fields[]` 条目：`variable`、`field`、`function`（可选）、`distinct`（可选）、`as`（结果别名）。步骤 1 中没有 `variable` 的字段是表达式。
- `output.group_by.fields[]` 使用 `{variable, field}`；`having[]` 使用 `{variable, field, function, operator, value}`。
- `output.sort.fields[]` 使用 `{field, order}`；`order` 为 `desc`，省略即升序。
- `output.limit` 是 `{count, offset}`。它不是整数。
- `distinct` 作用于它所设置的字段；投影中只有第一个 distinct 字段会被渲染成 `distinct`。

### 示例数据

若适配器声明 `SAMPLE_DATA`，两个方法须遵循同一约定：

- `getSampleDataFileName(sampleDataDirName, className)` 返回 `conf/<sampleDataDirName>/<className>.json`（相对部署目录的路径）。
- `querySampleDataByClassName(className, attrs)` 从类中按 `limit 1` 选出请求的属性，把该行作为 JSON 字符串返回，并把超过 100 字符的字符串值截断为 `前 100 字符 + "..."`。空类返回 `<className> class has no data`。

若引擎无法支持，不要声明 `SAMPLE_DATA`。

### 响应信封

`executeDsl` 返回一个 JSON **数组**：

```json
[
  {
    "answer": [ { "name": "Ada", "orgs": 2 } ],
    "mqls": [ "select ..." ]
  }
]
```

当默认行上限截断了结果时，同一个 answer 对象还带有：

```json
{ "truncated": true, "rowLimit": 20000, "truncationHint": "The result was capped ..." }
```

用 `WriteMapNullValue` 序列化，让 null 属性得以保留。不要返回 `{"data": ...}`，也不要返回裸的行数组。

### 行上限

使用 `DslRowLimit`，不要硬编码 20000：

1. 若终止步骤没有 `output.limit`，套用 `DslRowLimit.defaultRowLimit()` 并记录 `tracker.terminalLimit(cap, true)`；查询 `cap + 1` 行。
2. 若结果超过 `cap` 行，去掉探测行，并在 answer 上设置 `truncated`、`rowLimit` 和 `truncationHint`，同时打一条 WARN 日志。
3. 若存在 `output.limit`，套用 `count`/`offset` 与 `tracker.terminalLimit(count, false)`。只有默认上限才能被上报为截断。
4. 只对终止步骤设上限。内部物化由适配器自身的预算约束，不受 DSL 行上限约束。

### 时间值

- 默认：把 DSL 的时间值按部署时区格式化后作为字面量透传。除非引擎要求，不要转成 epoch 毫秒。
- SQL：`date` 格式化为 `yyyy-MM-dd`，`timestamp` 格式化为 `yyyy-MM-dd HH:mm:ss`。
- 时间列按源文本形式读回（`yyyy-MM-dd` / `yyyy-MM-dd HH:mm:ss`），使返回值能直接再作为条件使用。
- 只有存储语言要求毫秒的引擎（M3）才覆盖 `timeConditionsAsEpochMillis()`/`timeConditionZone()`。绝不靠猜测重新解释既有客户已存储的约定。

### 契约错误

```java
throw new DslContractViolationException(
    DslContractViolationException.Code.UNSUPPORTED_OPERATOR_FOR_TYPE,
    "steps[0].graph.patterns[0].objects[0].conditions.properties",
    "operator 'like' on field 'age' of type 'int' is not supported by FooAdapter");
```

代码：`INVALID_GRAMMAR`、`UNSUPPORTED_CONSTRUCT`、`UNSUPPORTED_OPERATOR_FOR_TYPE`、`UNSUPPORTED_JOIN_ARITY`。`dslPath` 必须指向违规节点。

适配器通常把翻译过程包在 `catch (Exception)` 里。每个这样的块都要把
`catch (DslContractViolationException e) { throw e; }` 放在最前面，否则违规会被压平成
通用的转换错误，规划器就无法重试。

## 5b. 遗留的 `query()` 路径

`query()` 不是 `executeDsl()` 的同义词。它是规划器使用的对象图入口，有自己的流水线。
按以下顺序实现：

1. 把单个 DSL 包进 JSON 数组并用 `WriteMapNullValue` 序列化：
   `JSONArray.of(dsl)`。
2. `DslUtil.normalizeClassNames(dslStr, classDefs)` —— 依据域内的 `classDef` 列表
   解析 DSL 里的类名。
3. 调用 `DslUtil.setConditionTimeColumnToCorrectFormat(...)`，传入 `dslStr`、
   `dataRagConfig.getDslMightTimeFormats()`、`classDefs`、`timeConditionsAsEpochMillis()`、
   `timeConditionZone()` —— 该路径唯一规范化时间条件的地方。这正是适配器不得在 `query()`
   里再次转换的原因。
4. 若 `sandboxId` 非空，给每个 `classDef.className` 加上沙箱 id 前缀，**并且**
   用同样的前缀重写每个 `steps[0].graph.patterns[0].objects[].class`
   （`addSandboxId` 行为）。不要改动调用方的原始 map；复制一份。
5. 调用 `HttpRequestUtil.executeDsl(...)[1]`，参数为 `dataRagConfig`、`this`、`dslStr`、
   `null`、`true`、`jsonRule`、`vectorResourceDao`、`userDataPermission`、
   `DslExecutionMode.OPTIMIZED`、`domainId`，得到 `DslExecutionResult`。
6. 把 `result.data()` 放进返回的 map。若 `result.failed()`，改为放入
   `error = MultiThreadAIChatService.rawErrorText(result.failure().cause())`，而不是抛异常。

因此 `query()` 有**两种**结局：数据 map，或带 `error` 的数据 map。`executeDsl()` 抛异常。
不要把两者合并。

`executeDsl` 的 `mode` 参数选择执行路径（`query()` 用 `OPTIMIZED`）；
`sessionId` 用于日志关联；`generatedMqls` 是适配器追加内容的输出列表。

## 6. 写路径：`jsonRule`、对象与边

`jsonRule` 是域的 ontomap：

```json
{
  "classDef": [
    {
      "className": "person",
      "attrs": [
        { "name": "id", "type": "varchar", "primaryKey": true, "enable": true },
        { "name": "name", "type": "varchar", "enable": true },
        { "name": "age", "type": "int", "enable": true },
        { "name": "bio", "type": "text", "enable": true },
        { "name": "org_id", "type": "varchar", "enable": true }
      ]
    }
  ],
  "relationship_rule": {
    "works_at": { "fromclass": "person", "toclass": "org", "fromField": "org_id", "toField": "id" }
  }
}
```

- `classDef[].className` 是裸类名。读路径通过命名空间/沙箱解析物理名；写路径按裸名查找
  `classDef`。不要把带前缀的名字传给写查找。
- `attrs[]` 使用 `name`、`type`、`primaryKey`、`enable`。类型为 `varchar`、`text`、`int`、
  `long`、`double`、`date`、`timestamp`、`vector`（以及语义层允许时引擎的精确标量名）。
- `relationship_rule` 以关系名建键；每项有 `fromclass`、`toclass`，对键字段引擎还有
  `fromField`/`toField`。图引擎忽略这些字段，字段缺失时也不得失败。

### 命名空间是表名前缀，不是 schema

这是最常见的错误假设。在关系型、搜索型和图适配器中，**命名空间是加在当前 schema 或
数据库中类/表名之前的前缀**。它不是适配器创建的 schema、keyspace 或数据库。

- 对 PostgreSQL、MySQL、SQL Server、DuckDB、Elasticsearch 和 Neo4j，`createNamespace`
  是**空操作**。不要创建 schema 或数据库。
- `truncateNamespace` 读取当前 schema（`SELECT current_schema()`、`SELECT DATABASE()` 或
  `SELECT SCHEMA_NAME()`），列出 `information_schema.tables` 中 `table_type = 'BASE TABLE'`
  的表，并从每个小写名称以该小写命名空间开头的表中删除行。
- `dropNamespace` 做同样的枚举，并删除那些表。
- 沙箱规划器分配物理名。类名通过 `sandboxClassName` 读取，独立边载体通过
  `SandboxTarget.edgeTable(name)` 读取。环境导入沿用适配器的命名空间。
- 默认只有 `n:n` 中间表需要独立沙箱载体。ArangoDB 的原生图关系也需要边集合，由
  `requiresSandboxEdgeResource` 声明，由 `sandboxEdgeArtifact` 交回登记信息，通过
  `dropRecordedResource` 回收。
- `executeDsl` 接收物理类名。`query()` 通过绑定的目标重写逻辑名。

类型映射随方言而变，是契约的一部分，不是实现细节：

| DSL 类型 | PostgreSQL | MySQL | SQL Server | DuckDB |
| --- | --- | --- | --- | --- |
| `varchar` | `varchar(200)` | `varchar(255)` | `nvarchar(255)` | `varchar` |
| `text` | `text` | `longtext` | `nvarchar(max)` | `varchar` |
| `int` | `int4` | `int` | `int` | `integer` |
| `long` | `int8` | `bigint` | `bigint` | `bigint` |
| `double` | `float8` | `double` | `float` | `double` |
| `date` | `date` | `date` | `date` | `date` |
| `timestamp` | `timestamp` | `datetime` | `datetime2` | `timestamp` |
| `vector` | `text` | `longtext` | `nvarchar(max)` | `varchar` |

### 对象：精确配方

**`createClass`**

1. `fullClassName = namespace + classDef.className`。
2. 遍历 `classDef.attrs`；跳过 `enable == false`；跳过引擎支持集合之外的类型；
   用上面的方言表映射每个类型。
3. 生成 `create table <fullClassName> (<field> <type>, ...)`。
4. 在所有 SQL 适配器里，向量都按 text 存储。

**`insertObjects`**

1. `inSandbox = namespace != null && !namespace.isBlank()`；
   `fullClassName = inSandbox ? namespace + classDef.className : classDef.className`。
2. 用**已启用**且类型受支持的属性构建字段列表；记录 `primaryKey` 属性的下标。
3. 没有主键就抛异常。对象的主键值为 null/空就抛异常：
   `The insert statement must contain the primary key [<pk>] field`。
4. 只写这些字段；`null` 保持 `null`；字符串转义单引号；日期/时间戳经 `toSqlValue`
   使用 `yyyy-MM-dd` / `yyyy-MM-dd HH:mm:ss`。
5. 执行批处理；暴露引擎的错误，不要吞掉。

**`updateObjects`**

1. 同样的 `inSandbox`/`fullClassName` 规则。
2. 拒绝 `setValues` 中的主键键名，以及任何不在启用属性中的键。
3. 用与读路径相同的条件语法（`generateWhere` / `buildWhere`）构建 WHERE，并使用
   属性类型表，使字面量引号正确。
4. 日期/时间戳用同样两种格式；不做 epoch 转换。
5. 更新零行是合法结果；除非调用契约另有要求，不要把它变成错误。

**`deleteObjects`**

1. 同样的 `inSandbox`/`fullClassName` 规则。
2. `where == null` 或为空即删除该类所有行。
3. 否则用相同的条件语法构建 WHERE。

**`createEdge` / `deleteEdge`**

1. 按关系名从 `relationship_rule` 解析规则。
2. `createEdge` 更新由 `sourceObjId` 标识的源表行，把 `fromField` 设为 `targetObjId`；
   `deleteEdge` 在精确的这对对象范围内清空该字段。
3. 更新谓词是源主键，不是 `toField`；使用规则里的字段名。
4. 驱动报告受影响行数时，校验该计数。删除不存在的边是幂等的；创建指向缺失行的边是
   丢失的写入，应当暴露出来。

### 边

**键字段引擎**（关系型、搜索型）：

- 关系存为源侧的一个字段（`fromField`），指向目标键（`toField`）。
- `createEdge`：更新由源 id 标识的源行，把 `fromField` 设为目标 id（或更新 schema 指明的一侧）。
- `deleteEdge`：在精确的这对对象范围内清空该字段。
- `requiresJoinFields()` 为 `true`；不要声明 `RELATIONSHIP_EDGES`。

**关系边引擎**（图）：

- `createEdge` 创建真实边；`deleteEdge` 删除它。
- `fromField`/`toField` 被忽略；不带它们的关系定义也是合法的。
- `requiresJoinFields()` 为 `false`；声明 `RELATIONSHIP_EDGES`；在测试中覆盖 `seedEdges()`。

### 向量

向量属性是一个 text 列，存放 `[{"path":"...","text":"..."},...]`。普通插入/更新路径不写它；
`appendVector`/`updateVector`/`deleteVector` 调用 `queryVectorAttr` 后把文本写回。保持 JSON
数组格式精确；null/空读取为空数组。

## 7. 非 JDBC 引擎

### Elasticsearch 与 OpenSearch

一个适配器、两个类型、一个方言对象。`EsAdapterProvider` 是抽象类，
`ElasticsearchAdapterProvider` 与 `OpensearchAdapterProvider` 子类钉住方言。
`EsDialect` 拥有全部差异：

| 关注点 | Elasticsearch | OpenSearch |
| --- | --- | --- |
| 打开 PIT | `POST /<index>/_pit` | `POST /<index>/_search/point_in_time` |
| PIT id 键 | `id` | `pit_id` |
| 关闭 PIT | `DELETE /_pit` body `{"id": ...}` | `DELETE /_search/point_in_time` body `{"pit_id": [...]}` |
| 排序 tiebreaker | `_shard_doc`，或在 `_shard_doc` 不可用时用 keyword 主键 | keyword 主键（旧版本拒绝 `_shard_doc`） |

实现规则：

- `index.max_result_window`（默认 10000）低于引擎行上限。用 PIT + `search_after`；
  深分页绝不用 `from`/`size`。
- `_shard_doc` 是官方 tiebreaker，但旧版 ES 没有它（7.10.2 是已知案例）。按集群 URL + 方言
  探测一次；在精确的 "No mapping found for [_shard_doc]" 错误上，回退到可排序的 `keyword`
  主键并缓存该能力。不要每个 400 都重试。
- 用 `ontomato.es.maxMaterialize`（默认 100000）限制 join 物化，超出时抛清晰错误。小侧优先
  用 `terms` 下推；仅在回退时使用有界的应用侧哈希 join；聚合流式处理。
- 多跳/变长关系在首版范围之外；一跳在范围内。
- `truncateNamespace`/`dropNamespace` 按前缀枚举索引并删除；不要假设引擎有 schema。
- `createClass` 创建带显式 mapping 的索引；id 与 join 键用 keyword 字段。

#### 具体的 PIT / 回退算法

1. 从 `classDef` 解析类主键；用 `_field_caps` 确认它是 `keyword` 字段。若不是，
   `_shard_doc` 失败就没有安全回退——抛清晰错误。
2. 为索引打开 PIT，`keep_alive=1m`；使用 `EsDialect.openPitPath` 与 `parsePitId`。
3. 第一页：`sort = EsDialect.pitSort(null)`（ES 用 `_shard_doc`；OpenSearch 用主键）。
4. 在 body 精确包含 `No mapping found for [_shard_doc]` 的 `HTTP 400` 上，把该集群
   URL + 方言标记为无 `_shard_doc`，**重新打开 PIT**，并用 `EsDialect.pitSort(primaryKey)`
   重试同一页。不要重新抛出探测错误。
5. 其他任何 400 都是真实错误：带 body 重新抛出。
6. 把该能力缓存在以 URL + 方言为键的静态 `ConcurrentHashMap` 中；后续查询跳过失败的探测。
7. 用 `search_after` 翻页；到请求条数或空页停止；始终在 `finally` 里关闭 PIT。

#### Join 预算流水线

1. 单对象：一次 `_search`，条件为 `bool`。
2. join 之前，对每侧 `_count` 估算基数。
3. join 按小侧优先排序；在小侧建哈希集合。
4. 若小侧能装进 `index.max_terms_count`（默认 65536），把 `terms` 下推进大侧，避免物化它。
   否则使用有界的应用侧哈希 join。
5. 物化行预算为 `ontomato.es.maxMaterialize`（默认 100000）。超出即清晰错误，绝不 OOM。
6. 聚合流式：只持有分组键与累加器，不持有全部行。
7. 多跳关系在 v1 里是一跳；其他情况为 `UNSUPPORTED_CONSTRUCT`。

### Neo4j

- `openConnection()` 抛异常；`testConnection()` 执行 `RETURN 1` 与 `CALL db.labels()`，返回
  目录式报告（`kind`、`databaseProduct`、`catalog`、`schema`、`tables`、`elapsedMs`）。
- 类映射为节点标签，对象映射为节点，关系映射为真实边。
- 读路径：每个对象成为一个节点模式；每条关系成为一段有向路径；共享中心的星形复用同一变量。
  `type:["*"]` 是任意类型；多个类型用 `-[:a|b*min..max]->`；`max_hops = -1` 上限为 10。
- 两步：步骤 0 输出 `MATCH ... WHERE ... WITH <projected aliases>`，步骤 1 输出
  `RETURN <aggregation> [ORDER BY] [SKIP/LIMIT]`。在步骤 0 用 `RETURN` 会丢失投影。
- 限制物化（`ontomato.neo4j.maxMaterialize`，默认 100000）；宁可抛异常，也不要把巨大结果
  载入堆。
- `insertObjects` 只写 `classDef` 属性；没有单独的边列。
- 能力：`FULL` 减 `JDBC_CONNECTION`，加 `RELATIONSHIP_EDGES`（以及 `SAMPLE_DATA`、
  `EDGE_CRUD`、`GRAPH_QUERY`、`VECTOR_ATTR`）。
- 关系细节：`type` 可含多个名字。单个类型渲染为 `-[:a]->`，多个为 `-[:a|b]->`，`["*"]`
  为 `-[]->`（任意类型）。`min_hops`/`max_hops` 默认 1；`max_hops = -1` 变成 `*min..10`
  （`MAX_HOPS = 10`）。
- 星形模式共享中心变量：第一次出现带标签，后续出现只复用变量、不重复标签。
- 标签：类名就是标签；命名空间通过沙箱命名助手施加，而不是 `_ns` 属性。不要发明基于属性的
  命名空间。
- 两步：步骤 0 用 `WITH` 投影别名；步骤 1 用 `RETURN` 聚合。步骤 1 中，若字段的 `variable`
  等于中间对象名，渲染前要去掉该前缀。

### M3

- 类名是路径（`/<ns>/<class>`）；`createClass` 之前父命名空间必须存在。
- 读取要求 `output.to_user = true`；否则响应是 `status: ok` 且 `answer: null`。
- 对象 id 在读时带命名空间前缀；在测试里规范化。
- `dropNamespace` 与 `createEdge` 可能报告成功却什么都没做（有数据时 drop，或写进未声明的
  关系字段）。回读并把不一致当作缺陷。
- `timeConditionsAsEpochMillis()` 为 `true`；定义时区。
- 能力：`FULL` 减 `JDBC_CONNECTION` 与 `EDGE_CRUD`；`sourceRendersTimeseries()` 为 `true`。
- 行上限仍必须施加并上报。

## 7b. 边测边写：真实循环

编译只能证明签名。它不能证明引擎按 DSL 的语义存储、过滤、连接并返回。因此适配器工作是
**边测边写**，而不是先写完再测。共享契约套件是可执行规格；适配器是被测变量。

### 循环：一次一个垂直切片

**0. 先在 Java 之外证明引擎。** 启动容器或连到外部实例，然后用原生客户端（`psql`、
`mysql`、`sqlcmd`、`cypher-shell`、`curl`）建一张表或索引，插入一行再读回。若这一步失败，
停下：那是基础设施、凭据、网络或驱动问题，不是适配器代码。记录确切的镜像与版本。

**1. 让套件可运行。** 实现提供者、构造器、`openConnection`/`testConnection`、`namespace()`
与 `classDef()`。只跑连接探测（非 JDBC 引擎可跳过）。探测通过是第一份证据，不是形式。

**2. 构建第一个读切片。** 实现 `createNamespace`、`createClass`、`insertObjects` 和一个简单的
单类 DSL 读。只跑那个方法：

```bash
./mvnw -pl packages/data-adapters/foo -am test \
  -Dtest=FooAdapterTest#readSimpleSelect -Dsurefire.failIfNoSpecifiedTests=false
```

在第一个真实行返回之前，不要实现整个 DSL。一条能返回真实数据的窄路径，胜过十个桩。

**3. 按测试组扩展读路径。** 加一组，跑它，再跑整个类以捕捉回归：

1. 条件：`=`、`!=`、比较、`in`、`between`、`like`、`is null` -> `and`/`or`/`not`
   嵌套 -> `text` -> `timeseries` 拒绝；
2. 输出：fields -> `group_by`/`having` -> `sort` -> `limit` -> `distinct` -> 两步；
3. join：两个类 -> 三个类 -> 共享中心的星形。

**4. 然后是写路径。** 命名空间生命周期 -> 对象 CRUD -> 边。通过
`selectAll`/`countRows`/`countMatching` 断言行，而不只是"没有异常"。报告成功却什么都没写的
写入，是适配器的经典 bug。

**5. 只有对应测试通过才打开能力。** 从 `READ_ONLY` 或最小的诚实集合开始。CRUD 组绿了再加
`OBJECT_CRUD`，边绿了加 `EDGE_CRUD`，join 绿了加 `GRAPH_QUERY`，向量绿了加 `VECTOR_ATTR`。
为了"看看会怎样"而声明 `FULL`，只会得到一整套红测试，它什么都说明不了。

**6. 最后加引擎专属测试。** 协议、方言、规模边界与能力探测，放在共享语义绿了之后。共享套件
不证明你的 HTTP/Bolt/JDBC 协议。

**7. 清理。** 删除命名空间，移除容器与镜像。后续运行不得继承本次的状态。

### 运行节奏

- 一个方法 -> 一个类 -> 模块 -> reactor。单个方法还红时，绝不要直接跳到 reactor。
- 改完共享助手（条件、字面量、类型表）后，重跑整个类，而不只是你正在修的方法。
- 慢引擎：用 `-Dtest=FooAdapterTest#method` 在后台跑目标方法并轮询。M3 全套约 11 分钟；
  轮询后立刻看不到报告，不代表进程已死。
- 读 `target/surefire-reports/TEST-*.xml` 获取真相。报告 run/failures/errors/skips。

### 调试阶梯：失败通常意味着什么

| 症状 | 第一假设 | 检查 |
| --- | --- | --- |
| 所有测试都在 setup 失败 | 基础设施，不是适配器 | 原生客户端、URL、凭据、驱动、镜像 |
| 只有连接探测失败 | 探测/URL/版本 | `testConnection()` 报告、引擎根响应 |
| `namespaceLifecycle` 失败 | 前缀或 DDL | `current_schema()`/`DATABASE()`/`SCHEMA_NAME()`、表名前缀 |
| `insertAllScalarTypesRoundTrip` 失败 | 类型表或字面量 | 生成的 DDL/DML、方言类型表 |
| `insertEscapesSingleQuotes` 失败 | 引号处理 | 发给引擎的精确字面量 |
| `updateWhere*`/`deleteWhere*` 失败 | 条件构建器漂移 | 读与写构建器产出不同 SQL |
| 单类读通过、join 失败 | join 方向/别名前缀 | `fromField`/`toField`、类名前缀、别名 |
| 边测试失败 | 边表示/能力 | 键字段 vs 关系、`RELATIONSHIP_EDGES` |
| 时间测试失败 | 字面量格式或时区 | `yyyy-MM-dd[ HH:mm:ss]`、读回形式、epoch 标志 |
| `omittedLimitIsCapped...` 失败 | `DslRowLimit` 未接线 | `cap + 1`、去掉探测行、answer 键 |
| 契约拒绝测试看到通用异常 | `catch` 压平 | 首先重新抛出 `DslContractViolationException` |
| 结果依赖测试顺序 | 共享命名空间/状态 | 唯一命名空间、清理、不用固定表名 |
| 套件通过但真实调用失败 | 信封或 `query()` 流水线 | JSON 数组、`answer`、类名规范化、沙箱重写 |

### 不要作弊

- 不要为了让适配器通过而弱化断言或改共享套件。若套件有错，带证据、有意识地修共享契约，
  并重跑所有适配器。
- 不要对不支持的构造返回空结果。抛出带位置的违规。
- 不要因为方法存在就声明能力。要因为测试通过才声明。
- 若某测试看起来不对，先用原生客户端复现行为，再改任何一侧。然后判断：适配器 bug、夹具 bug，
  还是契约缺口。
- 零行也通过的测试不算通过。断言行数以及至少一个值。

### 要留下的证据

对每个引擎记录：镜像与版本；Surefire 计数；困难场景（join、两步、时间、`like`、行上限）生成的
原生查询；以及你不得不调试的任何失败所对应的引擎原始响应。这既让下一个适配器更快，也让
"完成"声明可被复核。

### 实操笔记

- **20/80 法则是真的。** 连接、一张表、一次插入、一次查询占前 ~20% 的时间。时间类型、
  `like` 转义、行上限、两步聚合、边方向与带类型的契约错误占另外 ~80%。
- **静默失败是常态。** 200 状态但零行、元数据标签大小写变化、类名前缀只在一个路径施加、
  join 写错侧。断言值，而不只是状态。
- **调原生查询，不调栈。** 记录或收集生成的 SQL/Cypher/JSON，用原生客户端跑。多数适配器
  bug 在那里几秒就现形；Java 栈通常只指向包装层。
- **第一天就用真引擎。** mock 和编译不会告诉你 MySQL 的 `TABLE_NAME` 是大写、ES 7.10 缺
  `_shard_doc`，或 M3 会返回成功负载却没写边。
- **一个垂直切片胜过大片桩。** 返回空的一半实现方法比显式抛异常更糟：前者看起来像可用功能，
  后者说真话。
- **慢引擎需要不同节奏。** 对 M3，一次跑一个方法，放后台，轮询报告。不要把沉默当死亡，
  也不要对同一个慢实例并行开五个套件。
- **给单个失败设时限。** 两个假设都失败后，停止改 Java，用原生客户端复现。第三个猜测通常
  是错的。
- **引擎怪癖会复发。** 学到就立刻记下（下面的陷阱清单就是为此存在）；它们会在下一个适配器、
  下一次升级和下一个客户环境里回来。
- **最后 10% 是契约卫生。** 带类型的错误、行上限、时间读回与"不支持就抛"不是抛光；
  它们正是防止生产里出现自信的错误答案的东西。

## 8. 单元测试：共享契约套件

每个适配器测试都继承 `AbstractDataAdapterTest`。你提供环境与夹具；套件提供语义。

```java
class FooAdapterTest extends AbstractDataAdapterTest {

    private static final String EXTERNAL_URL = System.getenv("ONTOMATO_TEST_FOO_URL");
    private static String url;
    private final String ns = "it_" + System.nanoTime() + "_";

    @BeforeAll
    static void startDatabase() {
        if (EXTERNAL_URL != null) {
            url = EXTERNAL_URL;
            return;
        }
        assumeTrue(dockerAvailable(),
                "Docker is not running and ONTOMATO_TEST_FOO_URL is not set; skipping Foo contract tests");
        // start the engine's Testcontainers container, assign url/user/password
    }

    @Override protected DataAdapter newAdapter(JSONObject jsonRule) {
        DataAdapterConnection c = new DataAdapterConnection();
        c.setUrl(url);
        c.setUser(user);
        c.setPassword(password);
        return new FooAdapter(c, jsonRule);
    }

    @Override protected Set<DataAdapterCapability> capabilities() {
        return DataAdapterCapability.FULL;
    }

    @Override protected String namespace() { return ns; }
    @Override protected String primaryKey() { return "id"; }

    @Override protected JSONObject classDef() {
        JSONObject def = new JSONObject();
        def.put("className", "person");
        JSONArray attrs = new JSONArray();
        attrs.add(attr("id", "varchar", true));
        attrs.add(attr("name", "varchar", false));
        attrs.add(attr("bio", "text", false));
        attrs.add(attr("age", "int", false));
        attrs.add(attr("score", "long", false));
        attrs.add(attr("height", "double", false));
        attrs.add(attr("birthday", "date", false));
        attrs.add(attr("created_at", "timestamp", false));
        def.put("attrs", attrs);
        return def;
    }

    @Override protected JSONArray testObjects() { return /* five rows */; }
    @Override protected List<JSONObject> graphClassDefs() { return /* three classes */; }
    @Override protected JSONObject relationshipRule() { return /* relation -> fromclass/toclass/fromField/toField */; }
    @Override protected Map<String, JSONArray> graphSeed() { return /* per class rows */; }
    // Relationship-edge adapter only:
    @Override protected List<SeedEdge> seedEdges() {
        return List.of(new SeedEdge("works_at", 0, "p1", 1, "c1"));
    }
}
```

夹具契约：

- `namespace()` 必须每个测试实例唯一（`"it_" + System.nanoTime() + "_"`），不能是固定字面量。
  套件自己创建并删除表。
- `classDef()` 使用 `className` + `attrs`；一个主键（`varchar`）和适配器支持的每种标量各一个
  属性。套件**没有** `attr(...)` 助手：`PostgreAdapterTest` 自己定义了
  `private static JSONObject attr(String name, String type, boolean primaryKey)`，设置
  `name`、`type`、`primaryKey` 和 `enable: true`。把这个助手复制进你的测试。
- `testObjects()` 必须包含 null 字符串、带引号的字符串、每种标量类型、一个日期和一个时间戳。
  不要自己随意造行：套件硬编码了期望值。直接复制 `PostgreAdapterTest.testObjects()` 与
  `graphSeed()`，只改引擎相关钩子。具体来说，套件断言唯一的 `Alice` 和 `age = 30` 的 `Bob`；
  图夹具在第一个类里有四个人（`Alice`/`Bob` 在第一个 org，另两个在第二个），这样过滤掉
  `Alice` 后 group-by 断言仍能看到 `o1=1, o2=2`。
- `graphClassDefs()` 是按 `person → org → project` 顺序的三个类。`graphSeed()` 为键字段适配器
  携带填好的 join 字段。关系边适配器返回不带 `fromField`/`toField` 的 `relationshipRule()`，
  并覆盖 `seedEdges()`。
- `graphClassDefsWithTime()`、`firstRelation()`、`secondRelation()`、`graphRule()`、
  `prefixedGraphRule()` 和 `seedGraph()` 由套件提供；不要重复实现。
- 缺 Docker/外部 URL 是**跳过**，绝不是失败。

能力集合：

| 类型 | 能力 |
| --- | --- |
| 完整关系型 | `DataAdapterCapability.FULL` |
| 只读关系型 | `READ_ONLY`（`JDBC_CONNECTION`、`READ_QUERY`、`SAMPLE_DATA`） |
| Neo4j | `FULL` − `JDBC_CONNECTION` + `RELATIONSHIP_EDGES` |
| Elasticsearch/OpenSearch | `FULL` − `JDBC_CONNECTION`（无 `RELATIONSHIP_EDGES`） |
| M3 | `FULL` − `JDBC_CONNECTION` − `EDGE_CRUD`；`sourceRendersTimeseries() = true` |

在共享套件之外，为协议行为、方言差异、规模边界与能力探测添加适配器专属测试。套件证明语义；
它不证明你的协议。

### 测试基础设施钩子

`READ_ONLY` 并不会让套件变成只读。每个 `READ_QUERY` 测试在查询前都会调用 `seedGraph()`，而
`seedGraph()`/`dropGraph()` 使用 `createClass`、`insertObjects`、`createEdge` 和
`dropNamespace`。因此，拒绝写操作的适配器会在第一个读断言之前就失败。

- **只读关系型（Oracle/DB2/DM）。** 在适配器之外预置图里的表和行，覆盖 `seedGraph()` 让它
  直接返回适配器而不写数据，并覆盖 `dropGraph()` 只清理测试自己拥有的东西。不要声明了
  `READ_QUERY` 却依赖默认的写入式初始化。
- **非 JDBC（Neo4j/Elasticsearch/M3）。** `selectAll()` 与 `countRows()` 通过
  `openConnection()` 读取；用引擎原生读 API 覆盖这两个方法。`M3AdapterTest`、
  `Neo4jAdapterTest` 和 `EsAdapterTest` 是参考实现。
- 能力要等对应测试组变绿后再开启；声明了却未被测试的能力比没有更糟。

### 测试环境矩阵

| 引擎 | 外部 URL 覆盖 | 容器镜像 |
| --- | --- | --- |
| PostgreSQL | `ONTOMATO_TEST_PG_URL`、`_USER`、`_PASSWORD` | `postgres:16-alpine` |
| MySQL | `ONTOMATO_TEST_MYSQL_URL`、`_USER`、`_PASSWORD` | MySQL 8 |
| SQL Server | `ONTOMATO_TEST_MSSQL_URL`、`_USER`、`_PASSWORD` | `mcr.microsoft.com/mssql/server` |
| DuckDB | 内嵌文件；无外部 URL | 无 |
| Neo4j | `ONTOMATO_TEST_NEO4J_URL`、`_USER`、`_PASSWORD` | `neo4j:5.26.0` |
| Elasticsearch | `ONTOMATO_TEST_ES_URL`、`_USER`、`_PASSWORD` | `ONTOMATO_TEST_ES_IMAGE`（默认 ES 9.x） |
| OpenSearch | 同一组 ES 变量 + `ONTOMATO_TEST_ES_DIALECT=opensearch` | OpenSearch 2.19 |

SQL Server 测试的 JDBC URL 需要 `encrypt=false;trustServerCertificate=true`。DuckDB 使用
`jdbc:duckdb:/absolute/path/file.duckdb`（裸路径会报 `No suitable driver`）。

命令：

```bash
# 单个适配器及其依赖（默认）
./mvnw -pl packages/data-adapters/foo -am test -Dtest=FooAdapterTest \
  -Dsurefire.failIfNoSpecifiedTests=false

# 只跑该适配器模块的全部测试：先安装依赖，再不带 -am 运行
./mvnw -pl packages/data-adapters/foo -am install -DskipTests
./mvnw -pl packages/data-adapters/foo test

# 外部引擎
ONTOMATO_TEST_FOO_URL=... ONTOMATO_TEST_FOO_USER=... ONTOMATO_TEST_FOO_PASSWORD=... \
./mvnw -pl packages/data-adapters/foo -am test -Dtest=FooAdapterTest \
  -Dsurefire.failIfNoSpecifiedTests=false
```

不要直接跑 `./mvnw -pl packages/data-adapters/foo -am test`：`-am` 会构建依赖，**也会运行上游
模块的测试**，这些测试可能访问数据库、模型或外部服务。上面的筛选形式仍会构建上游模块，但
在上游运行零个测试；`failIfNoSpecifiedTests=false` 防止那些模块因“No tests were executed”而失败。

企业仓没有 Maven wrapper；用公共 wrapper 加 `-f` 指向企业 pom。计数读
`target/surefire-reports/TEST-*.xml`。报告 `tests run / failures / errors / skipped`；
解释每一次跳过。

## 9. 前端配置

配置页面完全由元数据驱动。新增适配器**不需要改 Vue**。

下列路径相对于前端部署基础地址的 `/api/data-query`，例如 `GET <envUrl>/api/data-query/businessConfig/dataAdapters`。企业部署使用目标域已有授权身份的 `tk` 请求头；本开发包不提供登录命令，缺少凭据时先取得所需访问条件。

| 端点 | 用途 |
| --- | --- |
| `GET /businessConfig/dataAdapters` | 返回 `{currentType, adapters:[{type,label,requiresJoinFields,fields,examples}]}` |
| `POST /businessConfig/useDataAdapter` | 为选中类型保存 `{type,url,company,user,password}`；只读取声明过的字段 |
| `POST /businessConfig/testDataAdapter` | 用提交值构建一次性适配器，返回 `testConnection()` 的 `data` |

页面如何使用你的提供者元数据：

- `BusinessConfig.vue` 用 `label` 填充适配器下拉框，并显示已保存的类型。
- `DataAdapterConfigCard.vue` 为 `fields` 中每项渲染一个输入，`examples` 作提示，
  `requiresJoinFields` 控制关系字段指引。
- `adapterDisplay`（`labelWidth`、`urlSpan`、`credentialSpan`）是版本级布局属性；
  不要添加逐适配器的布局代码。
- `testConnection()` 驱动“测试连接”结果面板。响应由 `packages/contracts/src/data-adapters.ts`
  的 `dataAdapterTestResultSchema` 校验，它是按 `kind` 区分的 discriminated union；
  `BusinessConfig.vue` 对任何其他形状返回 `dataAdapterInvalidReport`。必须严格返回下面两种
  形状之一。

  目录式数据源（JDBC、图）：
  ```json
  {"kind":"catalog","elapsedMs":12,"databaseProduct":"PostgreSQL","databaseVersion":"16.3",
   "driverName":"PostgreSQL JDBC Driver","driverVersion":"42.7.3","catalog":"app","schema":"public",
   "tables":[{"name":"person","type":"TABLE"}]}
  ```

  搜索式数据源（Elasticsearch/OpenSearch）：
  ```json
  {"kind":"search","elapsedMs":9,"databaseProduct":"Elasticsearch","databaseVersion":"9.0.1",
   "clusterName":"docker-cluster","indices":["person","org"]}
  ```

  搜索形状**没有** `driverName`、`catalog`、`schema` 或 `tables`；`databaseVersion` 与
  `clusterName` 可以为 `null`。JDBC 测试器已经产出目录形状。

UI 检查清单：

- `type` 稳定且小写；`label` 可读且不重复。
- `connectionFields` 恰好覆盖输入必须收集的内容；没有隐藏字段。
- `connectionExamples` 真实可信且不含凭据。
- 对搜索引擎，返回 `kind:"search"` 和 `indices`（不是 `tables`）；面板有单独的搜索分支。
- 对图引擎，`CALL db.labels()` 提供表清单。
- 不在 `BusinessConfig.vue` 或 `DataAdapterConfigCard.vue` 里加适配器专属分支。

## 10. 实操笔记与陷阱

- **DSL 根**：`answer.steps`、`graph.patterns[0]`、`objects[].variable`、关系的 `from`/`to`
  下标、`type` 数组。请求是数组。
- **响应**：`[{answer, mqls, truncated?, rowLimit?, truncationHint?}]`，`WriteMapNullValue`。
- **`catch` 压平**：始终先重新抛出 `DslContractViolationException`。
- **`information_schema` 标签**：MySQL/SQL Server 返回 `TABLE_NAME`；别名成小写
  `table_name`，否则循环静默什么都不做。
- **读写类名**：读路径用解析后的物理名；写路径按裸类名查找 `classDef`。混用会静默找不到。
- **`like`**：值里没有通配符时，读路径会补 `%...%`；写路径的 `buildWhere` 不会。与套件对齐。
- **`distinct`**：只有第一个 distinct 投影字段会被渲染成 `distinct`。
- **行上限**：只限终止步骤，`cap+1` 探测，上报 `truncated`；显式 limit 不是截断。
- **时间**：默认字面量；文本读回；只有 M3 用 epoch 毫秒；DuckDB `INT32` 溢出与 GaussDB
  毫秒当秒是已知失效模式。
- **陈旧测试类**：删除测试源后，它的 `.class` 仍留在 `target/test-classes`；移动/删除测试后
  执行 `rm -rf target`。
- **被掩码的值**：生成大段 Java 后 grep `***`；被掩码成密钥形状的字面量会变成编译错误。
- **`-pl` 不带 `-am`**：父 pom 用 `${revision}`；始终带 `-am`。
- **`-Dtest` 配 `-am`**：加上 `-Dsurefire.failIfNoSpecifiedTests=false`。
- **镜像仓库**：开发网络访问不到 Docker Hub；PostgreSQL/MySQL/Neo4j 用
  `docker.m.daocloud.io`，Elasticsearch 用 `docker.elastic.co`，SQL Server 用
  `mcr.microsoft.com`。测试后移除容器与镜像。
- **长跑看起来像死了**：轮询后立刻没有 Surefire 报告，不代表进程被杀。等完成再读 XML。
- **M3**：`to_user=true`；先建父命名空间；drop/createEdge 可能报告成功却什么都没做；
  id 带前缀。
- **ES**：PIT + `search_after`；`_shard_doc` 能力探测与 keyword 回退；OpenSearch 的 PIT
  路径/id/关闭 body 不同；`max_result_window` 是 10000。
- **Neo4j**：每条关系一段有向路径；步骤 0 用 `WITH`；`max_hops=-1` 上限为 10。
- **多数据源**：从 `BusinessConfig` 路由，用调用方真实的 `jsonRule` 构建委托，只路由步骤 0，
  跨源 join 以 `UNSUPPORTED_CONSTRUCT` 拒绝，读写时重写物理边名。

## 11. 评审门禁

- [ ] 打包为独立插件子目录 `<name>/`（适配器 JAR + 对应 JDBC 驱动 JAR）以放入 `backend_data/adapters/<name>/`，不改动产品仓 POM 或镜像构建脚本。
- [ ] 提供者通过 `META-INF/services/io.ontomato.dataengine.dataAdapter.DataAdapterProvider` 登记（无 `@Component`），且 `META-INF/MANIFEST.MF` 声明与 `DataAdapterPluginApi.VERSION` 一致的 `OntoPlato-Adapter-Api-Version`。
- [ ] 仅以 `provided` 范围依赖产品声明的适配器公开契约类及运行期提供的 `fastjson2`/`slf4j`，不依赖内部 Service/Controller 或 Spring Bean。
- [ ] `type()` 稳定；提供者测试断言 type/label/join-fields/fields/examples。
- [ ] 提供者 `create` 转发真实的 `jsonRule`。
- [ ] 每个 `DataAdapter` 方法已实现，或抛出带类型的不支持错误。
- [ ] 请求信封、步骤形状、条件、运算符、输出与响应信封符合上面的契约。
- [ ] 契约异常能穿过 `catch`；未知运算符/字段/timeseries 被拒绝。
- [ ] 终止行上限使用 `DslRowLimit` 并上报 `truncated`。
- [ ] 时间值默认用字面量，并有文本读回。
- [ ] 一种边表示，并通过能力声明；关系边适配器忽略 `fromField`/`toField` 并覆盖
      `seedEdges()`。
- [ ] 写路径只写已声明属性，并拒绝主键/未知字段更新。
- [ ] 契约套件对真实引擎跑过；计数已记录；跳过已解释。
- [ ] 能力是一次开一组、且各自测试通过后才打开；每个红测试都已关闭或记录在案。
- [ ] 困难场景（join、两步、时间、`like`、行上限）已检查生成的原生查询与引擎原始响应。
- [ ] 提供者元数据足以支撑配置页面；未改 Vue。
- [ ] 适配器专属测试覆盖协议、方言与边界。

## 附录 A：Java API 表面（逐字照抄）

上面的语义契约不足以编译。以下是新适配器必须实现的精确声明。项目在手时，这些是唯一值得
打开看签名文件；不要从兄弟适配器反向推断。

### 包

| 类型 | 包 |
| --- | --- |
| `DataAdapter`、`DataAdapterProvider`、`DataAdapterConnection`、`DslRowLimit`、`DslContractViolationException`、`UnsupportedDataAdapterOperationException`、`ConfigurationProblem`、`DslExecutionMode` | `io.ontomato.dataengine.dataAdapter` |
| `BusinessConfig`、`DataRagConfig` | `io.ontomato.dataengine.config` |
| `VectorResourceDao` | `io.ontomato.dataengine.dao` |
| `DslExecutionResult` | `io.ontomato.dataengine.bean` |
| `DslUtil`、`HttpRequestUtil` | `io.ontomato.dataengine.util` |
| `UserDataPermission` | `io.ontomato.dataengine.service.sys.bean.permission` |
| `MultiThreadAIChatService` | `io.ontomato.dataengine.service.ai` |
| `AbstractDataAdapterTest`、`DataAdapterCapability` | `io.ontomato.dataengine.dataAdapter.test` |

### `DataAdapter`

```java
public interface DataAdapter {
    Connection openConnection() throws SQLException;
    default JSONObject testConnection() throws Exception;
    default boolean timeConditionsAsEpochMillis();
    default TimeZone timeConditionZone();

    String executeDsl(String queryJson, String sessionId, DslExecutionMode mode,
            List<String> generatedMqls) throws Exception;
    String getSampleDataFileName(String sampleDataDirName, String className);
    String querySampleDataByClassName(String className, List<String> attrs);
    void validateClassNameFormat(String className) throws Exception;
    void validatePrimaryKeyName(String attrName) throws Exception;

    void createNamespace(String namespace);
    void truncateNamespace(String namespace);
    void dropNamespace(String namespace);
    void createClass(String namespace, Map<String, Object> classDef);
    void createEdgeType(String namespace, String edgeName);
    void insertObjects(String namespace, Map<String, Object> classDef, JSONArray objs) throws Exception;
    void updateObjects(String namespace, Map<String, Object> classDef, JSONObject setValues,
            JSONObject where) throws Exception;
    void deleteObjects(String namespace, Map<String, Object> classDef, JSONObject where) throws Exception;
    void createEdge(String namespace, String relationName, String sourceClassName,
            String sourceObjId, String targetClassName, String targetObjId) throws Exception;
    void deleteEdge(String namespace, String relationName, String sourceClassName,
            String sourceObjId, String targetClassName, String targetObjId) throws Exception;

    Map<String, Object> query(JSONObject dsl, String sandboxId, String domainId,
            VectorResourceDao vectorResourceDao, DataRagConfig dataRagConfig) throws Exception;
    JSONArray queryVectorAttr(Map<String, Object> classDef, String attrName,
            String objectId) throws Exception;
    String sandboxClassName(String sandboxId, String className);
    String sandboxObjectId(String sandboxId, String objectId);
    default List<ConfigurationProblem> validateOntoMap(Map<String, Object> jsonRule);
}
```

`DataAdapter` 上**没有** `appendVector`/`updateVector`/`deleteVector` 方法。那些是
服务层的写操作；适配器只暴露 `queryVectorAttr` 以及服务使用的普通
`updateObjects`/`deleteObjects`。

### `DataAdapterProvider`

```java
public interface DataAdapterProvider {
    String type();
    String label();
    boolean requiresJoinFields();
    List<String> connectionFields();
    Map<String, String> connectionExamples();
    DataAdapter create(DataAdapterConnection connection, DataRagConfig dataRagConfig,
            Map<String, Object> jsonRule);
    default DataAdapter create(BusinessConfig businessConfig, DataRagConfig dataRagConfig,
            Map<String, Object> jsonRule);
}
```

`DataAdapterConnection` 是 Lombok `@Data` 类，含 `url`、`company`、`user`、`password`
以及常规 getter/setter。

### `DslRowLimit`

```java
public final class DslRowLimit {
    public static final int DEFAULT_ROW_LIMIT = 20000;
    public static final String TRUNCATED = "truncated";
    public static final String ROW_LIMIT = "rowLimit";
    public static final String TRUNCATION_HINT = "truncationHint";
    public static int defaultRowLimit();
    public static String truncationHint(int limit);
    public static final class Tracker {
        public void terminalLimit(int limit, boolean defaulted);
        public void markTruncated();
        public boolean defaulted();
        public int effectiveLimit();
        public boolean truncated();
    }
}
```

### `DslContractViolationException`

```java
public class DslContractViolationException extends RuntimeException {
    public enum Code { INVALID_GRAMMAR, UNSUPPORTED_CONSTRUCT,
                       UNSUPPORTED_OPERATOR_FOR_TYPE, UNSUPPORTED_JOIN_ARITY }
    public DslContractViolationException(Code code, String dslPath, String detail);
    public DslContractViolationException(List<Violation> violations);
    public List<Violation> getViolations();
    public static class Violation {
        public Code getCode();
        public String getDslPath();
        public String getDetail();
    }
}
```

### `DslExecutionResult` 与 `query()` 助手

```java
public record DslExecutionResult(JSONObject data, Failure failure) {
    public record Failure(Exception cause) {}
    public static DslExecutionResult success(JSONObject data);
    public static DslExecutionResult failure(JSONObject data, Exception cause);
    public boolean failed();
    public DslExecutionResult copy();
    public JSONObject rawResponse();
}

public static String DslUtil.normalizeClassNames(String dslStr,
        List<Map<String, Object>> classDefs);
public static String DslUtil.setConditionTimeColumnToCorrectFormat(String dslStr,
        String[] mightFormats, List<Map<String, Object>> classDefs,
        boolean toEpochMillis, TimeZone zone);
public static String DslUtil.getPrimaryKey(Map<String, Object> classDef);
public static JSONArray DslUtil.parseVectorAttr(Object value);

public static DslExecutionResult[] HttpRequestUtil.executeDsl(
        DataRagConfig dataRagConfig, DataAdapter adapter, String queryJson, String sessionId,
        boolean onlySearchPermissionData, Map<String, Object> jsonRule,
        VectorResourceDao vectorResourceDao, UserDataPermission permission,
        DslExecutionMode mode, String domainId);
```

`UserDataPermission` 是 `@Data @NoArgsConstructor @AllArgsConstructor`；用
`new UserDataPermission()` 构造，在需要全量访问处调用 `setFullData(true)`。
`dataRagConfig.getDslMightTimeFormats()` 返回 `String[]`。

### `DataAdapterCapability`

```java
public static final Set<DataAdapterCapability> FULL = EnumSet.of(
        JDBC_CONNECTION, READ_QUERY, SAMPLE_DATA, NAMESPACE_LIFECYCLE, CLASS_SCHEMA,
        OBJECT_CRUD, EDGE_CRUD, GRAPH_QUERY, VECTOR_ATTR);
public static final Set<DataAdapterCapability> READ_ONLY = EnumSet.of(
        JDBC_CONNECTION, READ_QUERY, SAMPLE_DATA);
```

### `AbstractDataAdapterTest`

```java
protected abstract DataAdapter newAdapter(JSONObject jsonRule);
protected DataAdapter newAdapter();
protected abstract Set<DataAdapterCapability> capabilities();
protected abstract String namespace();
protected abstract JSONObject classDef();
protected abstract JSONArray testObjects();
protected String primaryKey();
protected boolean sourceRendersTimeseries();
protected abstract List<JSONObject> graphClassDefs();
protected abstract JSONObject relationshipRule();
protected abstract Map<String, JSONArray> graphSeed();
protected List<SeedEdge> seedEdges();
public record SeedEdge(String relation, int sourceGraphIdx, String sourceId,
        int targetGraphIdx, String targetId) {}
```
