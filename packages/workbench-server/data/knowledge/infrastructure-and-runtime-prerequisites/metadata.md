# 元数据

- **适用范围**：本体 JSONRule、按权限和运行范围过滤后的可见元数据，以及各适配器背后的实际 schema 与数据事实。
- **实现来源**：`packages/data-engine-core/src/main/java/io/ontomato/dataengine/service/impl/AdminServiceImpl.java`、`service/OntologyQueryService.java`、`util/DBSchemaUtil.java`，以及 `packages/workbench-server/src/api/routes/ops-diagnosis.ts` 的证据元数据入口。

## 作用与依赖

- 存储的 JSONRule 携带 `datasetdesc`、`classDef`、`relationship_rule`。类定义携带规范类名、启用属性、类型、主键标记和说明；关系携带两端类。管理投影可能使用 `classDefs`、`relationshipDefs` 这类整理后的名字，不要和存储键混淆。
- 现行取数链路没有独立的规划 Agent。智能助手先拿到本体概览并启动取数员；取数员使用已受理的问题、业务知识、类范围、可见概览、schema、关系和 DSL 参考。
- 调用方可见的元数据会按数据权限和运行类范围过滤。某个类不在可见元数据里，可能是本体没有、超出本次范围，或执行身份不可读；这是三种不同原因。
- 查询边界只把类名前导斜杠的写法归一到 schema 自己的拼写，其它未知名字不改写。临时表只有同一 DSL 中较早步骤保存过才有效。
- 本体服务不另存一份所有外部源 schema 的权威副本。适配器映射和源侧命名要通过当前适配器和只读查询证据核对。

## 现场证据

- `ops.mjs metadata '{"format":"json"}'` 读取原始本体 schema；`format=markdown` 读取生成的数据集说明 Markdown。二者都是当前读取，不是原失败轮次冻结的事实。
- 优先读失败轮的运行时产物，确认取数员当时实际看到和提交了什么：已受理输入、范围、配方或查询逻辑包、来源分析、输出回执和最终回复。当前元数据只用于核对同一原因是否仍存在。
- `ops.mjs query` 只用于窄的只读假设验证。它返回的是带调用者权限的预览，不证明完整总体。

## 偏差传播与复核

- 元数据偏差可表现为可见范围缺失、本体拒绝、适配器源侧错误或合法但为空的结果。先定位第一个发生偏离的层，不要把最终现象笼统写成“元数据问题”。
- 处置后重新读取元数据，并用原问题重测；确认取数输入、正式输出和用户可见答复一致恢复，而不是只看某一个中间产物。
