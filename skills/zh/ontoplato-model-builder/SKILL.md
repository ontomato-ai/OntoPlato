---
name: ontoplato-model-builder
description: "OntoPlato 本体建模与数据接入：连接数据源，建立和维护 ontomap 及数据映射，把业务数据写进业务库（PostgreSQL、MySQL）并按提案流程提交结构变更，管理测试数据包与向量资源规范。业务知识维护见 ontoplato-knowledge-governance / ontoplato-knowledge-submit，问数与查询核对见 ontoplato-analyst / ontoplato-query。"
compatibility: Node.js 24+
---

# 本体建模

## 围绕同一本体工作

OntoPlato 是本体平台：它描述一个业务领域，并用这套共同语义连接数据、回答问题、提供业务操作。

| 概念 | 含义 |
| --- | --- |
| 类与对象 | 类描述业务对象的类型，例如教职工、学院；对象是其中一个实例，由主键值标识。 |
| 属性 | 对象具有的业务信息，包含名称、类型和业务含义。显示名和描述解释字段，不能替代技术名称。 |
| 关系 | 对象之间有方向的业务联系，例如教职工**属于**学院。关系的含义与数据库怎样存储、查询它是不同层次。 |
| ontomap | 类、属性、关系、描述及数据映射的机器可读定义。它描述数据，不是对象记录本身。 |
| 资源与向量属性 | `vector` 属性把文字或文件资源关联到对象，用于语义检索和展示；对象列中保存资源引用数组。 |
| 基于本体的能力 | 查询和分析使用这套定义；MetricView 提供可复用查询，Action 提供明确的业务操作，应用调用这些能力。它们和业务知识与 ontomap JSON 分别管理。 |

类和属性必须映射到当前数据源的真实结构。关系型数据源通过字段 JOIN 或中间表实现关系，图数据源使用已存储的边。存储方式变化本身不意味着业务关系消失。依据事实核对映射、方向和基数，不能只凭列名相似认定关联成立；某些关系需要中间表或其他已准备好的映射。

操作必须处于一致的本体上下文中：部署、适用时的域、对象身份及资源引用。沿用会话中已明确的业务意图、访问条件和范围；JOIN 列、已有授权来源等技术事实由 Agent 通过命令、获准的数据工具及随包参考查清。只询问工具无法补齐的业务取舍或访问条件，不要求不懂技术的用户猜技术事实。缺少必要能力时，说明缺少的前提及受影响的业务任务，保留用户要求的结果。

## 本技能的边界与分工

本技能负责维护一个业务数据源的本体定义与业务数据：连接已支持的数据源，新建或适配 ontomap，往业务库（PostgreSQL / MySQL）写入数据并生成结构变更提案，以及导入测试数据包。本技能不负责资源绑定迁移和跨库整库迁移。

### 平台托管会话边界

在平台托管会话中，运行沙箱与业务库网络隔离，必须遵守以下三条硬约束：

- **只做建模和出方案，不直连业务库**：只做本体建模（对象类型、属性、关系、`ontomap`）以及输出建表提案（`propose-schema`）和 SQL/CSV 工件，直接说明交由人员在业务库侧执行；不能直连业务库建表或导数，也不检查或尝试本机 `psql`/`mysql`（`db-import`、`db-sql` 在托管会话中会直接前置拒绝，仅限平台外独立 CLI 使用）。
- **不要向用户要数据库密码或连接串**：不要在对话里索要数据库密码、连接串或账号凭据；需要测试连接或配置数据源凭据时，请用户前往 **系统设置 → 连接 → 数据适配器**（数据源配置页）配置与测试。
- **不要建议绕过沙箱隔离**：不要建议端口转发、SSH 隧道、开放公网端口等绕过沙箱隔离的办法。

与其他技能的边界（不在本技能重复展开细节）：

- **业务知识维护**：新增、编辑、审核、删除或提交业务知识，请使用 `ontoplato-knowledge-governance`（治理读写）或 `ontoplato-knowledge-submit`（平台会话内提交）。
- **问数与查询核对**：用自然语言问数验证模型，请使用 `ontoplato-analyst`；直接执行本体 DSL 或探查类/字段取值，请使用 `ontoplato-query`。
- **动作与指标开发**：开发 Action、MetricView 函数包，请使用 `ontoplato-capability-builder`。
- **应用装配 / 权限 / 适配器开发**：分别见 `ontoplato-app-builder`、`ontoplato-permission`、`ontoplato-adapter-builder`。

