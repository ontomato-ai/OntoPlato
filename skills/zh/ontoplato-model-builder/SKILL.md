---
name: ontoplato-model-builder
description: "Ontomato 本体与数据：连接数据源，建立和维护 ontomap 及映射、业务知识；把业务数据写进业务库（PostgreSQL、MySQL），批量导入向量资源，导入测试数据，并用问数核对。不做指标、Action、应用和智能体配置，也不做适配器开发。"
---

# 本体建模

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

各 Skill 围绕同一平台承担不同任务：`ontoplato-model-builder` 维护本体与数据（定义、映射、业务数据和资源），`ontoplato-app-builder` 在本体上构建指标、Action 和应用，`ontoplato-query` 查询、`ontoplato-data-retrieval` 交付数据集，`ontoplato-analyst` 从产品外接入平台；适配器开发和企业权限管理在各自边界内支撑平台。这些名称用于说明分工，不要求已安装其他 Skill。请保持本包文件完整，本地引用的参考随包提供。

## 本 Skill 的位置

维护一个业务数据源的本体及其中的数据：连接已支持的数据源，新建或适配 ontomap，维护业务知识；导入业务数据、批量导入向量资源、导入测试数据，并用问数核对。往本体里写数据都在本包完成。本体相关接口走已部署的 Ontomato；业务库通过配置的数据库命令直接写入**数据**，**不直接改表结构**：结构变更生成迁移提案，由人或 CI 审阅后执行。本包不做资源绑定迁移，也不做数据库之间的整库迁移。

## 前置条件

- Ontomato 已经部署。
- 有前端地址，例如 `http://host:3000`。
- Node.js 24 或更新版本。脚本只用 Node 内置模块。
- 企业版按属主的管理操作和对象规则判权。测试数据包的导入需要测试环境的更改权限。

所有请求都经前端转发：`<envUrl>/api/data-query/<后端路径>`。

## 配置 application.yml

本脚本从自身目录读取 `application.yml`，按简单的 `key: value` 解析；值不要加外围引号，注释单独占一行。URL 使用前端部署的基础地址（需要时保留反向代理前缀），不要附带 `/api/data-query` 或浏览器的 `#` 路由。保持配置文件私密，尤其是企业版管理凭据。

```yaml
# Frontend URL of Ontomato, without an API path or browser route
envUrl: http://host:3000
# Login name; leave empty to call the API without logging in
user:
# Login password
password:
# Domain id when the account can access more than one domain
domainId:
```

设置了环境变量 `ONTOMATO_URL` 时，它优先于 `envUrl`，一处设置即可供所有已安装的 Ontomato 技能使用。

`user` 为空时不登录，直接调用接口。`user` 有值时，每条命令都会重新登录，并把令牌放在 `tk` 请求头。脚本不保存令牌。

登录若打印可选域并以非零状态退出，把其中一个 `id` 写入 `domainId`，再执行 `login`。

要用 `db-sql`、`db-import` 直接写业务**数据**时，再配两项：

```yaml
# Business database for db-sql and db-import: postgresql or mysql
databaseType: postgresql
# JSON argv of a client that reads SQL from stdin; put the password in PGPASSWORD or MYSQL_PWD, not here
databaseCommand: ["psql", "-X", "-q", "-v", "ON_ERROR_STOP=1", "-h", "db-host", "-U", "user", "-d", "business"]
```

`databaseCommand` 是一个能从标准输入读 SQL 的客户端命令的 argv 数组，脚本不经 shell 拼接，原样执行；可以是本机 `psql`/`mysql`，也可以是 `ssh`、`docker exec -i` 加客户端。psql 必须带 `-v ON_ERROR_STOP=1`，否则出错后仍会继续执行。密码放在运行环境的 `PGPASSWORD`、`MYSQL_PWD` 或客户端自己的凭据文件里，不写进 `application.yml`。连的是业务库（本体映射的那个库），不是 Ontomato 自己的元数据库。

## 按本体任务选择做法

先明确获准的部署/上下文和业务用途。修改已有配置前，读取 `list-datasources` 和 `get-ontomap`。连接成功只证明能访问，不证明本体正确或数据已完整迁移。

