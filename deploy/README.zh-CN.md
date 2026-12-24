# OntoPlato Docker Compose 部署文件说明

[English](README.md) | [简体中文](README.zh-CN.md)

本目录存放 OntoPlato 的 Docker Compose 编排文件、环境变量模板、PostgreSQL 初始化脚本、密钥生成与沙箱预检脚本，以及外部身份插件配置模板。

## 文件说明

| 文件 | 用途 |
| --- | --- |
| `docker-compose.yml` | 主编排文件，包含 `postgres`、`data-engine`、`agent-runtime`、`workbench`、`gateway` 及可选的 `praxis` profile。 |
| `docker-compose.registry.yml` | 镜像仓库覆写编排文件，显式从容器镜像仓库拉取各应用镜像（`IMAGE_REGISTRY`，默认 `ghcr.io/ontomato-ai`）。 |
| `docker-compose.autoupdate.yml` | 可选的 Watchtower 自动更新编排文件（仅建议用于开发/测试环境）。 |
| `.env.example` | 环境变量参考模板，部署前复制为 `.env` 使用。 |
| `initdb.sh` | PostgreSQL 首次初始化脚本，按 `.env` 中的 `DATA_ENGINE_DB` 创建数据引擎库（默认 `ontoplato_engine`）。 |
| `prepare-env.py` | 为 `.env` 补齐缺失的服务内部、认证与 DataGov 共享密钥（保留已有值），并执行 `agent-runtime` 沙箱预检（`--sandbox-preflight`）。 |
| `runtime_policy.py` | `prepare-env.py` 调用的辅助模块，用于加载 `agent-runtime` 宿主机 AppArmor/SELinux 策略并校验 Compose 安全配置。 |
| `identity-plugins.example.yaml` | 外部身份插件登记清单模板（配合 `backend_data/identity-plugins/<插件ID>/` 使用）。 |

## 相关文档

安装、配置与运维步骤统一维护在 `docs/zh/`：

- [安装 OntoPlato](../docs/zh/deployment/install.md) — 环境要求、Docker Compose 首次部署与初始化
- [配置 OntoPlato](../docs/zh/deployment/configuration.md) — `.env` 参数说明、密钥保管、可选服务与域配置
- [运维](../docs/zh/deployment/operations.md) — 版本核对、日志查看、备份恢复与版本更新
- [数据适配器插件](../docs/zh/capabilities/data-adapter-plugins.md) — 安装外部数据源适配器插件
- [身份插件开发与安装](../docs/zh/identity-plugins/development-and-install.md) — 安装与配置外部身份插件
