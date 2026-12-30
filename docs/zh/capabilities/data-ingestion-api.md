# 本体服务数据接入与显式物化 API

供内部数据接入方（如格物 `sync-engine`）调用。目标数据库连接、方言 DDL、参数绑定和事务全部经由已保存的业务域数据适配器完成；调用方不传裸 SQL 或目标库凭据。

## 鉴权与约定

- 基地址：`http://data-engine:18087`（同一 Compose 网络）或经 `workbench` 代理的 `/api/data-query` 前缀内对应路径。
- 请求头：`X-Ontomato-Query-Service-Token: <ONTOMATO_QUERY_SERVICE_TOKEN>`。
- 每个请求必须显式携带 `domainId`，平台从该域 `business_config` 与 `json_rule` 解析数据源和模型。
- 请求与响应均为 JSON；不接受 `CREATE`、`ALTER` 等 SQL 字符串。
- 当前共享 JDBC 底座支持 PostgreSQL、MySQL/MariaDB、SQL Server、DuckDB、GaussDB/openGauss、Oracle、达梦 DM8 与 IBM DB2。其他适配器返回 `422 / DATA_ADAPTER_CAPABILITY_UNSUPPORTED`；数据库账号无 DDL/DML 权限或类型转换失败返回 `409 / DATA_SOURCE_OPERATION_FAILED`。

## 显式物化

`POST /internal/ontology/data/materialize`

```json
{
  "domainId": "crm",
  "classNames": ["customer", "sales_order"],
  "relationshipNames": ["customer_owns_sales_order"]
}
```

常规物化幂等且只增不删：创建缺失类表、补齐缺失可空属性列、创建缺失 `n:n` 中间表；不删除未知表列，不改已有列类型，不写账本表或关系查询视图。响应中的 `createdTables`、`existingTables`、`addedColumns`、`createdRelationshipTables`、`existingRelationshipTables` 是本次执行回执。重复调用不会再产生创建项。

## 显式改名与改类型

`POST /internal/ontology/data/migrate`

每次请求只接受一个显式迁移操作；需要多项变更时逐次调用，避免跨 DDL 部分成功。

```json
{
  "domainId": "crm",
  "operations": [
    {
      "kind": "rename_column",
      "className": "customer",
      "attributeName": "name",
      "newName": "customer_name"
    }
  ]
}
```

`kind` 可选：

- `rename_table`：`className`、`newName`
- `rename_column`：`className`、`attributeName`、`newName`
- `change_column_type`：`className`、`attributeName`、`newType`

服务先校验模型引用并同步关系字段/Interface 映射，再由适配器执行物理迁移。`newType` 使用本体属性类型（`varchar`、`text`、`int`、`long`、`float`、`double`、`boolean`、`date`、`timestamp`、`datetime`、`vector`）。存量值无法转换时数据库报错，原列与数据保留。

Oracle 的存量列改类型使用影子列执行 `CAST`，转换失败会删除影子列并保留原列原值；DB2 在 `SET DATA TYPE` 后自动执行 `REORG TABLE`，避免表停留在 REORG PENDING 状态。

## 对象批量写入

`POST /internal/ontology/data/objects/upsert`

```json
{
  "domainId": "crm",
  "className": "customer",
  "objects": [
    {"id": "C001", "name": "Acme", "level": "A"},
    {"id": "C002", "name": "Globex", "level": "B"}
  ]
}
```

按类声明的唯一主键幂等 upsert。每行可只带部分启用属性：已有对象仅更新该行提供的非主键属性，新对象按该行字段插入。未知或已停用属性会被拒绝。

`POST /internal/ontology/data/objects/delete`

```json
{
  "domainId": "crm",
  "className": "customer",
  "keys": [{"id": "C002"}]
}
```

按显式主键删除，不接受条件表达式或空键列表。

## 关系边批量同步

`POST /internal/ontology/data/relations/upsert`

`POST /internal/ontology/data/relations/delete`

```json
{
  "domainId": "crm",
  "relations": [
    {
      "relationName": "customer_owns_sales_order",
      "sourceClassName": "customer",
      "sourceId": "C001",
      "targetClassName": "sales_order",
      "targetId": "SO-1001"
    }
  ]
}
```

关系按 ontomap 声明执行：`n:n` 写幂等中间表，`fk` 更新实际持有外键的一端，`graph` 关系在关系型适配器上被明确拒绝。删除关系只移除该边或清空可变外键，不删除端点对象。

## 回执与错误

批量对象/关系响应形如：

```json
{"adapterType":"postgresql","operation":"upsert","requested":2,"affected":2}
```

错误使用统一结构：

```json
{
  "error": {"code": "DATA_SOURCE_OPERATION_FAILED", "message": "..."},
  "correlationId": "..."
}
```

调用方应以 HTTP 状态和回执为准决定重试；平台已保证单个请求内批量写入事务、显式物化幂等和改名/改类型失败不静默改模型。
