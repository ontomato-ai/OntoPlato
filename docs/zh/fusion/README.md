# DataGov 融合

DataGov 作为平台应用提供治理工作台和数据同步入口。本文面向部署和运维人员，说明应用可见性、数据隔离和部署验证。

## 应用与权限

- 在工作台打开数据治理应用。应用入口和面板授权按平台域配置。
- 应用可见不代表拥有治理项目访问权限。治理服务按平台域与治理项目的绑定隔离数据。
- 数据同步引擎在宿主模式下运行，通过治理后端读取发布所需的运行时上下文。

## 部署与验证

1. 先按 [安装 OntoPlato](../deployment/install.md) 部署平台，再在 `.env` 的 `COMPOSE_FILE` 中叠加 `deploy/docker-compose.datagov.yml` 并配置共享密钥与数据库，启动治理后端、执行器、Redis 与同步引擎（`ontoplato-data-gov-api` 与 `ontoplato-sync-engine` 随主流水线构建发布，治理与同步前端静态资源打在 `ontoplato-data-gov-api` 镜像内）。
2. 格物（`app-datagov-workbench`）是平台内置应用：应用声明与内置面板随镜像发布，数据引擎启动时自动对账注册并进入所有域的默认侧栏，无需再手工登记应用或补权限；用任一域成员打开「格物」，确认能正常进入本域的治理项目。
3. 核对同步引擎健康状态与宿主模式（容器内网 `http://datagov-sync-api:19081/health` 与 `/runtime-mode`），确认同步页面可访问且发布 worker 正常处理批次；通过 `docker compose ps` 检查 `datagov-backend`、`datagov-worker`、`datagov-sync-api`、`datagov-sync-worker` 与 `datagov-redis` 均处于健康状态。

## 默认应用与模型配置

- 格物（`app-datagov-workbench`）是平台内置应用：`packages/data-engine-core/src/main/resources/applications/app-datagov-workbench.json` 声明应用与原生 `panels` 入口，面板源在 `packages/builtin-panels/governance/datagov-workbench/` 并编入 `builtin-product-catalog.generated.json`。新平台的默认清单由 `RailDefaults.FACTORY_APPLICATIONS` 提供；已有自定义默认清单的域由 `deploy/fusion/ensure_datagov_app.sql` 追加，不覆盖管理员排序。旧版平台可继续用该脚本把应用行的 `rail` 置为 `top`、`sort` 置为 46。
- 治理侧模型由 `datagov-backend` 启动后的后台任务自动同步：它通过 `deploy/docker-compose.datagov.yml` 注入的 `PLATFORM_DATABASE_URL` 直接读取同一 PostgreSQL 中平台 `agent_runtime.model_settings`，用 `ONTOMATO_MODEL_RUNTIME_TOKEN` 解封连接密钥，把默认模型、轻量模型（未单配时沿用默认）和向量嵌入模型写入治理侧 `llm_configs`；平台库未就绪或密钥缺失时自动重试，部署者无需安装 cron 或执行任何脚本。旧栈仍可选用 `scripts/fusion/install_model_sync.sh` 的定时投影（env 必须 `export KEY=value` 且 `export PATH=...`）。