## 连接方式与前置条件

- 运行环境需具备 Node.js 24+（脚本只使用 Node 内置模块），且目标 OntoPlato 服务已部署、可访问前端基础地址（如 `http://host:3000`）。
- 平台访问按属主的管理操作和对象规则判权；导入测试数据包需要对应测试环境的更改权限。
- 所有本体接口请求均经前端地址转发：`<envUrl>/api/data-query/<后端路径>`。
- 脚本读取配置与凭据的优先级：
  1. 平台内托管回调（宿主注入 `ONTOMATO_EXECUTION_CALLBACK` 与 `ONTOMATO_ONTOLOGY_URL` 时自动优先使用）；
  2. 外部环境变量：`ONTOMATO_URL`（或 `ONTOMATO_ONTOLOGY_URL`）与 `ONTOMATO_API_KEY` / `ONTOMATO_TK`（`ONTOMATO_LANGUAGE` 可覆盖 `Accept-Language`，缺省跟随技能语言目录，无法识别时回退 `en`）；
  3. 当前工作目录或本技能目录下的 `application.yml`（可配置 `envUrl`、`ontologyUrl`、`apiKey`、`tk`，或配置 `user`/`password`/`domainId` 由脚本自动通过 SSO 公钥加密登录获取令牌；`user` 为空且无令牌时按匿名/免登录调用）。
- 本技能既可在平台托管会话中使用，也可在平台外独立运行。业务库直连写入（`db-sql`、`db-import`）**仅限平台外独立运行**，需在 `application.yml` 配置 `databaseType` 和 `databaseCommand`；平台托管会话中这两条命令会直接前置拒绝。

`application.yml` 采用简单的 `key: value` 行格式（值不加外围引号，注释独占一行），请保持含管理凭据的配置文件私密：

```yaml
# OntoPlato 前端基础地址，不要附带 /api/data-query 或浏览器 # 路由
envUrl: http://host:3000
# 登录账号、密码及多域账号的域 ID（使用 ONTOMATO_API_KEY / ONTOMATO_TK 时可留空）
user:
password:
domainId:
# 业务库配置（仅 db-sql / db-import 需要）：postgresql 或 mysql
databaseType: postgresql
# 从标准输入读 SQL 的客户端命令 JSON argv 数组；密码放在 PGPASSWORD 或 MYSQL_PWD，不写进本文件
databaseCommand: ["psql", "-X", "-q", "-v", "ON_ERROR_STOP=1", "-h", "db-host", "-U", "user", "-d", "business"]
```

以下 `databaseCommand` 说明仅适用于平台外独立 CLI，平台托管会话不能直连业务库。`databaseCommand` 由脚本原样执行、不经 shell 拼接；可以是本机 `psql`/`mysql`，也可以是 `ssh`、`docker exec -i` 或临时容器包装（宿主机未安装本机 `psql` 时）：

```yaml
databaseCommand: ["docker", "run", "--rm", "-i", "-e", "PGPASSWORD=change-me", "postgres:16-alpine", "psql", "-X", "-q", "-v", "ON_ERROR_STOP=1", "-h", "db-host", "-p", "5432", "-U", "user", "-d", "business"]
```

`psql` 必须带 `-v ON_ERROR_STOP=1`，否则出错后仍会继续执行。这里连接的是业务库（本体映射的库），不是 OntoPlato 自己的元数据库。

## 按本体任务选择做法

先明确获准的部署/上下文和业务用途。修改已有配置前，先读取 `list-datasources` 和 `get-ontomap`。连接成功只证明能访问，不证明本体正确或数据已完整迁移。

