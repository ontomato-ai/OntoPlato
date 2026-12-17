# DataGov 融合

DataGov 作为平台应用提供治理工作台和数据同步入口。本文面向部署和运维人员，说明应用可见性、数据隔离和部署验证。

## 应用与权限

- 在工作台打开数据治理应用。应用入口和面板授权按平台域配置。
- 应用可见不代表拥有治理项目访问权限。治理服务按平台域与治理项目的绑定隔离数据。
- 数据同步引擎在宿主模式下运行，通过治理后端读取发布所需的运行时上下文。

## 部署与验证

1. 先按 [安装 OntoPlato](../deployment/install.md) 部署平台，再在 `.env` 的 `COMPOSE_FILE` 中叠加 `deploy/docker-compose.datagov.yml` 并配置共享密钥与数据库，启动治理后端、执行器、Redis 与同步引擎（`ontoplato-data-gov-api` 与 `ontoplato-sync-engine` 随主流水线构建发布，治理与同步前端静态资源打在 `ontoplato-data-gov-api` 镜像内）。
2. 格物（`app-datagov-workbench`）是平台内置应用：应用声明与内置面板随镜像发布，数据引擎启动时自动对账注册并进入域默认侧栏，无需手工登记应用或改库补权限；用任一域成员打开「格物」，确认能正常进入本域的治理项目。
3. 核对同步引擎健康状态与宿主模式（容器内网 `http://datagov-sync-api:19081/health` 与 `/runtime-mode`），确认同步页面可访问且发布 worker 正常处理批次；通过 `docker compose ps` 检查 `datagov-backend`、`datagov-worker`、`datagov-sync-api`、`datagov-sync-worker` 与 `datagov-redis` 均处于健康状态。
