---
name: ontoplato-ops-diagnosis
description: 基于已授权的只读观测证据（服务日志、运行时会话与产物、配置、健康状态、元数据、只读 DSL 查询与运维知识）诊断 OntoPlato 问答或服务故障。
compatibility: 需要 Node.js 24 或更高版本，以及具备只读运维观测权限的凭据。
---

# 运维诊断

先明确用户现象与期望结果。在筛选日志之前先解析传入的助手运行（`assistant-run`）、回合键（`turn`）或自动测试用例（`autotest-case`）。一次“答复成功”不等于业务正确；缺少期望口径或结果时先向用户问清。

在平台运行工作区或外部 Agent Skills 环境中均使用同一 CLI（`<this-skill>` 指本 `SKILL.md` 所在目录）：

```sh
node <this-skill>/scripts/ops.mjs resolve '{"kind":"assistant-run","sessionId":"SESSION_UUID","runId":"RUN_UUID"}'
node <this-skill>/scripts/ops.mjs logs '{"service":"workbench","correlationId":"CORRELATION","from":"2026-10-29T00:00:00.000Z","to":"2026-10-29T00:05:00.000Z","limit":20}'
node <this-skill>/scripts/ops.mjs run '{"owner":"workbench","sessionId":"SESSION_UUID","runId":"RUN_UUID"}'
node <this-skill>/scripts/ops.mjs artifact '{"owner":"ontology","sessionId":"SESSION_UUID","artifactId":"ARTIFACT_UUID","content":true}'
node <this-skill>/scripts/ops.mjs query '{"query":{"answer":{"steps":[{"graph":{"pattern_logic":"and","patterns":[{"objects":[{"idx":0,"variable":"item","class":"CLASS"}],"relationship":[]}]},"output":{"to_user":true,"fields":[{"variable":"item","field":"FIELD","as":"value"}],"limit":{"count":1,"offset":0}}}]}},"limit":1}'
node <this-skill>/scripts/ops.mjs config '{}'
node <this-skill>/scripts/ops.mjs health '{}'
node <this-skill>/scripts/ops.mjs metadata '{"format":"json"}'
node <this-skill>/scripts/ops.mjs knowledge '{"path":"index.md"}'
```

`query` 仅接受单个只读 DSL 对象（非空 `answer.steps`），类名与字段名取自 `metadata`，通过 DSL `output.limit` 与外层 `limit` 限制预览规模；多对象连接聚合须按 `ontoplato-query` 规范先保存临时表再统计。不暴露原始 SQL、Action、定时函数、Python 执行或任何环境写操作。`session` 接受 `owner`/`sessionId`；`artifact` 默认读元信息，`content:true` 读取不可变字节流，可选 `out:"work/source.ext"` 保存到当前工作区（从不读宿主机路径）。`resolve` 同时支持 `{kind:"turn",turnKey}` 与 `{kind:"autotest-case",testRunId,caseId}`。`knowledge {}` 列出运维知识树。

平台内运行时（`ONTOMATO_SKILL_SCENARIO=platform`），宿主把 `ONTOMATO_WORKBENCH_URL` 指向 `/api/observe/evidence` 回调前缀并注入 `ONTOMATO_EXECUTION_CALLBACK`。平台外运行时，将 `ONTOMATO_WORKBENCH_URL` 设为 `/api` 之前的工作台基址，并配置 `ONTOMATO_TK` 或 `ONTOMATO_API_KEY`（二选一，凭据不作为命令参数传递）。

独立排查各服务（`workbench`、`ontology`、`agent-runtime`），翻页沿用同一过滤条件与 `nextCursor`。不要凭前缀猜身份、覆盖目标 `correlationId`，或把空日志当成未执行。无法访问某个本体源属于证据缺口，切勿换身份或试探提权接口。

综合比对用户可见结果、运行时工具/产物事实、服务错误与当前受权数据；用 `query` 验证具体假设时保留 `receivedRowCount` 与 `upstreamTruncation`，绝不拿抽样推算全量。最终报告须指明**最早有证据支撑的偏差环节**、引用的运行/产物/事件 ID、查询时间窗、证据覆盖缺口与建议的下一步操作（建议修复不等于已修复）。禁止批量倾倒日志、从日志还原提示词、执行宿主机命令、扫描宿主机文件或在未经用户明确操作的情况下重跑任务复现故障。