| 任务 | 怎样使用现有能力 | 完成依据 |
| --- | --- | --- |
| 新建 ontomap | 平台托管会话中如尚未配置数据源，请用户先去 **系统设置 → 连接 → 数据适配器** 配置与测试，不要索要密码或连接串；平台外独立 CLI 可用 `test-datasource` 测试连接并用只读工具查看表结构。准备定义后执行 `set-ontomap`（平台外按需先 `use-datasource`）。 | `get-ontomap` 回读一致；通过 `ontoplato-query` 或 `ontoplato-analyst` 核对相关对象和关系。 |
| 维护已有 ontomap | 保存当前 `get-ontomap` 结果并在此基础上修改；未涉及的定义、描述及返回字段原样带回；新建或改名的映射以数据源事实为准。 | 目标差异已生效，其他业务语义保留。改名或适配映射不等于删除其关系。 |
| 更换数据源 | 平台托管会话中由用户在 **系统设置 → 连接 → 数据适配器** 测试并配置目标数据源；准备兼容的 ontomap，逐条解决既有关系和资源绑定后调用 `set-ontomap`（平台外独立 CLI 依次调用 `use-datasource`、`set-ontomap`）并回读、查询核对。 | 定义对应实际目标，跨对象查询和相关资源可用。两次保存不是原子迁移；某步失败后先读实际状态，再决定重试或恢复受影响配置。 |
| 往业务库灌数据 | **平台托管会话中**：先通过 `set-ontomap` 建好或对齐对象/关系类型，再用 `propose-schema` 生成建表提案并输出建表/数据 SQL（或 CSV），直接告知用户交由人在业务库侧执行；不要调 `db-import`/`db-sql`，也不要索要数据库密码或建议端口转发。**平台外独立 CLI 中**：表已存在时用 `db-import` 导入 CSV 再 `set-ontomap`；表或列不存在时先用 `propose-schema` 生成结构提案并停下，由人或 CI 审阅执行后再导入。 | 托管会话：本体定义已保存且建表提案与 SQL 工件清晰可交付；平台外导入：业务库行数、主键与源文件一致，且可通过 `ontoplato-query` 或 `ontoplato-analyst` 查到对象和关系。 |
| 写入文字/文件资源 | 通过业务数据接入或已发布 Action 的向量写入能力装载；测试环境用 `import-test-data`。 | 读回对象的 `vector` 资源引用并核对检索和下载结果。 |
| 导入测试数据 | 测试环境/测试域用 `import-test-data` 上传 zip。 | 回读对象与资源；注意它会清空文件内涉及的类，绝不用于正式数据。 |
| 部署文献建模交接包 | 把 `ontoplato-book-modeling` 产出的 `ddl.sql` 对照 `ontomap.draft.json` 转成 `propose-schema` 提案，由人或 CI 审阅执行；平台托管会话到此交付提案与 SQL/CSV 并按需 `set-ontomap`，平台外独立 CLI 随后执行 `db-import`、`set-ontomap`。证据资源另经业务数据接入或已发布 Action 写入。 | 提案已在本包之外审阅并应用；按 `import-map.md` 的核对项回读模型、记录和证据资源。 |

若任务要求保留的关系、资源或权限引用还没有可执行的处理办法，保留当前连接与 ontomap，先完成目标定义草案并说明缺少的访问方式或能力。解决这些依赖后再切换，不能先切换再补救。

关系型数据源的 `fromField`、`toField` 依据实际列及取值确定，同时核对方向和基数。缺少连接键是数据准备缺口，不能因此删除业务关系，也不能凭显示名猜关联。整份替换时，先取得删除类、属性或关系所缺的业务决定；用户已明确授权的变更不重复确认。

需要选域时，按返回的域名称匹配用户要处理的业务范围；仍有歧义才询问，不默认选第一项。令牌和凭据不放进面向用户的报告或公开文件。

## 命令

下文 `<this-skill>` 表示本技能 `SKILL.md` 所在目录。JSON 参数可直接内联，也可用 `@文件` 读取：

```bash
node <this-skill>/scripts/ontomato.mjs list-datasources
node <this-skill>/scripts/ontomato.mjs test-datasource <type> '<json>'
node <this-skill>/scripts/ontomato.mjs use-datasource <type> @payload.json
node <this-skill>/scripts/ontomato.mjs get-ontomap
node <this-skill>/scripts/ontomato.mjs set-ontomap @ontomap.json
node <this-skill>/scripts/ontomato.mjs propose-schema @proposal.json
node <this-skill>/scripts/ontomato.mjs db-sql @data-fix.sql
node <this-skill>/scripts/ontomato.mjs db-import public.paragraph @paragraph.csv [--from <rows>] [--batch <rows>]
node <this-skill>/scripts/ontomato.mjs import-test-data test-data.zip
```

### 命令结果与写入范围

