# 同步执行引擎（保留服务）

自 2026-12-08 起，`data-sync-service` 的源码随 OntoPlato 仓库提交，位于本目录。它是**内网执行服务**，不是平台能力的一部分，也不对浏览器暴露。

## 为什么保留为独立服务

- 承担长任务与目标写入：租约、重试、断点续跑、目标适配器。
- 资源画像与失败域和平台不同：批次失败可重试、可续跑，不影响页面可用性。
- 网络位置不同：只经内网通道被平台调用（当前为 Unix socket 或回环 HTTP），无对外端口，不持有用户会话。

## 与平台的边界

输入：**冻结计划**（发布版本、语义与映射校验和、来源范围、目标、质量状态与目标资格）。
输出：**批次 / 任务 / 回执**（`success`、`completed_at`、项目与批次标识）。

平台侧读法只投影列表与详情所需字段，不传原始日志、产物或目标配置。

## 目录

```
backend/         FastAPI 应用：plan 校验、pipeline、目标适配器、回执、Worker 入口
frontend/        同步界面源码（随治理应用一起构建与发布）
```

## 目标适配器扩展点

新增一种目标系统只改 `backend/app/targets/` 下的适配器与注册表，不改平台代码，也不恢复远程插件机制。新增适配器需要：注册表条目、连接配置校验、幂等写入语义、回执字段映射，以及一次隔离环境的真实写入验收。

## 运行形态

- API 与 Worker 用同一镜像、不同角色：`DATA_SYNC_SERVICE_ROLE=api|worker|combined`。**仅启动 API 不会消费队列**，交付时必须显式部署 Worker。
- 离线（`DATA_SYNC_CONTEXT_MODE=offline`）模式下，来源信息取自冻结计划，不再查询旧 DataGov 主库。
- 独立来源库需要原行视图（`data_sync_source_rows_v1`/`v2`）与关系函数；用 `tools/fusion/check_sync_source.py` 预检。

## 与旧仓的关系

`data-gov-fusion/data-sync-service` 不再接收改动；历史提交保留。迁移完成后旧仓 fusion 分支作废。
