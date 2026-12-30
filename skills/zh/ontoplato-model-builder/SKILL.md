---
name: ontoplato-model-builder
description: "搭建或调整业务数据模型并接入数据：连接数据库等数据源，新建或修改业务对象、字段、对象间关联和多类对象共用的业务契约，显式物化或迁移物理结构，导入业务记录或对不支持的结构变更提出提案，准备测试数据与供检索的文档资源。维护业务口径说明用 ontoplato-knowledge-governance / ontoplato-knowledge-submit，问数与查询核对用 ontoplato-analyst / ontoplato-query。"
compatibility: Node.js 24+
---

# 本体建模

先定位用户想改的对象或关系。区分业务含义、数据映射、已存记录和使用这些数据的应用。仅修改展示文案时，先看它是页面自己的文字，还是各处共用的业务名称。能复用现有定义就沿用，不因为要做一个应用就重建模型。

## 按任务选择操作

从工作区根目录运行 `node <this-skill>/scripts/ontomato.mjs <命令>`。`<this-skill>` 是本技能目录。JSON 可直接传入或用 `@文件`。沿用当前身份和已配置的数据源。

| 目的 | 做法与完成依据 |
| --- | --- |
| 了解现状 | 用 `list-datasources` 看适配器，`get-ontomap` 看定义。涉及业务取值或关系时用 `ontoplato-query` 查证。连接成功只证明服务可达。 |
| 修改已有类、属性或关系 | 用下方 `update-model` 只改一个目标，核对服务返回的对象。 |
| 新建或整体调整模型 | 先读[完整格式与样例](references/ontomap.md)。在当前定义上修改，保留未涉及的内容。用 `set-ontomap @ontomap.json` 整份替换，回读并核对关键关系。此操作不建表、不迁移记录或权限。 |
| 新建或调整 Interface | 先读 [Interface 定义与映射](references/ontomap.md#interface-定义与映射)。Interface 与类保存在同一份 ontomap JSON 中，但页面分开维护；当前脚本的单对象编辑不替代 Interface 专属表单，批量修改用 `get-ontomap` 读取、修改后 `set-ontomap` 提交并回读。 |
| 首次接入或更换数据源 | 见[连接与适配器](references/data-sources.md)。对齐表、关系和资源依赖后再切换。没有连接凭据时由用户在系统设置的数据适配器页配置，勿在对话索要密码。 |
| 显式物化或迁移物理结构 | 用 `materialize` 按已保存模型补建缺失表、可空列和 `n:n` 中间表；用 `migrate` 执行显式技术改名或改类型。以服务回执中的 `createdTables`、`addedColumns`、`applied` 为准，不能把普通模型保存说成已改表。 |
| 导入业务记录、部署文献建模交接包或提交复杂结构提案 | 见[业务数据与结构提案](references/import.md)。`propose-schema` 只产出提案，不能声称已建表；适配器不支持物化或需要自定义 SQL 时才走人工/CI 审阅。 |
| 写向量资源或准备测试数据 | 见[向量资源与测试数据](references/vector-and-test-data.md)。`import-test-data` 会清空包内涉及的类及向量资源，仅在指定测试环境使用。 |

## 修改单个定义

选择对应的一条命令，按真实技术名定位，只提供要改的字段。脚本从属主表单读取当前值和可写字段，保留其余内容，用该表单的保存操作提交。只改属性说明时不必重新提交所有类和关系。

```sh
node <this-skill>/scripts/ontomato.mjs update-model object-type '{"className":"Order","showName":"订单"}'
node <this-skill>/scripts/ontomato.mjs update-model attribute '{"className":"Order","name":"amount","attrDesc":"订单含税总金额"}'
node <this-skill>/scripts/ontomato.mjs update-model relationship '{"relationship":"placed_by","desc":"下单客户"}'
```

字段不支持或服务拒绝时先说明限制。不要仅为绕开拒绝改用整份替换。托管会话通过平台接口工作，不能直连业务库；`db-import`、`db-sql` 仅在平台外通过已授权的数据库连接执行。

## 对用户说明与卡点

向用户讲清改了哪些业务对象、字段或关联，它们的业务含义和名称，数据来自哪里，现在是否已生效、谁接着能用。不提 ontomap、Interface、`interfaceImplementations`、类与字段技术名、适配器类型码或内部编号，用户明确问技术细节时再给。

办不成时先交代已完成的步骤，再按报错中的 HTTP 状态、`code`、`message`、`params` 说明卡点，不猜，也不转贴 `detail`、HTML 或堆栈：

- **托管会话不能直连业务库**：不能在平台外直连目标库。已配置关系型适配器支持时，使用 `materialize` 显式物化，再用本体服务的数据接入或已发布 Action 写数；仅当适配器不支持、目标是只读库或需要自定义 SQL 时，交付提案与 SQL/CSV，说明尚未执行的步骤和平台外执行人。这是运行环境与数据源权限边界。
- **权限不足（403）**：按结构化 403 报出缺失的权限名称，并按 `ontoplato-permission`「看懂被拒并指路」区分找对象作者还是本域管理员。
- **数据源连不上或适配器不支持**：连接测试失败、凭据过期属于连接问题，请用户在系统设置的数据适配器页核对。`list-datasources` 没有所需类型，或适配器拒绝某项能力（如共享契约查询）时，按[连接与适配器](references/data-sources.md)核对：部署未安装的适配器请管理员安装或用 `ontoplato-adapter-builder` 开发；核对 `ontoplato-product-guide` 后确认当前版本确实不支持，才用 `ontoplato-feedback` 按本轮情况草拟反馈，经用户确认后提交。
- 5xx、超时或参数错误只说明本次未成功，修正后重试，不说成平台不支持。

## 围绕同一本体工作

OntoPlato 是本体平台：它描述一个业务领域，并用这套共同语义连接数据、回答问题、提供业务操作。

| 概念 | 含义 |
| --- | --- |
| 类与对象 | 类描述业务对象的类型，例如教职工、学院；对象是其中一个实例，由主键值标识。 |
| Interface | 一组具体类共享的业务契约。Interface 描述属性、同源关系和可选的动作契约，不是物理表、不能直接实例化，也不是 Definition；具体类通过 `interfaceImplementations` 声明实现并映射属性、关系和动作。 |
| 属性 | 对象具有的业务信息，包含名称、类型和业务含义。显示名和描述解释字段，不能替代技术名称。 |
| 关系 | 对象之间有方向的业务联系，例如教职工**属于**学院。关系的含义与数据库怎样存储、查询它是不同层次。 |
| ontomap | 类、属性、关系、描述及数据映射的机器可读定义。它描述数据，不是对象记录本身。 |
| 资源与向量属性 | `vector` 属性把文字或文件资源关联到对象，用于语义检索和展示；对象列中保存资源引用数组。 |
| 基于本体的能力 | 查询和分析使用这套定义；MetricView 提供可复用查询，Action 提供明确的业务操作，应用调用这些能力。它们和业务知识与 ontomap JSON 分别管理。 |

Interface 不定义读方法或写方法，也不支持 Interface 继承 Interface。同一 Interface 的全部实现类必须属于同一个数据源；Interface 关系及其映射的类关系不能跨数据源。MetricView 直接通过 Function/DSL 查询 Interface；Action 通过 Interface 的 `actionDefs` 与实现类的 `actions` 映射建立联系，不通过 Interface 方法绑定。

类和属性必须映射到当前数据源的真实结构。关系型数据源通过字段 JOIN 或中间表实现关系，图数据源使用已存储的边。存储方式变化本身不意味着业务关系消失。依据事实核对映射、方向和基数，不能只凭列名相似认定关联成立；某些关系需要中间表或其他已准备好的映射。

操作必须处于一致的本体上下文中：部署、适用时的域、对象身份及资源引用。沿用会话中已明确的业务意图、访问条件和范围；JOIN 列、已有授权来源等技术事实由 Agent 通过命令、获准的数据工具及随包参考查清。只询问工具无法补齐的业务取舍或访问条件，不要求不懂技术的用户猜技术事实。缺少必要能力时，说明缺少的前提及受影响的业务任务，保留用户要求的结果。

若任务要求保留的关系、资源或权限引用还没有可执行的处理办法，保留当前连接与 ontomap，先完成目标定义草案并说明缺少的访问方式或能力。解决这些依赖后再切换，不能先切换再补救。

关系型数据源的 `fromField`、`toField` 依据实际列及取值确定，同时核对方向和基数。缺少连接键是数据准备缺口，不能因此删除业务关系，也不能凭显示名猜关联。整份替换时，先取得删除类、属性或关系所缺的业务决定；用户已明确授权的变更不重复确认。

需要选域时，按返回的域名称匹配用户要处理的业务范围；仍有歧义才询问，不默认选第一项。令牌和凭据不放进面向用户的报告或公开文件。

## 本技能的边界与分工

本技能负责维护一个业务数据源的本体定义与业务数据：连接已支持的数据源，新建或适配 ontomap，按显式物化/迁移接口演进支持的物理结构，经数据接入写入业务数据，并在适配器不支持时生成结构变更提案，以及导入测试数据包。本技能不负责资源绑定迁移和跨库整库迁移。

与其他技能的边界（不在本技能重复展开细节）：

- **业务知识维护**：新增、编辑、审核、删除或提交业务知识，请使用 `ontoplato-knowledge-governance`（治理读写）或 `ontoplato-knowledge-submit`（平台会话内提交）。
- **问数与查询核对**：用自然语言问数验证模型，请使用 `ontoplato-analyst`；直接执行本体 DSL 或探查类/字段取值，请使用 `ontoplato-query`。
- **动作与指标开发**：开发 Action、MetricView 函数包，请使用 `ontoplato-capability-builder`。
- **应用装配 / 面板编写 / 权限 / 适配器开发**：分别见 `ontoplato-app-builder`、`ontoplato-panel-builder`、`ontoplato-permission`、`ontoplato-adapter-builder`。