| 命令 | 可观察结果 | 作用与边界 |
| --- | --- | --- |
| `list-datasources` | `currentType` 和已安装适配器元数据 | 只读；`requiresJoinFields` 表示关系是否必须显式给出连接列。 |
| `test-datasource` | 按 `kind` 区分的连接/目录/索引报告 | 不选中数据源、不保存连接、不迁移数据，也不验证全部读写能力。平台托管会话中不要向用户索要密码或连接串来调此命令，改为请用户到 **系统设置 → 连接 → 数据适配器** 测试。 |
| `use-datasource` | `datasource set` | 保存该适配器类型的连接并选中它；不会迁移已有 ontomap、知识、资源或权限，其他类型已保存的连接保留。仅配置单一数据源（多数据源配置见 `ontoplato-workflow-admin`）。平台托管会话中不要索要凭据，请用户在 **系统设置 → 连接 → 数据适配器** 配置。 |
| `get-ontomap` | 完整 ontomap JSON | 读定义，不读对象记录。 |
| `set-ontomap` | `ontomap saved` | 整份替换定义并校验主键契约；不建/改业务表，不迁移对象、权限或资源。保存后必须回读核对。 |
| `propose-schema` | 写出的 `.json` 与 `.sql` 路径 | 生成结构变更迁移提案工件；不连数据库、不改任何结构。交由人或 CI 审阅后执行。 |
| `db-sql` | `sql executed` 或客户端报错 | **仅限平台外独立 CLI**（平台托管会话中会直接前置拒绝）。在单个事务里执行**数据**语句（DML 修数），出错时整段不提交。**任何 DDL（`CREATE`/`ALTER`/`DROP`/`TRUNCATE`/`COMMENT ON`/`GRANT`/`REVOKE`/`RENAME`）在建立连接前即被拒绝**，必须改用 `propose-schema`。 |
| `db-import` | 每批导入进度 | **仅限平台外独立 CLI**（平台托管会话中会直接前置拒绝）。读 RFC 4180 CSV（首行是列名），按批（默认 500 行）在事务里插入业务表；某批失败即停，之前的批已提交，可用 `--from <已导入行数>` 续导。 |
| `import-test-data` | `test data imported` | 上传测试数据 zip：先清空文件内出现的类及其向量资源再写入；仅用于测试环境或测试域。 |

HTTP 非 2xx 或 JSON 响应 `success: false` 均视为失败，脚本以非零退出。成功回执不能代替保存后的回读和查询验证。

## 往业务库写数据与结构提案

本体映射的是业务库里的真实表。**在平台托管会话中，会话连不到业务库**：只做建模（`set-ontomap`）并产出建表提案（`propose-schema`）与建表/数据 SQL，直接告知用户交由人在业务库侧执行；不得调用 `db-import` / `db-sql`、不得向用户索要数据库密码或连接串，也不得建议端口转发或 SSH 隧道。

在平台外独立 CLI 中，本技能仅具备**数据写入**能力，**不拥有也不执行任何 DDL**；所有建表、改列等结构变更统一走提案流程，由人或 CI 审阅后应用：

1. **提结构变更**：`node <this-skill>/scripts/ontomato.mjs propose-schema @proposal.json`。载荷含必填 `title`、`rationale`、`statements`（按 `databaseType` 方言编写的 SQL 字符串数组），可选 `requestedBy`、`dialect`、`ontomapChanges`。命令在 `proposals/`（可通过 `application.yml` 的 `proposalDir` 自定义）下写出 `<id>.json` 与 `<id>.sql` 并打印路径，不连接数据库。到此停下并把工件交给审阅人；不要用 `db-sql` 或裸数据库客户端绕过 DDL 限制。
2. **导入业务数据（仅平台外独立 CLI）**：审阅人应用提案、确认表结构就绪后，用 `db-import <表> <文件>.csv` 导入。首行是列名，必须与目标表列名一致；未加引号的空字段导入为 `NULL`，`""` 导入为空字符串；值按字符串字面量写入，由数据库按列类型转换。只做插入，不清空、不覆盖；主键冲突会让当前批失败。需要修数时使用 `db-sql` 执行非 DDL 数据语句。
3. **对齐 ontomap**：表或列是新建的，就在 `get-ontomap` 的结果上补充类或属性，再调用 `set-ontomap`。每个类必须恰好有一个启用、`varchar` 类型的主键属性，且表内主键列非空、唯一。
4. **查询核对**：人在业务库侧完成建表与入库后，使用 `ontoplato-query` 或 `ontoplato-analyst` 对新导入的对象和关系做查询验证（平台外独立 CLI 也可先用只读数据库客户端核对行数和主键）。