| 任务 | 怎样使用现有能力 | 完成依据 |
| --- | --- | --- |
| 新建 ontomap | 测试连接；用可用的只读数据库客户端查看实际表/索引、列、类型、主键和代表性关联；准备定义，再用 `use-datasource` 选择数据源、`set-ontomap` 保存。 | `get-ontomap` 回读一致；用有明确范围的问题核对相关对象和关系。 |
| 维护已有 ontomap | 保存当前 `get-ontomap` 结果，在这份对象上修改；未涉及的定义、描述及返回字段原样带回；新建或改名的映射以数据源事实为准。 | 目标差异已生效，其他业务语义保留。改名或适配映射不等于删除它的关系。 |
| 更换数据源 | 先测试并查看目标库，准备兼容的 ontomap，逐条解决既有关系和资源绑定，再依次调用 `use-datasource`、`set-ontomap` 并回读、查询核对。 | 定义对应实际目标，跨对象查询和相关资源可用。两次保存不是原子迁移；某步失败后先读实际状态，再决定重试或恢复受影响配置。 |
| 维护业务知识 | 先读现有条目，再保存要求的新增/修改，或删除已识别的条目。 | 回读 ID、正文和审核状态；元数据改动成功不等于业务回答已正确。 |
| 往业务库灌数据 | 表已存在时：用 `db-import` 按表导入 CSV，再 `set-ontomap` 让定义对上新列。表或列还不存在时：先 `propose-schema` 生成提案并停下，由人或 CI 审阅执行后再导入。 | 业务库里行数、主键与源文件一致；取数员能查到导入的对象和关系。 |
| 写入文字资源 | 在业务数据接入中处理，或采用已有的发布动作，以当前执行授权调用动作的向量写入能力。测试数据用 `import-test-data`。 | 读回对象的资源引用，核对检索结果。 |
| 导入测试数据 | 测试环境/测试域用 `import-test-data` 上传 zip。 | 回读对象与资源；它会清空所涉类，不用于正式数据。 |
| 部署书籍交接包 | 把包内 `ddl.sql` 对照 `ontomap.draft.json` 转成 `propose-schema` 提案，由人或 CI 审阅执行；随后 `db-import`、`set-ontomap`。证据资源另经业务数据接入或已有发布动作写入。 | 提案已在本包之外审阅并应用；按 `import-map.md` 的核对项回读模型、记录和证据资源。 |

若任务要求保留的关系、资源或权限引用还没有可执行的处理办法，保留当前连接与 ontomap，先完成目标定义草案并说明缺少的访问方式或能力。解决这些依赖后再切换，不能先切换再补救，也不能自行把“照片照常能用”等要求改成后续事项。

关系型数据源的 `fromField`、`toField` 依据实际列及取值确定，同时核对方向和基数。缺少连接键是数据准备缺口，不能因此删除业务关系，也不能凭显示名猜关联。修改业务库需要相应工具及该项工作的授权；本技能没有建列或数据集迁移命令。用业务语言说明无法落地的关系及所需访问条件或准备工作。

整份替换时，先取得删除类、属性或关系所缺的业务决定；用户已经明确授权的同一变更不重复确认。配置和准备工作限于本次任务。现有工具查不到必要技术事实时，说明缺少的前提，不让用户猜，也不靠产品源码中的隐藏知识补全使用路径。

需要选域时，按返回的域名称匹配用户要处理的业务范围；仍有歧义才询问业务范围，不默认选择第一项。`login` 打印的令牌是凭据，不放进面向用户的报告或公开文件。

## 命令

在本目录执行 `node <this-skill>/scripts/ontomato.mjs <command>`，或传入脚本路径。JSON 可以是参数，也可以是 `@文件`。

```
node <this-skill>/scripts/ontomato.mjs login
node <this-skill>/scripts/ontomato.mjs list-datasources
node <this-skill>/scripts/ontomato.mjs test-datasource <type> '<json>'
node <this-skill>/scripts/ontomato.mjs test-datasource <type> @payload.json
node <this-skill>/scripts/ontomato.mjs use-datasource <type> '<json>'
node <this-skill>/scripts/ontomato.mjs use-datasource <type> @payload.json
node <this-skill>/scripts/ontomato.mjs get-ontomap
node <this-skill>/scripts/ontomato.mjs set-ontomap '<json>'
node <this-skill>/scripts/ontomato.mjs set-ontomap @ontomap.json
node <this-skill>/scripts/ontomato.mjs get-knowledge
node <this-skill>/scripts/ontomato.mjs save-knowledge @knowledge.json
node <this-skill>/scripts/ontomato.mjs delete-knowledge <id>
node <this-skill>/scripts/ontomato.mjs db-sql @data-fix.sql
node <this-skill>/scripts/ontomato.mjs propose-schema @proposal.json
node <this-skill>/scripts/ontomato.mjs db-import public.paragraph @paragraph.csv
node <this-skill>/scripts/ontomato.mjs import-test-data test-data.zip
# 产品外问数见文末的外发包命令说明。
```

