# 系统索引与表初始化失败导致启动或链路异常

- **适用范围**：本体服务启动、PostgreSQL 初始化，以及查询和知识链路所需的元数据表。
- **机制来源**：`packages/data-engine-core/src/main/java/io/ontomato/dataengine/dao/JSONRuleDao.java`、`dao/KnowledgeDao.java` 等 DAO 启动初始化。

## 现象

- 本体服务启动失败，或未能提供服务就退出。
- 服务已启动，但元数据读取、查询执行或业务知识操作因必需行/表缺失而失败。

## 可能原因

- DAO 启动初始化创建必需表时，PostgreSQL 不可达或 schema/数据库配置错误。多个 DAO 在 `@PostConstruct` 执行 `CREATE TABLE IF NOT EXISTS`；未捕获失败会阻止 Spring Bean 启动。
- `json_rule` 存在但当前域没有可用内容。查询元数据、权限可见性、DSL 校验和取数范围都依赖它。
- `KnowledgeDao` 对 pgvector 扩展创建失败只记录警告；不要把这条警告单独当成启动失败证明，要确认真正的首个异常。

## 验证定位

1. 读取本体服务启动日志，定位第一个初始化异常，而不是最后的下游错误。
2. 启动后用 `ops.mjs metadata '{"format":"json"}'` 读取当前元数据，确认该域是否有非空 `classDef` 和预期关系定义。
3. `ops.mjs health '{}'` 只能报告已经运行的进程；健康证据缺失不能证明是哪一步初始化失败。
4. 手工 DDL 或数据修复是特权恢复动作，不是诊断结论。任何变更前先确认根因并获得授权。

## 何时排除

- 服务健康，只是某一个类、字段或关系缺失——改用元数据条目。
- 本体启动日志正常，而工作台、agent 运行时或浏览器失败——转 [服务](services.md)。