直接脚本写入仅支持 PostgreSQL 和 MySQL。其他数据库照常产出提案和 CSV，由实施人员用该数据库自身工具应用后，再回到第 3、4 步。

## 向量资源与对象身份

资源文件和 embedding 由 OntoPlato 保存，对象表上的 `vector` 列存储 JSON 数组文本，每条引用格式为：

```json
[{"path": "...", "text": "...", "name": "..."}]
```

- `path`：平台保存的资源路径（必填，用于检索、下载与按路径去重）。
- `text`：用于生成向量的文本内容（必填）。
- `name`：资源的原始文件名（可选，平台规范化为去空白后的 basename，缺失或空白时省略该键，不写入空字符串或 `null`）。

检索按域/上下文、类名和属性名定位，每条资源关联对象主键。写入前提：对象必须已存在、属性必须声明为启用的 `vector` 类型、对象主键值原样使用。

业务数据接入或已发布 Action 负责正式环境的资源新增、更新与删除。部署交接包前，先确认由哪个接入任务或已发布 Action 装载证据文件；若采用 Action，核对对象键、向量字段与参数，在应用表单提交文件，或通过 `ontoplato-workflow-operator` 执行仅接受 JSON 参数的已发布 Action，随后回读对象的 `vector` 引用并核对下载。测试环境可通过下方 `import-test-data` 装载向量资源。手头只有清单而无可用接入任务或发布 Action 时，将待导入的对象主键、字段、内容及文件清单移交资源属主确认。

修改类名、属性名或主键前，先确认既有资源引用如何衔接；切换数据源后以实际检索和下载结果核验。

## 测试数据

在测试环境或测试域中，可用 `import-test-data <文件>.zip` 一次导入对象、关系和向量资源（调用 `POST /api/data-query/testEnv/importData`）。zip 结构：

```
- data.json          对象与关系数据
- files/             向量属性引用的文件
```

```json
{
  "objDatas": [
    {
      "className": "/namespace/class1",
      "rows": [
        {
          "id": "c1",
          "attr1": "华东",
          "photo": [
            {"path": "files/c1.jpg", "text": "一间明亮的病房", "name": "c1.jpg"}
          ]
        }
      ]
    }
  ],
  "relDatas": [
    {"relationName": "关系类型", "sourceObjId": "源对象主键值", "targetObjId": "目标对象主键值"}
  ]
}
```

- `className` 必须是已存在的类；每行只包含该类启用的属性，且必须有非空、文件内唯一的主键值。
- `relationName` 必须是已存在的关系类型，两端主键值必须出现在本文件对应类的行中。
- `vector` 属性的值是 `{"path", "text", "name"?}` 数组：`path` 指向 `files/` 下存在且非空、带 1–16 位字母数字扩展名的文件；`text` 非空，作为生成向量的依据（音视频转写由调用方提供）；`name` 可选，保留原始文件名（缺失时省略）。
- 文件中出现的每个类会**先清空**原有对象及其向量资源再写入，未出现的类不动。中途出错时已清空或已写入的部分保持原样，排除原因后重新导入。仅用于测试，严禁用于正式数据。

## 连接数据源

> 平台托管会话中可用 `list-datasources` 查看当前适配器元数据，但**不要向用户索要数据库密码或连接串**来调用 `test-datasource` / `use-datasource`；需要测试连接或配置数据源凭据时，请用户前往 **系统设置 → 连接 → 数据适配器**（数据源配置页）操作。