## 命令结果与写入范围

| 命令 | 可观察结果 | 作用 |
| --- | --- | --- |
| `list-datasources` | `currentType` 和已安装适配器元数据 | 只读；`requiresJoinFields` 表示关系是否必须明确给出连接列。 |
| `test-datasource` | 连接/目录或搜索索引报告 | 不选中数据源、不保存连接、不迁移数据，也不验证全部读写能力。 |
| `use-datasource` | `datasource set` | 保存该适配器类型的连接并选中它；不会迁移已有 ontomap、知识、资源或权限，其他类型已保存的连接保留。本命令配置单一数据源，不配置多数据源定义。 |
| `get-ontomap` | 完整 ontomap JSON | 读定义，不读对象记录。 |
| `set-ontomap` | `ontomap saved` | 整份替换定义并校验主键契约；不建/改业务表，不迁移对象、权限或资源。保存后回读核对。 |
| `get-knowledge` | 条目数组 | 只读；后续编辑/删除使用返回的 `knowledgeID`。 |
| `save-knowledge`、`delete-knowledge` | 逐条成功提示或失败 | 写业务知识；数组保存遇到首个错误停止，已成功的条目保留。 |
| `db-sql` | `sql executed` 或客户端报错 | 在一个事务里执行**数据**语句（修数），直接改业务库；出错时整段不提交。**DDL 在建立连接前即被拒绝**，改用 `propose-schema`。 |
| `propose-schema` | 写出的 `.json` 与 `.sql` 路径 | 生成迁移提案工件；不连数据库、不改任何结构。由人或 CI 审阅后执行。 |
| `db-import` | 每批的导入进度 | 读 CSV（首行是列名），按批（默认 500 行）在事务里插入业务表；某批失败就停，之前的批已提交，用 `--from <已导入行数>` 续导。 |
| `import-test-data` | `test data imported` | 上传测试数据 zip：先清空文件里出现的类及其向量资源再写入；只用于测试环境或测试域。 |
| 数据问题（见文末委派说明） | 会话/事件及结果数据 | 对当前上下文问数，不是 ontomap 编辑或数据集导出。 |

后文给出命令对应的现有 API 路径。API 名称中保留的 `Schema` 不改变产品概念：完整语义定义称为 ontomap。

`type` 取 `list-datasources` 列出的类型之一。

请求按 `ONTOMATO_LANGUAGE` 发送 `Accept-Language`，默认 `en`；中文用 `zh`。

## 往业务库写数据

本体映射的是业务库里的真实表。本包可以写**数据**，但不拥有**结构**：结构变更先提案，由人或 CI 审阅后执行。

1. **提结构变更**：`propose-schema @proposal.json`。载荷含 `title`、`rationale`、`statements`（按 `databaseType` 方言写的 SQL），可选 `ontomapChanges`。命令在 `proposals/` 下写出 `<id>.json` 与 `<id>.sql` 并打印路径，不连数据库。到此为止，把工件交给审阅人；不要用 `db-sql` 或裸客户端绕过拒绝。
2. **导入数据**：审阅人应用提案后，用 `db-import <表> @<文件>.csv`。首行是列名，必须与表的列名一致；未加引号的空字段导入为 NULL，`""` 导入为空字符串；值以字符串字面量写入，由数据库按列类型转换。导入只插入，不清空、不覆盖；主键冲突会让该批失败。
3. **对上定义**：表或列是新建的，就在 `get-ontomap` 的结果上加类或属性，再 `set-ontomap`。每个类必须恰好有一个启用、varchar 类型的主键属性，主键列在表里要非空且唯一。
4. **核对**：用数据库客户端核对行数和主键，再用 `agent start --agent <providerId>/<agentId>` 问一个涉及新数据的问题。

