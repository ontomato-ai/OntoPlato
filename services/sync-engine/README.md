# 同步执行引擎（保留服务）

自 2026-12-08 起，`data-sync-service` 的源码随 OntoPlato 仓库提交，位于本目录。它是**内网执行服务**，不是平台能力的一部分，也不对浏览器暴露。

## 为什么保留为独立服务

- 承担长任务与目标写入：租约、重试、断点续跑、目标适配器。
- 资源画像与失败域和平台不同：批次失败可重试、可续跑，不影响页面可用性。
- 网络位置不同：只经内网通道被平台调用（当前为 Unix socket 或回环 HTTP），无对外端口，不持有用户会话。

## 与平台的边界

输入：**冻结计划** `data-sync-plan/v1`（发布版本、语义与映射校验和、来源范围、目标、质量状态与目标资格）。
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

- 同步界面由平台 SDK 复用原版组件构建，工作台通过内置同步面板加载。宿主仅代理同步 API 和任务上下文，不再加载插件页面。
- API 与 Worker 用同一镜像、不同角色：`DATA_SYNC_SERVICE_ROLE=api|worker`。**仅启动 API 不会消费队列**，部署时必须显式运行 Worker。
- 融合部署仅支持宿主模式（`DATA_SYNC_CONTEXT_MODE=host`，默认），通过治理后端读取发布所需的运行时上下文，不设 `DATA_SYNC_CONTEXT_MODE=offline`，容器编排不使用 `network_mode: host`。

## 与旧仓的关系

`data-gov-fusion/data-sync-service` 不再接收改动；历史提交保留。迁移完成后旧仓 fusion 分支作废。

## 镜像与编排

通过标准 OntoPlato 镜像流水线从源码构建，构建文件为 `services/sync-engine/backend/Dockerfile`：

- `make sync-engine ARCH=amd64|arm64` 发布 API 与普通同步 Worker 镜像 `ghcr.io/ontomato-ai/ontoplato-sync-engine`。
- `make data-gov-dag ARCH=amd64|arm64` 以同一 Dockerfile 的 `data-gov-dag` 目标发布 DAG Worker 镜像 `ghcr.io/ontomato-ai/ontoplato-data-gov-dag`，在同步引擎运行时上内置 Node 24 与 JDK 21，首次启动会幂等登记 `script-dag-package` 后运行 `app.dag_worker`。

融合部署编排见仓根 `deploy/docker-compose.datagov.yml`，数据库连接与内部令牌由部署环境 `.env` 提供，不写入仓库。