1. `node <this-skill>/scripts/ontomato.mjs list-datasources` — `GET /api/data-query/businessConfig/dataAdapters`。返回 `currentType`（本域当前适配器）和 `adapters`（本部署已安装的适配器元数据，含 `type`、`label`、`requiresJoinFields`、`fields`、`examples`）；不返回已保存的凭据。
2. `node <this-skill>/scripts/ontomato.mjs test-datasource <type> '<json>'` — `POST /api/data-query/businessConfig/testDataAdapter`。参数与 `use-datasource` 相同，不保存配置、不切换数据源。成功时按 `kind` 输出报告：
   - 目录型数据源（`kind: "catalog"`：JDBC、Neo4j、M3）：打印 `elapsedMs`、`databaseProduct`、`databaseVersion`、`driverName`、`driverVersion`、`catalog`、`schema` 及 `tables`（表与视图清单，含 `name`、`type` 为 `TABLE` 或 `VIEW`）。表名即类 `name` 必须解析到的名字。对于支持沙箱能力探测的 JDBC 数据源，测试过程会在目标 schema 内创建并立即删除一张临时空探测表，以填充 `sandboxCapability` 字段（不保留持久对象）。
   - 搜索引擎（`kind: "search"`：`elasticsearch`、`opensearch`）：打印 `elapsedMs`、`databaseProduct`、`databaseVersion`、`clusterName` 及 `indices`（可见且可查的打开索引）。物理索引由类 `name` 推导（见下方规则）。
   - 连接未落到有效 schema（如 PostgreSQL 的 `currentSchema` 不存在）或 DuckDB 文件不存在均判失败，测试不会创建该文件。测试超时 15 秒。
3. `node <this-skill>/scripts/ontomato.mjs use-datasource <type> '{"url":"jdbc:postgresql://db.example:5432/my_database?currentSchema=public","user":"app","password":"change-me"}'` — `POST /api/data-query/businessConfig/useDataAdapter`。脚本将 `type` 合并进 JSON 后提交。字段按该适配器 `fields` 填写（通常为 `url`、`user`、`password`）。

实际可用类型以 `list-datasources` 为准。

### 各数据库连接要点

JDBC URL 不要带 `serverTimezone=Asia/Shanghai` 这类地区化参数。

| 类型 | 要点 |
| --- | --- |
| `mysql` | 可带 `useUnicode=true&characterEncoding=utf8&useSSL=false`，例如 `jdbc:mysql://db.example:3306/my_database?useUnicode=true&characterEncoding=utf8&useSSL=false`。 |
| `postgresql` | 用 `currentSchema` 指定 schema，例如 `jdbc:postgresql://db.example:5432/my_database?currentSchema=public`。 |
| `oracle` | thin 写法，例如 `jdbc:oracle:thin:@db.example:1521:orcl`。 |
| `sqlserver` | 用 `databaseName` 选库，例如 `jdbc:sqlserver://db.example:1433;databaseName=my_database`。 |
| `db2` | 例如 `jdbc:db2://db.example:50000/my_database`。 |
| `gaussdb` | 协议头为 `jdbc:opengauss://`，例如 `jdbc:opengauss://db.example:5432/my_database`。 |
| `duckdb` | 地址是后端可访问的文件路径，例如 `jdbc:duckdb:/data/warehouse.duckdb`；仅需 `url`。 |
| `neo4j` | Bolt 地址加 `user`、`password`，例如 `bolt://db.example:7687`；查询走默认数据库。 |
| `elasticsearch` | HTTP 地址加可选 Basic 认证 `user`、`password`，例如 `http://host:9200`。 |
| `opensearch` | HTTP 地址加可选 Basic 认证 `user`、`password`，例如 `https://host:9200`。时间点（PIT）要求 OpenSearch 2.4+；对象主键值须唯一，且映射到可排序的 `keyword` 字段或 `.keyword` 子字段。 |

## ontomap 规范

`get-ontomap` 调用 `GET /api/data-query/admin/getSchema`；`set-ontomap` 调用 `POST /api/data-query/admin/setSchema`，请求体即完整 ontomap 对象，**整份替换**该域的 ontomap（不与旧值合并）。

> **回读说明**：`get-ontomap` 返回服务端规范化后的对象，关系上实际存在的 `type`、`linkTable`、`linkTableFromField`、`linkTableToField` 会原样回读；每个类对象可能带回服务端字段（如 `classToCard: null`、`instanceToCard: null`）。核对写入是否生效时，以语义与字段结构等价为准，而非原始 JSON 字符串逐字相等；编辑时须保留回读到的关系字段。