只支持 PostgreSQL 和 MySQL。其他数据库照样准备提案和 CSV，由实施用该数据库自己的工具应用，再回到第 3、4 步。

## 文字资源与对象身份

资源文件和 embedding 由 Ontomato 保存，对象的 vector 字段保存 `[{"path":"...","text":"..."}]` 引用。检索按域/上下文、类名和属性名定位，资源还关联对象主键。对象必须已存在，属性必须声明为 `vector`；对象主键值原样使用。

业务数据接入或正式执行中的发布动作负责新增、更新和删除资源。部署交接包前，先确认由哪个数据接入任务或已发布动作装载证据文件。采用动作时，核对对象键、向量字段和动作参数。在已装配该动作的应用表单提交文件。只接受 JSON 参数的动作也可用 analyst 技能的 `node <this-skill>/scripts/ontomato.mjs run <actionId> @parameters.json` 执行。回读对象上的资源引用并核对下载。测试数据包可以通过下面的导入流程装载向量资源。手头只有文字清单而没有可用的数据接入或发布动作时，把待导入的对象主键、字段、内容及文件留给资源属主确认。

修改类名、属性名或主键前，先确认既有引用如何衔接。切换连接后以实际检索和下载结果核验。

## 测试数据

测试环境或测试域里，可以用 `import-test-data <文件>.zip` 一次导入对象、关系和向量资源。zip 结构：

```
- data.json          对象与关系数据
- files/             向量属性引用的文件
```

```json
{
  "objDatas": [
    {"className": "/namespace/class1", "rows": [{"id": "c1", "attr1": "华东", "photo": [{"path": "files/c1.jpg", "text": "一间明亮的病房"}]}]}
  ],
  "relDatas": [
    {"relationName": "关系类型", "sourceObjId": "源对象主键值", "targetObjId": "目标对象主键值"}
  ]
}
```

- `className` 必须是已有的类；每行只含该类启用的属性，必须有非空且在整个文件内不重复的主键值。
- `relationName` 必须是已有的关系类型，两端主键值必须是本文件里对应类的行。
- `vector` 属性的值是 `{"path","text"}` 数组：`path` 指向 `files/` 下存在且非空、带 1–16 位字母数字扩展名的文件，`text` 非空，是生成向量的依据（音视频的转写由调用方提供）。
- 文件里出现的每个类**先清空**原有对象及其向量资源再写入，没出现的类不动。写入中途出错时，已清空或已写入的部分保持原样，排除原因后重新导入。

`import-test-data` 调用 `POST /api/data-query/testEnv/importData`。它只用于测试；正式数据按"往业务库写数据"写入。

HTTP 非 2xx 或 JSON 响应 `success: false` 都是失败；脚本以非零退出。成功信息不能代替保存后的回读或业务结果核对。

## 业务知识

`get-knowledge` 返回条目包含 `knowledgeID`、`knowledgeTitle`、`knowledgeText`、`knowledgeTags` 和 `status`；保留返回 ID 进行编辑/删除，不用标题猜身份。

读取用户提供的业务资料，将定义、计算口径、适用条件和例外整理为知识条目。先用 `get-knowledge` 查看已有内容，用 `save-knowledge` 保存，再用 `get-knowledge` 核对结果。

`get-knowledge` 返回当前域知识的数组，包含待审核条目及其 ID。`save-knowledge` 接受一条 JSON 对象或数组：

```json
{
  "knowledgeTitle": "销售额",
  "knowledgeText": "销售额统计已支付订单，并扣除退款金额。",
  "knowledgeTags": ["业务"],
  "status": 0
}
```

显式填写 `status`：`0` 为待审核，`1` 为已审核、可供问数检索使用。尚未确认的提炼内容保留待审核，已确认的知识使用已审核状态。保存时后端计算向量。

不填 `knowledgeID` 或填空字符串时新增。修改时填写 `get-knowledge` 返回的已有 ID 和完整条目字段；保存会替换正文、标签和状态。再次保存不带 ID 的条目会新增另一条。不存在或属于其他域的修改、删除目标会被拒绝。

数组按顺序保存，脚本逐条输出成功条目的标题，第一次失败时以非零状态退出，之前成功的保存保留。`delete-knowledge <id>` 删除一条。这三个命令与本体管理器使用同一套管理接口和知识，沿用配置账号的 API 权限及当前域。

## 连接数据源

