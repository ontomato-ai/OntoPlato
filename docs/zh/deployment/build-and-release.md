# 构建与发布

需要从源码本地构建、确认双仓怎么配对，或查找公开容器镜像时，读本页。

## 双仓源码配对

OntoPlato 依赖相邻目录里的公共仓 Ontomato 源码。拉取代码时，把两个仓库放在同一级父目录下，确保 OntoPlato 可以通过 `../ontomato` 访问到公共仓。

为了保证前后端契约和技能版本一致，构建前按当前分支的[公共源码 pin](../../../scripts/ci-public-pin) 把 `../ontomato` 切到对应提交。共享底座的目录结构与本地构建工具见 [Ontomato 开发文档](https://github.com/ontomato-ai/Ontomato/blob/develop/docs/development.md)。

如果你不需要自己编译源码，只想直接拉取预构建镜像启动服务，改看[安装](install.md)。

## 公开容器镜像

OntoPlato 预构建的多架构（`amd64`、`arm64`）容器镜像统一发布在 GitHub Container Registry（`ghcr.io/ontomato-ai`）：

| 服务 | 镜像名 | 说明 |
| --- | --- | --- |
| 工作台应用（`data-agent`） | `ghcr.io/ontomato-ai/ontoplato-workbench` | 统一前端与工作台 Node 服务 |
| 本体服务 / 数据引擎（`datarag`） | `ghcr.io/ontomato-ai/ontoplato-data-engine` | 语义模型、数据查询、身份与权限服务 |
| Agent 运行时（`agent-runtime`） | `ghcr.io/ontomato-ai/ontoplato-agent-runtime` | 模型调用与沙箱工具执行运行时 |
| 网关（`gateway`） | `ghcr.io/ontomato-ai/ontoplato-gateway` | 整套部署对外的唯一 HTTP 入口 |
| 流程执行面（`praxis`，可选） | `ghcr.io/ontomato-ai/ontoplato-praxis` | 启用 `COMPOSE_PROFILES=praxis` 时使用 |
| 标准 LDAP 插件（`identity-plugin-ldap`，可选） | `ghcr.io/ontomato-ai/ontoplato-identity-plugin-ldap` | 启用 `COMPOSE_PROFILES=identity-plugin-ldap` 时使用（预览版暂未公开预构建镜像，可本地用 `make identity-plugin-ldap` 构建） |

`IMAGE_REGISTRY`（默认 `ghcr.io/ontomato-ai`）仅控制以上 6 张 OntoPlato 应用镜像。PostgreSQL（`pgvector/pgvector:pg18`）和可选的 Watchtower（`nickfedor/watchtower:1.23.1`）默认直接使用上游官方镜像；国内网络拉不动时请自行配置 Docker 镜像加速，或通过 `.env` 中的 `POSTGRES_IMAGE`、`WATCHTOWER_IMAGE` 覆盖镜像地址。

本地需要从源码自行构建单张或整套镜像时，在 OntoPlato 根目录执行 `Makefile` 中对应的镜像构建目标（例如 `make build ARCH=amd64` 或单服务目标 `workbench`、`data-engine`、`agent-runtime`、`gateway`、`praxis`、`identity-plugin-ldap`）。

<!-- 草稿：后续 GitHub Actions 公开构建与发版工作流落地后，补充工作流文件链接与发版标签约定。 -->
