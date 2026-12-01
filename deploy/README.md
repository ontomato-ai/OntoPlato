# OntoPlato Docker Compose 部署参考

本目录提供 OntoPlato 的 Docker Compose 编排文件、环境变量模板、初始化 SQL、密钥与沙箱预检脚本及可选扩展配置。镜像默认来自 `ghcr.io/ontomato-ai`（可通过 `.env` 中的 `IMAGE_REGISTRY` 覆盖）。

## 文件说明

- `docker-compose.yml`：主编排文件（PostgreSQL、Data Engine、Agent Runtime、Workbench、Gateway，及可选的 `praxis` / `identity-plugin-ldap` profile）
- `docker-compose.registry.yml`：镜像仓库覆写编排文件（用于显式指定从镜像仓库拉取各应用镜像）
- `docker-compose.autoupdate.yml`：可选自动更新编排（Watchtower）
- `docker-compose.plugins.example.yml` 与 `identity-plugins.example.yaml`：统一认证插件挂载示例
- `.env.example`：环境变量配置模板
- `initdb.sql`：PostgreSQL 首次初始化脚本
- `prepare-env.py` 与 `runtime_policy.py`：生成 `.env` 运行时密钥与执行 `agent-runtime` 沙箱预检的脚本

## 快速开始

宿主机需提前安装 **Docker 26+**（含 Docker Compose v2 插件）、**Python 3.8+** 和 `openssl`。

```bash
git clone https://github.com/ontomato-ai/OntoPlato.git
cd OntoPlato/deploy
cp .env.example .env
cat >> .env <<EOF
ARCH=arm64
ONTOMATO_VERSION=5.0.0-preview
POSTGRES_PASSWORD=$(openssl rand -hex 16)
ONTOMATO_MODEL_RUNTIME_TOKEN=$(openssl rand -hex 24)
ONTOMATO_INITIAL_SUPER_ADMIN_PASSWORD=<自己设的初始超管密码>
PUBLIC_HOST=<本机 IP 或域名>
EOF
python3 prepare-env.py .env
docker compose pull
python3 prepare-env.py .env --sandbox-preflight
docker compose up -d --wait
```

- `ARCH` 按服务器架构填写 `amd64` 或 `arm64`。
- PostgreSQL（`pgvector/pgvector:pg18`）与可选自动更新 Watchtower（`nickfedor/watchtower:1.23.1`）默认使用上游官方镜像（应用镜像默认来自 `ghcr.io/ontomato-ai`）；国内网络如拉不动，请自行配置 Docker 镜像加速或在 `.env` 中覆盖 `POSTGRES_IMAGE` / `WATCHTOWER_IMAGE`。
- `docker compose up -d --wait` 返回后，请等待约 **30 秒** 再打开页面（前约 10 秒工作台尚在启动，网关可能短暂返回 `502`）。
- 浏览器打开 `http://<PUBLIC_HOST>:3000`，使用 `superAdmin` 与上方设置的初始超管密码登录。
- 新装的系统是空的：超管登录后先**新建域**并创建域管理员；域管理员登录后在 **系统设置 → 服务商和模型** 添加服务商与模型，再到 **模型用途** 同时选定域默认对话模型与向量模型（两项都选才能保存；如对话服务商不提供向量模型，需另配一个提供向量模型的服务商）；问数前还需连接数据源并建本体。

## 可选专有数据库驱动（达梦 / DB2 / Oracle）

OntoPlato 保留达梦、IBM DB2、Oracle 适配器，但不随镜像分发这三份专有 JDBC 驱动 JAR。如需连接上述数据库，请自行获取对应驱动（如 `DmJdbcDriver18.jar`、`jcc.jar` / `db2jcc4.jar`、`ojdbc8.jar` / `ojdbc11.jar`）并放入 `deploy/backend_data/drivers/`（容器内 `/deploy/drivers/`），随后重启数据引擎：

```bash
docker compose restart datarag
```

## 同发布线更新

更新前先备份数据库与包含原盐的 `.env`，在 `.env` 中更新 `ONTOMATO_VERSION`，然后执行：

```bash
docker compose pull
python3 prepare-env.py .env --sandbox-preflight
docker compose up -d --wait
```

## 完整文档

- 安装与首次初始化：[`docs/zh/deployment/install.md`](../docs/zh/deployment/install.md) / [`docs/en/deployment/install.md`](../docs/en/deployment/install.md)
- 环境变量与密钥保管：[`docs/zh/deployment/configuration.md`](../docs/zh/deployment/configuration.md) / [`docs/en/deployment/configuration.md`](../docs/en/deployment/configuration.md)
- 日常运维与更新：[`docs/zh/deployment/operations.md`](../docs/zh/deployment/operations.md) / [`docs/en/deployment/operations.md`](../docs/en/deployment/operations.md)
- 统一认证插件接入：[`docs/zh/identity-plugins/fde-guide.md`](../docs/zh/identity-plugins/fde-guide.md) / [`docs/en/identity-plugins/fde-guide.md`](../docs/en/identity-plugins/fde-guide.md)