1. `node <this-skill>/scripts/ontomato.mjs list-datasources` — `GET /api/data-query/businessConfig/dataAdapters`。打印 `currentType`（本域当前使用的适配器）和 `adapters`（本部署实际安装的数据适配器）。每项有 `type`、`label`、`requiresJoinFields`、`fields`（该类型需要的连接字段）和 `examples`（每个字段的示例值）；不显示已保存的连接。
2. `node <this-skill>/scripts/ontomato.mjs test-datasource <type> '<json>'` — `POST /api/data-query/businessConfig/testDataAdapter`。参数和请求体与 `use-datasource` 相同，但不保存任何配置，也不改变本域的数据源。成功时打印按 `kind` 区分的连接报告。对于目录型数据源（`kind: "catalog"`：JDBC、Neo4j、M3），打印 `elapsedMs`、`databaseProduct`、`databaseVersion`、`driverName`、`driverVersion`、`catalog`、`schema` 和 `tables`（连接落到的 schema 下的表和视图，含 `name` 与 `type`，`type` 为 `TABLE` 或 `VIEW`）。对于搜索引擎（`kind: "search"`：`elasticsearch`、`opensearch`），打印 `elapsedMs`、`databaseProduct`、`databaseVersion`、`clusterName` 和 `indices`（可见且可查询的打开索引）。目录型数据源的表名就是类 `name` 必须解析到的名字；搜索引擎则由类 `name` 推导索引（见下方类的 `name` 规则）。连接没有落到任何 schema（例如 PostgreSQL 的 `currentSchema` 不存在）判失败；DuckDB 文件不存在也判失败，测试不会创建该文件。测试最长等 15 秒。
3. `node <this-skill>/scripts/ontomato.mjs use-datasource <type> '{"url":"jdbc:postgresql://db.example:5432/my_database?currentSchema=public","user":"app","password":"change-me"}'` — `POST /api/data-query/businessConfig/useDataAdapter`。脚本把 `type` 合并进 JSON 后提交。按该类型 `fields` 列出的字段提交，一般是 `url`、`user`、`password`。

实际可用的类型取决于部署安装了哪些适配器，以 `list-datasources` 为准。

## 各数据库连接要点

JDBC URL 不要带 `serverTimezone=Asia/Shanghai` 这类地区化参数。

| 类型 | 要点 |
| --- | --- |
| mysql | 可带 `useUnicode=true&characterEncoding=utf8&useSSL=false` 这类参数，例如 `jdbc:mysql://db.example:3306/my_database?useUnicode=true&characterEncoding=utf8&useSSL=false`。 |
| postgresql | 用 `currentSchema` 在 URL 里指定 schema，例如 `jdbc:postgresql://db.example:5432/my_database?currentSchema=public`。 |
| oracle | thin 写法，例如 `jdbc:oracle:thin:@db.example:1521:orcl`。 |
| sqlserver | 用 `databaseName` 在 URL 里选库，例如 `jdbc:sqlserver://db.example:1433;databaseName=my_database`。 |
| db2 | 例如 `jdbc:db2://db.example:50000/my_database`。 |
| gaussdb | 协议头是 `jdbc:opengauss://`，例如 `jdbc:opengauss://db.example:5432/my_database`。 |
| duckdb | 地址是后端能访问到的文件路径，例如 `jdbc:duckdb:/data/warehouse.duckdb`；只要 `url`。 |
| neo4j | Bolt 地址加 `user`、`password`，例如 `bolt://db.example:7687`；查询走服务器的默认数据库。 |
| elasticsearch | HTTP 地址加可选的 Basic 认证 `user`、`password`，例如 `http://host:9200`。 |
| opensearch | HTTP 地址加可选的 Basic 认证 `user`、`password`，例如 `https://host:9200`。时间点（PIT）要求 OpenSearch 2.4+；模型声明的对象主键值须唯一，且映射到可排序的 `keyword` 字段或 `.keyword` 子字段。 |

## ontomap

`get-ontomap` 为 `GET /api/data-query/admin/getSchema`。`set-ontomap` 为 `POST /api/data-query/admin/setSchema`。请求体就是 ontomap 对象本身。

`set-ontomap` 整份替换该域的 ontomap，不与原来的合并。