| 字段 | 写法与语义 |
| --- | --- |
| `datasetDesc` | 整个数据集的业务说明，写入编程与问题拆分提示词。用模型应答语言写清业务含义、单位和枚举取值。 |
| `classList` | 该域包含的类名列表，应与 `classDefs` 中的 `name` 一致。 |
| 类的 `name` | SQL 表名或 Elasticsearch/OpenSearch 索引名。ontomap 内部按完整字符串匹配类名；仅当保存的名字本身不含 `/` 时才接受多写一个前导 `/`。关系型适配器将其原样、不加引号地拼进 `FROM`/`JOIN`，不补 schema 前缀也不改大小写（schema 写在 JDBC URL 中，如 PostgreSQL 的 `currentSchema`）。Elasticsearch/OpenSearch 由它推导物理索引：去首尾空白、转小写、`/` 与 `a-z0-9_-` 以外的每个字符改为 `_`，若以 `-`、`_`、`+` 或 `.` 开头则加前缀 `i`；仅名字等于该推导结果的现有索引可被访问。 |
| 类的 `showName` | 显示名，供界面和问题拆分子图展示；不是 SQL 表名，也不替代类描述。 |
| 类的 `desc` | 提示词中的类描述，用业务语言写清含义、单位与口径。 |
| `inStarChart` | **星图已退役**，现无任何运行时路径读取该字段；`get-ontomap` 仍会原样保存并返回，省略或填 `false`/`true` 均不影响功能。 |
| 属性的 `name` | SQL 列名或搜索文档字段名。关系型适配器按 `alias.column` 原样不加引号拼接，匹配规则与类名一致。 |
| 属性的 `showName` | 属性显示名，随 ontomap 保存和返回；schema 文本与 SQL 使用 `name` 和 `desc`。 |
| 属性的 `desc` | 模型读取的字段说明，用业务语言写清含义、单位和枚举取值。 |
| 属性的 `options` | 可选值清单，仅用于 `varchar`/`text` 和数值属性，格式 `[{"value": …, "label": …, "tone": …}]`。`value` 必填、属性内唯一且类型与属性一致；`label` 为替代显示名；`tone` 取 `default`、`info`、`success`、`warning`、`danger` 之一。仅影响展示，不参与数据校验；无可选值时省略该键。 |
| `type` | 取 `varchar`、`text`、`int`、`long`、`double`、`date`、`timestamp`、`vector` 之一，按真实列映射选取。`vector` 存 JSON 数组形式的资源引用文本（含 `path`、`text` 与可选 `name`），不按等值/范围比较。 |
| `bizzKey` | 类的显示字段（业务键）：建类时通过 `set-ontomap`（或本体管理界面属性上的「业务键」）把一个让人认得出该对象的属性（如姓名、名称、单号）设为 `true`（拿不准就问用户）；没配时，界面上对象一律显示主键。DSL 查询漏选该列时 `true` 也会自动补入结果（取数员生成的 SQL 不读此标志），其余属性设 `false`。 |
| `enable` | `true` 才纳入 schema 文本与 SQL，`false` 隐藏该列；缺省按启用处理，建议显式写 `true`。 |
| `primaryKey` | 每个类**恰好一个** `true`，且必须满足 `enable: true`、`type: "varchar"`，否则保存失败。类型声明不转换底层数据；源键不是字符型时需先用获准的数据工具建立兼容映射（如视图或字符串主键列）。 |
| 关系的 key | 关系类型标识符（字母、数字、`_`），按 `来源类_动词_目标类` 写成主谓宾短语（如 `emp_belongs_to_dept`），不要只拼两端类名（`emp_dept`）。模型将其复制进 DSL，真实语义由 `desc` 承载。 |
| 关系的 `type` | `fk`、`n:n`、`graph` 之一。省略时按旧规则推断（有 `linkTable` → `n:n`，有 `fromField`/`toField` → `fk`，否则 → `graph`）。新建关系建议显式写出 `type`。 |
| `fromClass`、`toClass` | 两端的类 `name`。方向从 `fromClass` 指向 `toClass`，方向本身是语义的一部分。 |
| `fromField` | `fromClass` 上实际存在的连接列：`fk` 时为外键列，`n:n` 时为 `fromClass` 主键列（通常为 `id`）。`list-datasources` 返回 `requiresJoinFields: true` 时必填。 |
| `toField` | `toClass` 上实际存在的连接列：`fk` 时连接条件为 `fromClass.fromField = toClass.toField`，`n:n` 时为 `toClass` 主键列（通常为 `id`）。图数据源 `requiresJoinFields: false` 时使用原生边。 |
| `linkTable` | 仅 `n:n`：中间表名，按类名规则原样拼进 SQL，必须已在数据库中建好；`set-ontomap` 不会建表。 |
| `linkTableFromField` | 仅 `n:n`：中间表中存 `fromClass` 主键的列。 |
| `linkTableToField` | 仅 `n:n`：中间表中存 `toClass` 主键的列，必须与 `linkTableFromField` 不同。 |
| 关系的 `desc` | 关系说明，必须写成从 `fromClass` 到 `toClass` 成立的**谓语**（动词短语），详见下方规范。 |

