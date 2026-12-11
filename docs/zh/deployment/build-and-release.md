# 构建与发布

需要了解单仓源码结构、从源码本地构建，或查找公开容器镜像时，读本页。

## 仓库源码结构

OntoPlato 按职能组织在单一仓库根目录：最终应用入口（`apps/`）、共享 TypeScript/Vue/Java 代码包（`packages/`）、内置应用源文件（`applications/`）、全部 20 个中英文内置技能（`skills/`）与公开编排目录（`deploy/`）。只需克隆这一个仓库，即可在仓根直接运行统一的 pnpm 工作区与 Maven 构建，无需另行检出核心仓或维护跨仓 pin。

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

`IMAGE_REGISTRY`（默认 `ghcr.io/ontomato-ai`）仅控制以上 5 张 OntoPlato 应用镜像。PostgreSQL（`pgvector/pgvector:pg18`）和可选的 Watchtower（`nickfedor/watchtower:1.23.1`）默认直接使用上游官方镜像；国内网络拉不动时请自行配置 Docker 镜像加速，或通过 `.env` 中的 `POSTGRES_IMAGE`、`WATCHTOWER_IMAGE` 覆盖镜像地址。外部身份插件与外部数据适配器插件均采用部署目录 Java SPI JAR 形态，不以独立容器发布：`ontoplato-data-engine` 镜像标签 `io.ontomato.identity-api-version` 和 `io.ontomato.adapter-api-version` 分别声明当前期望的插件接口版本；官方外部数据适配器（达梦、DB2、Oracle）与官方身份插件（标准 LDAP `standard-ldap`、企业微信自建应用 `wecom`）托管在公开插件仓 [`ontomato-ai/ontoplato-plugins`](https://github.com/ontomato-ai/ontoplato-plugins)，接入与构建方式见[身份插件开发与安装](../identity-plugins/development-and-install.md)与[数据适配器插件](../capabilities/data-adapter-plugins.md)。

本地需要从源码自行构建单张或整套镜像时，在 OntoPlato 根目录执行 `Makefile` 中对应的镜像构建目标（例如 `make build ARCH=amd64` 或单服务目标 `workbench`、`data-engine`、`agent-runtime`、`gateway`、`praxis`）。

## 分支模型与安装镜像通道

公开 CI 工作流位于 `.github/workflows/pr-checks.yml` 与 `.github/workflows/images.yml`，镜像构建、冒烟、标签守卫与多架构发布步骤位于 `scripts/registry.sh`。下表列出供部署与安装选用的版本标签与流动通道（每次发布同时生成不可变构建标签；`ci/**` 彩排分支仅推送带 `-ci` 的构建标签用于演练，不会移动下方版本标签或通道）：

| 触发条件 | 面向安装的镜像标签 / 通道 | CI 守卫与发布说明 |
| --- | --- | --- |
| 推送到 `develop` | `dev`（流动） | 常规 PR 合入 `develop`；双架构镜像构建、许可校验与冒烟测试通过后即发布（合入后整套检查由 `.github/workflows/pr-checks.yml` 独立运行），且可通过仓库变量 `IMAGES_AUTO_BUILD=false` 暂停自动构建。 |
| 推送 `v<主>.<次>.<补>-rc.<N>` 标签 | `<版本>`（固定）、`rc`（流动） | CI 守卫校验目标提交必须是任一 `origin/release/*` 分支的祖先（否则流水线失败），不动 `latest` 与 `main`。发版规范要求合入 `release/*` 的修复以合并提交（不压单提交）回合 `develop`。 |
| 推送 `v<主>.<次>.<补>` 标签 | `<版本>`（固定）、`latest`（流动） | `main` 仅承载正式版（从 `release/<主>.<次>` 快进）；CI 守卫校验目标提交必须位于 `origin/main` 上，否则流水线失败。 |

其他形状的 `v*` 标签不会构建或发布镜像，也不推送 `<主>.<次>` 次版本流动标签。指向 `develop`、`release/*` 或 `main` 的 PR 以及推送到 `develop` 的提交均触发 `.github/workflows/pr-checks.yml` 运行检查且不发布镜像。