| 字段 | 怎么写 |
| --- | --- |
| `datasetDesc` | 整个数据集的业务说明。它会写入 abcHarness 编程提示词和问题拆分提示词。用模型应使用的语言写清业务含义、单位和枚举取值。 |
| `classList` | 类名列表。星图画法用第一个名字作为根类。 |
| 类的 `name` | SQL 表名，或 Elasticsearch/OpenSearch 的索引名。ontomap 内部按完整字符串匹配类名；只有保存的名字本身没有 `/` 时，才接受多写一个前导 `/`。关系型适配器把它原样、不加引号地拼进 `from` 和 `join`，不补 schema 前缀，也不改大小写；schema 写在 JDBC URL 里，例如 PostgreSQL 的 `currentSchema`。Elasticsearch/OpenSearch 由它推导物理索引：去首尾空白、转小写、`/` 和 `a-z0-9_-` 以外的每个字符改为 `_`，若结果以 `-`、`_`、`+` 或 `.` 开头则加前缀 `i`；因此只有名字已经等于该推导结果的现有索引才能被访问。 |
| 类的 `showName` | 显示名。问题拆分的子图用它替换类名来显示。它不是 SQL 表名，也不是提示词里的类描述。 |
| 类的 `desc` | 提示词里的类描述。编程器的类列表和 `getSchemaByClassName` 都会给出它。用业务语言写清含义、单位和枚举取值。 |
| `inStarChart` | 随类保存并由 `get-ontomap` 返回；星图已退役，现无任何路径读取它。建议填 `true`。 |
| 属性的 `name` | SQL 列名，或 Elasticsearch/OpenSearch 的文档字段名。关系型适配器把它原样、不加引号地拼进去（`alias.column`）；搜索请求把它当作文档字段名。匹配规则与类名相同。 |
| 属性的 `showName` | 随 ontomap 保存，`get-ontomap` 会返回。schema 文本和 SQL 用的是 `name` 和 `desc`。 |
| 属性的 `desc` | 模型读到的字段说明。`getSchemaByClassName` 和问题拆分的 schema 把它放在 “field description” 列。用业务语言写清含义、单位和枚举取值。 |
| 属性的 `options` | 属性可选值，只用于 `varchar`/`text` 和数值属性，写成 `[{"value": …, "label": …, "tone": …}]`。`value` 必填、同一属性内不重复、类型跟属性走（文本是字符串、数值是数字）；`label` 是代替值显示的名字；`tone` 取 `default`、`info`、`success`、`warning`、`danger` 之一。它只影响显示：库里存在清单以外的值照样显示、照样保存，平台不拿它校验业务数据。没有可选值就不要写这个键。 |
| `type` | 取 `varchar`、`text`、`int`、`long`、`double`、`date`、`timestamp`、`vector` 之一，按真实映射选取。`vector` 是对象资源引用的语义类型，业务列存文本形式的引用数组；通过资源接口维护，不按等值/范围比较。文字上传、支持范围和身份约束见“文字资源与对象身份”。 |
| `bizzKey` | 在 DSL 提问路径上，查询漏选该列时，`true` 会把该列补进结果。取数员生成的 SQL 不读这个标志。需要那条路径保留的列写 `true`，其余写 `false`。 |
| `enable` | `true` 才把该列放进 schema 文本和 SQL。`false` 会去掉它。缺省按启用处理。写 `true`。 |
| `primaryKey` | 每个类恰好一个 `true`，且必须 `enable: true`、`type: varchar`，否则保存失败。类型标签不会转换底层数据；源键不是文字型时，要先用获准的数据工具解决兼容映射，不能仅改标签来假定兼容。 |
| 关系的 key | 关系类型名：join 和 DSL 用它查找关系，也是提示词表格 “relationship type” 列的内容。保持简短、稳定、像标识符（字母、数字、`_`），按 `来源类_动词_目标类` 写成一句主谓宾，如 `emp_belongs_to_dept`；不要只拼两端类名（`emp_dept`）。模型只是把它复制进 DSL；它读到的语义在 `desc`，不在 key。 |
| 关系的 `type` | `fk`、`n:n`、`graph` 之一。`fk` 是一端持有另一端主键；`n:n` 通过中间表实现；`graph` 是图数据源的原生边。省略时按旧规则推断：有 `linkTable` → `n:n`，有 `fromField`/`toField` → `fk`，都没有 → `graph`。新写的关系建议显式写 `type`。 |
| `fromClass`、`toClass` | 两端的类 `name`。方向是从 `fromClass` 到 `toClass`，方向本身也是语义的一部分，提示词会让模型核对它。 |
| `fromField` | `fromClass` 上实际存在的连接字段。`fk` 时是一端持有的外键；`n:n` 时是 `fromClass` 的主键列（通常是 `id`）。`list-datasources` 返回 `requiresJoinFields: true` 时必填；这表示适配器需要显式列对实现关系，而不是不支持业务关系。 |
| `toField` | `toClass` 上实际存在的连接字段。`fk` 时连接条件为 `fromClass.fromField = toClass.toField`；`n:n` 时是 `toClass` 的主键列（通常是 `id`）。字段对、方向和基数都要核实。图数据源 `requiresJoinFields: false` 时使用已存储的对应关系边。 |
| `linkTable` | 仅 `n:n`：中间表名。关系型适配器按类名同样的规则原样拼进 SQL，必须有真实表；`set-ontomap` 不会建表。 |
| `linkTableFromField` | 仅 `n:n`：中间表里存 `fromClass` 主键的列。 |
| `linkTableToField` | 仅 `n:n`：中间表里存 `toClass` 主键的列。必须与 `linkTableFromField` 不同。 |
| 关系的 `desc` | 关系说明，落在提示词表格的 “relationship description” 列。要写成谓语，即从 `fromClass` 到 `toClass` 成立的动词短语：`属于`、`位于`、`包含`、`是…的父级`。详见下方「关系按主谓宾命名」。 |