### 三种关系实现：fk、n:n、graph

- **`fk`**：一端持有另一端主键，`fromField` 与 `toField` 是两张表上的真实列；连接条件 `fromClass.fromField = toClass.toField`。
- **`n:n`**：通过中间表实现。`fromField`/`toField` 写两端各自主键列，`linkTable` 为中间表，`linkTableFromField`/`linkTableToField` 为中间表中存两端主键的两个不同列。中间表须先通过结构提案由数据库侧建好；`set-ontomap` 只保存语义。关系型适配器按中间表 join，若实际数据多对多但声明为 `fk` 会被拒绝；图适配器（如 Neo4j）将 `n:n` 实现为原生关系，不物化 `linkTable`。
- **`graph`**：图数据源的原生边，无需 `fromField`/`toField`。

`n:n` 关系定义示例：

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

对应物理中间表（提交到 `propose-schema` 提案的 PostgreSQL 示例）：

```sql
CREATE TABLE student_guardian_link (
  student_id varchar NOT NULL,
  guardian_id varchar NOT NULL,
  PRIMARY KEY (student_id, guardian_id)
);
```

验收 `n:n` 时至少从两个方向各查一次（`student -> guardian` 与 `guardian -> student`），并确认中间表无重复配对。

### 关系按主谓宾命名

每条关系的 `desc` 必须写成从 `fromClass` 到 `toClass` 成立的**谓语**（动词短语），而不是把两端类名拼起来的名词短语：

| 这么写（谓语） | 不要这么写（名词短语） |
| --- | --- |
| `属于` | `员工与部门` |
| `位于` | `公司与城市的关系` |
| `包含` | `订单明细` |
| `是…的父级` | `父子` |
| `管理` | `管理员` |

- 把「`fromClass` + `desc` + `toClass`」读成主谓宾，动作主体必须准确：`emp --属于--> dept`，反向则写 `dept --包含--> emp`。
- 全模型方向统一：有流向的从主动方/原因指向被动方/结果（`客户 --提交--> 订单`）；归属类从部分指向整体（`属于`）。避免「由…」「被…」「来自…」等被动表述。
- 近义词收敛：同一动词在全模型中只表达一种含义，`属于`/`隶属于`/`归属` 选一统一。
- `desc` 只放谓语，不重复两端类名，也不夹带括号口径或视角说明。
- 自关联（两端同类）和同一对类之间的多条关系，靠谓语区分方向与角色（如 `管理`、`汇报给`、`是…的项目经理`、`是…的成员`）。
- 用模型应答语言书写短语，不写成整句。此规则仅约束关系的 key 与 `desc`；`datasetDesc`、类的 `desc`、属性的 `desc` 仍用业务名词、单位和枚举说明。

### 最小 ontomap 示例

```json
{
  "datasetDesc": "员工与部门基础数据",
  "classList": ["dept", "emp"],
  "classDefs": [
    {
      "name": "dept",
      "showName": "部门",
      "desc": "组织内的部门",
      "attrs": [
        {
          "name": "id",
          "showName": "ID",
          "desc": "部门主键",
          "type": "varchar",
          "bizzKey": true,
          "enable": true,
          "primaryKey": true
        },
        {
          "name": "name",
          "showName": "名称",
          "desc": "部门名称",
          "type": "varchar",
          "bizzKey": true,
          "enable": true,
          "primaryKey": false
        }
      ]
    },
    {
      "name": "emp",
      "showName": "员工",
      "desc": "在职员工",
      "attrs": [
        {
          "name": "id",
          "showName": "ID",
          "desc": "员工主键",
          "type": "varchar",
          "bizzKey": true,
          "enable": true,
          "primaryKey": true
        },
        {
          "name": "dept_id",
          "showName": "部门",
          "desc": "所属部门 ID",
          "type": "varchar",
          "bizzKey": false,
          "enable": true,
          "primaryKey": false
        },
        {
          "name": "age",
          "showName": "年龄",
          "desc": "员工年龄（岁）",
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
      "type": "fk",
      "desc": "属于",
      "fromField": "dept_id",
      "toField": "id"
    }
  }
}
```
