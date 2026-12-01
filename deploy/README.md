# OntoPlato Docker Compose 部署参考

本目录提供 OntoPlato 的 Docker Compose 编排文件、环境变量模板、初始化 SQL 与可选扩展配置。镜像默认来自 `ghcr.io/ontomato-ai`（可通过 `.env` 中的 `IMAGE_REGISTRY` 覆盖）。

## 文件说明

- `docker-compose.yml`：主编排文件（PostgreSQL、Data Engine、Agent Runtime、Workbench、Gateway，及可选的 `praxis` / `identity-plugin-ldap` profile）
- `docker-compose.registry.yml`：镜像仓库覆写编排文件（用于显式指定从镜像仓库拉取各应用镜像）
- `docker-compose.autoupdate.yml`：可选自动更新编排（Watchtower）
- `docker-compose.plugins.example.yml` 与 `identity-plugins.example.yaml`：统一认证插件挂载示例
- `.env.example`：环境变量配置模板
- `initdb.sql`：PostgreSQL 首次初始化脚本
- `prepare-env.py`：生成或校验 `.env` 运行时密钥的辅助脚本

## 快速开始

```bash
cd deploy
cp .env.example .env
# 编辑 .env，填写 ONTOMATO_VERSION、PUBLIC_HOST、POSTGRES_PASSWORD、ONTOMATO_INITIAL_SUPER_ADMIN_PASSWORD 等配置
python3 prepare-env.py .env
docker compose pull
docker compose up -d
```

同发布线更新时，先备份数据库与 `.env`，在 `.env` 中更新 `ONTOMATO_VERSION`，然后执行：

```bash
docker compose pull && docker compose up -d
```

## 完整文档

- 安装与首次初始化：[`docs/zh/deployment/install.md`](../docs/zh/deployment/install.md) / [`docs/en/deployment/install.md`](../docs/en/deployment/install.md)
- 环境变量与密钥保管：[`docs/zh/deployment/configuration.md`](../docs/zh/deployment/configuration.md) / [`docs/en/deployment/configuration.md`](../docs/en/deployment/configuration.md)
- 日常运维与更新：[`docs/zh/deployment/operations.md`](../docs/zh/deployment/operations.md) / [`docs/en/deployment/operations.md`](../docs/en/deployment/operations.md)
- 统一认证插件接入：[`docs/zh/identity-plugins/fde-guide.md`](../docs/zh/identity-plugins/fde-guide.md) / [`docs/en/identity-plugins/fde-guide.md`](../docs/en/identity-plugins/fde-guide.md)