### 三种关系实现：fk、n:n、graph

适配器按 `type` 选择实现；缺省时兼容旧 ontomap：

- **`fk`**：一端持有另一端主键，`fromField` 与 `toField` 是两张表上的真实列；连接条件 `fromClass.fromField = toClass.toField`。
- **`n:n`**：通过中间表实现。`fromField`/`toField` 写两端各自主键列（通常是 `id`），`linkTable` 是中间表，`linkTableFromField`/`linkTableToField` 分别写中间表中存两端主键的列。中间表必须先由数据库侧建好；`set-ontomap` 只保存语义，不建表。
- **`graph`**：图数据源的原生边，不需要 `fromField`/`toField`；Neo4j 等图适配器按原生关系实现，不读中间表。

关系型适配器（PostgreSQL/MySQL 等）在 `n:n` 上会写一行中间表记录并按中间表 join；如果实际数据是多对多但只声明了 `fk`，适配器会拒绝并提示需要 `n:n` 与 `linkTable`。图适配器（Neo4j 等）把 `n:n` 实现为原生关系，`linkTable` 只作为语义声明、不会被物化。

`n:n` 的必填项（缺失或两个中间列相同都会被拒）：

```json
{
  "relationshipDefs": {
    "student_has_guardian": {
      "fromClass": "student",
      "toClass": "guardian",
      "type": "n:n",
      "fromField": "id",
      "toField": "id",
      "linkTable": "student_guardian_link",
      "linkTableFromField": "student_id",
      "linkTableToField": "guardian_id",
      "desc": "有监护人"
    }
  }
}
```

物理中间表示例（PostgreSQL）：

```sql
CREATE TABLE student_guardian_link (
  student_id varchar NOT NULL,
  guardian_id varchar NOT NULL,
  PRIMARY KEY (student_id, guardian_id)
);
```

验收时至少从两个方向各查一次（`student -> guardian` 与 `guardian -> student`），并确认中间表里没有重复配对；只验证一个方向不能证明 `n:n` 声明正确。

## 关系按主谓宾命名

一条关系要告诉模型三件事：哪两个类、哪个方向、连接的含义。key 用名字承载前两件，含义由 `desc` 承载，提示词把它放在 key 旁边的 “relationship description” 列。要写成**谓语**——从 `fromClass` 到 `toClass` 成立的动词短语，而不是把两端类名拼起来的名词短语：

| 这么写（谓语） | 不要这么写（名词短语） |
| --- | --- |
| `属于` | `员工与部门` |
| `位于` | `公司与城市的关系` |
| `包含` | `订单明细` |
| `是…的父级` | `父子` |
| `管理` | `管理员` |

