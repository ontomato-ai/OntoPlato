# 服务

- **适用范围**：诊断常依赖的浏览器、工作台 Node 服务、本体服务、agent 运行时、PostgreSQL、外部数据源和日志证据；不描述任何部署的拓扑或当前状态。
- **实现来源**：`packages/workbench-server/src/api/routes/ops-diagnosis.ts`、`packages/workbench-server/src/platform/diagnosis/observe/service-logs.ts`、`packages/workbench-server/resources/runtime-skills/ops-diagnosis/SKILL.md`。

## 运行模型

- 浏览器访问工作台。工作台拥有产品会话和诊断证据入口，并在 agent 运行时里启动模型—工具运行。
- 本体服务拥有本体元数据、业务数据权限、DSL 执行、取数编排、正式数据集执行和业务知识检索。PostgreSQL 保存平台与本体事实，例如 `json_rule` 和知识行。
- 外部业务数据经当前配置的数据适配器读取。本体进程健康不证明配置的数据源可达，也不证明查询对该源合法。

## 现场证据

- `ops.mjs health '{}'` 返回本体服务运维端点的进程和主机资源视图。它不是整部署健康结论，也不覆盖工作台、agent 运行时、PostgreSQL、浏览器或外部数据源。
- `ops.mjs logs ...` 分别读取 `workbench`、`ontology`、`agent-runtime` 的服务日志。PostgreSQL 日志读取是尽力而为且受保留期影响；日志为空不证明没有执行。
- 先用 `ops.mjs resolve`、`run`、`artifact` 建立目标的运行时事实，再选择日志窗口。工具或证据读取失败要和业务查询失败区分开。

## 偏差传播与复核

- 定位最早不可用的依赖，不把最后页面上的说法直接当根因。日志证据缺失只会削弱诊断，不单独证明业务链路失败。
- 服务恢复后，从原失败入口重放最小请求，同时确认用户结果和必要证据恢复。“容器或进程已启动”不等于业务链路恢复。
