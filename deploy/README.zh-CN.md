# OntoPlato Docker Compose 部署参考

[English](README.md) | [简体中文](README.zh-CN.md)

本目录提供 OntoPlato 的 Docker Compose 编排文件、环境变量模板、PostgreSQL 初始化脚本、密钥与沙箱预检脚本及可选扩展配置。应用镜像默认来自 `ghcr.io/ontomato-ai`（可通过 `.env` 中的 `IMAGE_REGISTRY` 覆盖）；PostgreSQL 与可选 Watchtower 默认使用 Docker Hub 上游官方镜像。

## 文件说明

- `docker-compose.yml`：主编排文件（`postgres`、`data-engine`、`agent-runtime`、`workbench`、`gateway`，以及可选的 `praxis` profile）
- `docker-compose.registry.yml`：镜像仓库覆写编排文件（用于显式指定从镜像仓库拉取各应用镜像）
- `docker-compose.autoupdate.yml`：可选自动更新编排（Watchtower）
- `identity-plugins.example.yaml`：身份插件登记清单示例（配合 `backend_data/identity-plugins/<插件ID>/` 使用）
- `.env.example`：环境变量配置模板（项目名、数据库角色与库名均只在此处配置）
- `initdb.sh`：PostgreSQL 首次初始化脚本，用于按 `.env` 中的 `DATA_ENGINE_DB` 创建数据引擎库（默认 `ontoplato_engine`）
- `prepare-env.py` 与 `runtime_policy.py`：生成 `.env` 运行时密钥（含 `data-engine` 与 `praxis` 共用的 `PRAXIS_ADMIN_TOKEN`、`PRAXIS_SECRET_KEY` 与 `ONTOMATO_CASE_SIGNING_KEY`）并执行 `agent-runtime` 沙箱预检的脚本

## 快速开始

宿主机需提前安装 **Docker 26+**（含 Docker Compose v2 插件）、**Python 3.8+** 和 `openssl`。

**1. 克隆仓库并初始化 `.env`**（自动识别本机架构并生成随机密码/令牌）：

```bash
git clone https://github.com/ontomato-ai/OntoPlato.git
cd OntoPlato/deploy
cp .env.example .env
cat >> .env <<EOF
ARCH=$(uname -m | sed 's/x86_64/amd64/;s/aarch64/arm64/')
ONTOMATO_VERSION=5.0.0-preview
POSTGRES_PASSWORD=$(openssl rand -hex 16)
ONTOMATO_MODEL_RUNTIME_TOKEN=$(openssl rand -hex 24)
EOF
```

**2. 编辑 `.env`，在末尾补充访问地址与初始超管密码：**

```dotenv
PUBLIC_HOST=你的服务器IP或域名
ONTOMATO_INITIAL_SUPER_ADMIN_PASSWORD=你设置的初始超管密码
```

**3. 生成服务内部密钥、拉取镜像、执行沙箱预检并启动：**

```bash
python3 prepare-env.py .env
docker compose pull
python3 prepare-env.py .env --sandbox-preflight
docker compose up -d --wait
```

- `ARCH` 应与服务器架构一致（`amd64` 或 `arm64`，第 1 步已自动识别）。
- PostgreSQL（`pgvector/pgvector:pg18`）与可选自动更新 Watchtower（`nickfedor/watchtower:1.23.1`）默认使用上游官方镜像；国内网络如拉不动，请自行配置 Docker 镜像加速或在 `.env` 中覆盖 `POSTGRES_IMAGE` / `WATCHTOWER_IMAGE`。
- `docker compose up -d --wait` 返回后，请等待约 **30 秒** 再打开页面（前约 10 秒工作台尚在启动，网关可能短暂返回 `502`）。
- 浏览器打开 `http://<PUBLIC_HOST>:3000`，使用 `superAdmin` 与第 2 步设置的初始超管密码登录。
- 新装的系统是空的：超管登录后先**新建域**并创建域管理员；域管理员登录后在 **系统设置 → 模型 → 服务商和模型** 添加服务商与模型，再到 **模型用途** 同时选定域默认对话模型与向量模型（两项都选才能保存；如对话服务商不提供向量模型，需另配一个提供向量模型的服务商）；问数前还需连接数据源并建本体。

## 可选外部数据适配器插件

如需接入平台未内置的数据源，可将独立的数据适配器插件子目录（含插件 JAR 及对应厂商 JDBC 驱动 JAR）放入 `deploy/backend_data/adapters/`（容器内 `/deploy/adapters/`），随后重启数据引擎：

```bash
docker compose restart data-engine
```

目录结构、SPI 发现与接口版本约定见[数据适配器插件](../docs/zh/capabilities/data-adapter-plugins.md) / [Data adapter plugins](../docs/en/capabilities/data-adapter-plugins.md)。

## 可选外部身份插件

如需接入外部账密认证（如 LDAP）、跳转单点登录或目录同步，将身份插件子目录（含插件 JAR 与私有依赖 JAR）放入 `deploy/backend_data/identity-plugins/<插件ID>/`（容器内 `/deploy/identity-plugins/<插件ID>/`），在 `deploy/backend_data/identity-plugins.yaml` 中登记并在 `.env` 中配置 `ONTOMATO_IDENTITY_PLUGINS_CONFIG=/deploy/identity-plugins.yaml` 及相关凭据变量。修改 `.env` 后重建数据引擎容器使其生效：

```bash
docker compose up -d --force-recreate data-engine
```

安装说明、回调来源规则与 Java SPI 开发手册见[身份插件开发与安装](../docs/zh/identity-plugins/development-and-install.md) / [Identity plugin development and installation](../docs/en/identity-plugins/development-and-install.md)；官方标准 LDAP 插件托管在公开插件仓 [`ontomato-ai/ontoplato-plugins`](https://github.com/ontomato-ai/ontoplato-plugins)。

## 同发布线更新

更新前先备份数据库与包含原盐的 `.env`，同时更新编排文件、`initdb.sh` 与 `.env` 中的 `ONTOMATO_VERSION`，然后执行：

```bash
docker compose pull
python3 prepare-env.py .env --sandbox-preflight
docker compose up -d --wait
```

如果更新的是已使用旧默认名称初始化 PostgreSQL 数据卷的存量部署（例如 `COMPOSE_PROJECT_NAME=data-agent-v4`、`POSTGRES_USER=data_agent`、`POSTGRES_DB=data_agent`、`DATA_ENGINE_DB=datarag`），请在执行 `docker compose up -d --wait` 前先在 `.env` 中显式固定上述原名称，确保新编排继续沿用原数据卷与原库。

## 完整文档

- 安装与首次初始化：[安装部署](../docs/zh/deployment/install.md) / [Install](../docs/en/deployment/install.md)
- 环境变量与密钥保管：[配置参考](../docs/zh/deployment/configuration.md) / [Configuration](../docs/en/deployment/configuration.md)
- 日常运维与更新：[日常运维](../docs/zh/deployment/operations.md) / [Operations](../docs/en/deployment/operations.md)
- 身份插件开发与安装：[身份插件开发与安装](../docs/zh/identity-plugins/development-and-install.md) / [Identity plugin development and installation](../docs/en/identity-plugins/development-and-install.md)（部署目录 Java SPI JAR 形态；官方标准 LDAP 插件见 [`ontomato-ai/ontoplato-plugins`](https://github.com/ontomato-ai/ontoplato-plugins)）
