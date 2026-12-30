# 构建与发布

需要了解单仓源码结构、从源码本地构建，或查找公开容器镜像时，读本页。

## 仓库源码结构

OntoPlato 按职能组织在单一仓库根目录：最终应用入口（`apps/`）、共享 TypeScript/Vue/Java 代码包（`packages/`）、内置应用源文件（`applications/`）、中英文内置技能（`skills/`，完整目录见 `skills/README.md`）与公开编排目录（`deploy/`）。只需克隆这一个仓库，即可在仓根直接运行统一的 pnpm 工作区与 Maven 构建，无需另行检出核心仓或维护跨仓 pin。

本地开发工具与全栈启动说明见[本地开发与构建](development.md)。

如果你不需要自己编译源码，只想直接拉取预构建镜像启动服务，改看[安装 OntoPlato](install.md)。

## 公开容器镜像

OntoPlato 预构建的多架构（`amd64`、`arm64`）容器镜像统一发布在 GitHub Container Registry（`ghcr.io/ontomato-ai`）：

| 服务 | 镜像名 | 说明 |
| --- | --- | --- |
| 工作台应用（`workbench`） | `ghcr.io/ontomato-ai/ontoplato-workbench` | 统一前端与工作台 Node 服务 |
| 本体服务 / 数据引擎（`data-engine`） | `ghcr.io/ontomato-ai/ontoplato-data-engine` | 语义模型、数据查询、身份与权限服务 |
| agent 运行时（`agent-runtime`） | `ghcr.io/ontomato-ai/ontoplato-agent-runtime` | 模型调用与沙箱工具执行运行时 |
| 网关（`gateway`） | `ghcr.io/ontomato-ai/ontoplato-gateway` | 整套部署对外的唯一 HTTP 入口 |
| 流程执行面（`praxis`，可选） | `ghcr.io/ontomato-ai/ontoplato-praxis` | 启用 `COMPOSE_PROFILES=praxis` 时使用 |
| 数据治理后端（`data-gov-api`，可选） | `ghcr.io/ontomato-ai/ontoplato-data-gov-api` | 启用 `deploy/docker-compose.datagov.yml` 时使用，内含格物后端、执行器及治理/同步前端静态资源 |
| 数据同步引擎（`sync-engine`，可选） | `ghcr.io/ontomato-ai/ontoplato-sync-engine` | 启用治理叠加时使用，提供同步 API、同步 Worker 与 DAG 源码运行时 |
| 数据同步 DAG Worker（`data-gov-dag`，可选） | `ghcr.io/ontomato-ai/ontoplato-data-gov-dag` | 启用治理叠加时使用，基于同一 `sync-engine` 构建并内置 Node 24、JDK 21，随 `rc`/版本标签由 Watchtower 更新 |

`IMAGE_REGISTRY`（默认 `ghcr.io/ontomato-ai`）控制以上全部 OntoPlato 应用镜像；未启用治理叠加时只拉取五张核心镜像，启用后额外拉取 `ontoplato-data-gov-api`、`ontoplato-sync-engine`、`ontoplato-data-gov-dag` 三张。PostgreSQL（`pgvector/pgvector:pg18`）和可选的 Watchtower（`nickfedor/watchtower:1.23.1`）默认直接使用上游官方镜像；国内网络拉不动时请自行配置 Docker 镜像加速，或通过 `.env` 中的 `POSTGRES_IMAGE`、`WATCHTOWER_IMAGE` 覆盖镜像地址。外部插件不以独立容器发布：外部身份插件与外部数据适配器采用部署目录 Java SPI JAR 形态（`ontoplato-data-engine` 镜像标签 `io.ontomato.identity-api-version` 和 `io.ontomato.adapter-api-version` 分别声明当前期望的插件接口版本），官方外置执行引擎适配器（如双架构 `amd64`/`arm64` 的 `ontoplato:execution-engine-adapter:opencode`，已从默认 `agent-runtime` 镜像移出）以市场包形态由 `agent-runtime` 持久卷管理（现场自备专有执行引擎如 Claude Code 仍按[挂载现场自备执行引擎](configuration.md#site-provided-execution-engines)配置）。全部官方外部插件——数据适配器（达梦 `dm`、DB2 `db2`、Oracle `oracle`，均内置对应厂商 JDBC 驱动）、身份插件（标准 LDAP `standard-ldap`、企业微信自建应用 `wecom`，均内置 `identity-plugins.example.yaml` 占位模板）与执行引擎适配器（`opencode`）——均以官方发布者 `ontoplato` 正式发布在公开插件市场，通过 **超管控制台 → 市场** 在线或离线包安装即可，无需普通安装人自行编译；公开插件仓 [`ontomato-ai/ontoplato-plugins`](https://github.com/ontomato-ai/ontoplato-plugins) 保留为官方插件源码仓与自定义插件构建参考，详见[身份插件开发与安装](../identity-plugins/development-and-install.md)与[数据适配器插件](../capabilities/data-adapter-plugins.md)。

本地需要从源码自行构建单张或整套镜像时，在 OntoPlato 根目录执行 `Makefile` 中对应的镜像构建目标（例如 `make build ARCH=amd64` 或单服务目标 `workbench`、`data-engine`、`agent-runtime`、`gateway`、`praxis`、`data-gov-api`、`sync-engine`、`data-gov-dag`）。

## 分支模型与安装镜像通道

公开 CI 工作流位于 `.github/workflows/pr-checks.yml` 与 `.github/workflows/images.yml`，构建与发布命令位于 `scripts/registry.sh`。每次构建产生不可变的构建标签。`ci/**` 分支彩排仅发布带 `-ci` 的构建标签。

| 触发条件 | 面向安装的镜像标签 / 通道 | CI 守卫与发布说明 |
| --- | --- | --- |
| 推送到 `develop` | `dev`（流动） | 常规 PR 合入 `develop`；仅构建 `linux/amd64` 镜像，构建、许可校验与冒烟测试通过后即发布（合入后整套检查由 `.github/workflows/pr-checks.yml` 独立运行），且可通过仓库变量 `IMAGES_AUTO_BUILD=false` 暂停自动构建。 |
| 推送 `v<主>.<次>.<补>-rc.<N>` 标签 | `<版本>`（固定）、`rc`（流动） | CI 守卫校验目标提交必须是任一 `origin/release/*` 分支的祖先（否则流水线失败），构建并发布双架构（`linux/amd64`、`linux/arm64`）镜像，不动 `latest` 与 `main`。发版规范要求合入 `release/*` 的修复以合并提交（不压单提交）回合 `develop`。 |
| 推送 `v<主>.<次>.<补>` 标签 | `<版本>`（固定）、`latest`（流动） | 验收同版本编号最大的 RC 后，从 `release/<主>.<次>` 快进 `main`。正式标签必须在 `origin/main` 上并与该 RC 指向同一提交。CI 核齐全部双架构镜像后，按摘要复用 RC 镜像索引，保留原构建号。缺少候选或构建不一致时发布失败。 |

其他形状的 `v*` 标签不会构建或发布镜像，也不推送 `<主>.<次>` 次版本流动标签。指向 `develop`、`release/*` 或 `main` 的 PR 以及推送到 `develop` 的提交均触发 `.github/workflows/pr-checks.yml` 运行检查且不发布镜像。