- 把「`fromClass` + `desc` + `toClass`」读成一句主谓宾，要通顺、动作的主体要对。`emp --属于--> dept` 对；同样两张表反过来关联就要写 `dept --包含--> emp`。
- 方向全模型统一：有流向的从发出方、原因、主动方指向接收方、结果、被动方（`客户 --提交--> 订单`）；归属类从部分、明细指向整体、汇总（`属于`）。不用「由…」「被…」「来自…」这类被动说法，找出真正发起动作的一方当主语。
- 一个动词一种含义，近义词收敛：同一个动词在全模型里只表达一种意思；`属于`、`隶属于`、`归属` 这类近义词只留一个，除非问题确实要区分它们。
- 关系只放谓语：`desc` 不重复两端类名，也不加括号写口径、阶段或视角，这些由类名、属性或说明承载。
- 自关联（两端是同一个类）只能用谓语区分方向：`管理`、`汇报给`、`是…的一部分`。
- 同一对类之间有多条关系时，靠谓语区分：同一组 staff→project 上，`是…的项目经理` 与 `是…的成员`。
- 用模型应答的语言写。中文部署就写 `属于`、`位于`、`包含`；谓语是词或短语，不要写成整句。
- 这些规则只约束关系（key 与 `desc`）。`datasetDesc`、类的 `desc`、属性的 `desc` 仍是业务说明——名词、单位、枚举取值。

原因：问题拆分器和编程器是把用户原话对到关系定义上的。谓语正是用户会说的那半句（“这家公司位于哪个城市”），能直接对上；名词短语只点出两端，方向和含义都留给模型猜。

```json
{
  "datasetDesc": "Employees and departments",
  "classList": ["dept", "emp"],
  "classDefs": [
    {
      "name": "dept",
      "showName": "Department",
      "desc": "A department",
      "inStarChart": true,
      "attrs": [
        {
          "name": "id",
          "showName": "ID",
          "desc": "Department id",
          "type": "varchar",
          "bizzKey": true,
          "enable": true,
          "primaryKey": true
        },
        {
          "name": "name",
          "showName": "Name",
          "desc": "Department name",
          "type": "varchar",
          "bizzKey": true,
          "enable": true,
          "primaryKey": false
        }
      ]
    },
    {
      "name": "emp",
      "showName": "Employee",
      "desc": "An employee",
      "inStarChart": true,
      "attrs": [
        {
          "name": "id",
          "showName": "ID",
          "desc": "Employee id",
          "type": "varchar",
          "bizzKey": true,
          "enable": true,
          "primaryKey": true
        },
        {
          "name": "dept_id",
          "showName": "Department",
          "desc": "Department id",
          "type": "varchar",
          "bizzKey": false,
          "enable": true,
          "primaryKey": false
        },
        {
          "name": "age",
          "showName": "Age",
          "desc": "Age in years",
          "type": "int",
          "bizzKey": false,
          "enable": true,
          "primaryKey": false
        }
      ]
    }
  ],
  "relationshipDefs": {
    "emp_belongs_to_dept": {
      "fromClass": "emp",
      "toClass": "dept",
      "desc": "属于",
      "fromField": "dept_id",
      "toField": "id"
    }
  }
}
```

## 自然语言提问

产品内对话按 `ontoplato-analyst` 技能使用原生 `agent` 工具；下文命令仅用于本外发包。
先用 `agent list` 取得有权限的取数员引用，使用返回的 providerId 和 agentId；显示名不是 ID。
把用户原话和已明确的指代、时间、范围组成完整问题，一个计算的分子、分母不拆开。
产品外用 `node <this-skill>/scripts/ontomato.mjs agent list|start|send|read|cancel`；
`agent start --agent <providerId>/<agentId> --message @question.txt` 返回 taskId 和 sessionRef，
`agent read <taskId> --follow --files` 通过事件取得状态和原始交付文件。受理成功不代表取数成功。
收到问题时先看当前对话，只把缺少的业务决定交给用户；回答使用问题 ID 作为 replyTo
（CLI 为 `agent send --session <providerId>/<sessionId> --message @answer.txt --reply-to <questionId>`）。
提问不阻塞取数员，通道自动选择插入当前轮或启动下一轮；沉默不代表确认。
没有产品父会话时，问题出现在 read 和事件里；--follow 遇到未回答问题会返回，此时任务可能仍在运行。
`agent cancel <taskId>` 取消该执行和委派后代。保留部分结果限制，不把零行误当完整覆盖。
