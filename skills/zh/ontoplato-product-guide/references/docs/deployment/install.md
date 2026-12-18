# 安装 OntoPlato

需要通过 Docker Compose 部署一套全新实例、完成首次登录并建好第一个业务域时，按本页操作。

## 安装前准备

确认目标服务器满足以下条件：

- **CPU 架构**：`amd64`（`x86_64`）或 `arm64`（`aarch64`），可执行 `uname -m` 确认。
- **运行环境**：已安装 **Docker Engine 26+**、**Docker Compose v2** 插件、**Python 3.8+** 以及 `openssl`。
- **镜像来源**：OntoPlato 应用镜像默认从 GitHub Container Registry（`ghcr.io/ontomato-ai`）拉取；PostgreSQL（`pgvector/pgvector:pg18`）和可选 Watchtower（`nickfedor/watchtower:1.23.1`）默认直接使用上游官方镜像。整套默认编排包含 `gateway`（网关，唯一浏览器入口）、`workbench`（工作台应用）、`data-engine`（本体服务 / 数据引擎）、`agent-runtime`（agent 运行时）和 `postgres`（数据库）五个服务。
- **宿主机沙箱策略权限（按需）**：若宿主机启用了 AppArmor 或 SELinux，`prepare-env.py --sandbox-preflight` 需要对应工具（`apparmor_parser` 或 `semodule`）及管理员权限来加载 `agent-runtime` 宿主策略。

<a name="deploy-with-docker-compose"></a>

## 使用 Docker Compose 部署

**1. 按目标版本标签克隆仓库并初始化权限为 `0600` 的 `.env`**（让源码编排模板与镜像版本保持配对）：

```bash
git clone --depth 1 --branch v5.0.0 https://github.com/ontomato-ai/OntoPlato.git
cd OntoPlato/deploy
install -m 600 .env.example .env
cat >> .env <<EOF
ARCH=$(uname -m | sed 's/x86_64/amd64/;s/aarch64/arm64/')
ONTOMATO_VERSION=5.0.0
POSTGRES_PASSWORD=$(openssl rand -hex 16)
ONTOMATO_MODEL_RUNTIME_TOKEN=$(openssl rand -hex 24)
EOF
```

**2. 编辑 `.env`，在末尾补充初始超管密码**（替换为你的强密码）：

```dotenv
ONTOMATO_INITIAL_SUPER_ADMIN_PASSWORD=你设置的初始超管密码
```

**3. 生成运行时与认证密钥、拉取镜像、执行沙箱预检并启动整栈：**

```bash
python3 prepare-env.py .env
docker compose pull
python3 prepare-env.py .env --sandbox-preflight
docker compose up -d --wait
```

必填项与命令说明（更多配置见[配置 OntoPlato](configuration.md)与仓内 `deploy/.env.example`）：

| 变量 | 说明 |
| --- | --- |
| `ARCH` | 服务器 CPU 架构，`amd64`（`x86_64`）或 `arm64`（`aarch64`），第 1 步命令已自动识别 |
| `ONTOMATO_VERSION` | 要拉取的镜像版本，**须与第 1 步检出的源码标签严格配对**（如 `v5.0.0` 对应 `5.0.0`）。请勿在固定源码标签目录下直接填入流动通道（`dev`、`rc`、`latest`）；若确需跟随流动通道，须改为检出与该通道当前构建一致的分支或提交以获取配套编排模板 |
| `POSTGRES_PASSWORD` | PostgreSQL 随机密码，仅使用 `A-Za-z0-9._-` 字符（第 1 步中的 `openssl rand -hex 16` 已满足要求） |
| `ONTOMATO_MODEL_RUNTIME_TOKEN` | 模型 API Key 加密密钥，每套部署独立随机生成（如 `openssl rand -hex 24`） |
| `ONTOMATO_INITIAL_SUPER_ADMIN_PASSWORD` | 空库首次启动时为 `superAdmin` 设置的明文初始密码（仅空库首次初始化生效） |

- 第 1 步先用 `install -m 600` 创建 `.env` 再写入凭据，避免明文密码在写入阶段暴露给本机其他用户；`python3 prepare-env.py .env` 会自动生成缺失的内部服务令牌、`PRAXIS_ADMIN_TOKEN`、`PRAXIS_SECRET_KEY`、`ONTOMATO_CASE_SIGNING_KEY`、`SA_TOKEN_JWT_SECRET` 和 `ONTOMATO_AUTH_SALT`，保留已有非空密钥，并保持 `.env` 权限为 `0600`。
- `docker compose pull` 默认从 `ghcr.io/ontomato-ai` 拉取 OntoPlato 应用镜像（可通过 `.env` 的 `IMAGE_REGISTRY` 覆盖应用镜像仓库）。PostgreSQL（`pgvector/pgvector:pg18`）和 Watchtower（`nickfedor/watchtower:1.23.1`）为上游官方镜像，国内网络拉不动时请自行配置 Docker 镜像加速，或在 `.env` 中通过 `POSTGRES_IMAGE`、`WATCHTOWER_IMAGE` 覆盖镜像地址。
- `python3 prepare-env.py .env --sandbox-preflight` 从 `agent-runtime` 镜像解出 `./sandbox-policy/` 策略文件（含 `seccomp.json`）并校验宿主沙箱策略，必须在拉取镜像后、首次 `up` 之前执行。
- 如果要在同一台机器部署多套独立实例，请使用独立部署目录，并在 `.env` 中分别设置不同的 `COMPOSE_PROJECT_NAME`、`PORT`（默认 `3000`）和 `POSTGRES_PORT`（默认 `5432`，仅绑定 `127.0.0.1`）。
- 若服务启动失败，在 `deploy/` 目录执行 `docker compose ps` 和 `docker compose logs --tail 100` 排查容器状态与日志；更多排障与日常运维见[运维](operations.md)。

### 按需启用可选组件

需要以下扩展能力时，按需启用对应组件或通过市场安装外部插件：

- **流程执行面（`praxis`）**：在 `.env` 中设置 `COMPOSE_PROFILES=praxis`，执行 `python3 prepare-env.py .env` 自动补齐所需令牌（`PRAXIS_ADMIN_TOKEN`、`PRAXIS_SECRET_KEY`、`ONTOMATO_CASE_SIGNING_KEY`），按 `deploy/.env.example` 检查可选配置，再重新执行 `docker compose pull` 与 `docker compose up -d`。单实例表驱动承接站点内全部已开通域。
- **外部插件（数据适配器、身份插件与执行引擎适配器）**：
  - **已运行的 5.0 实例（推荐正式取件与安装入口）**：使用 `superAdmin` 打开 **超管控制台 → 市场**，浏览公开市场来源（官方发布者 `ontoplato`，已正式发布达梦 `dm`、DB2 `db2`、Oracle `oracle` 数据适配器，均内置对应厂商 JDBC 驱动；标准 LDAP `standard-ldap`、企业微信自建应用 `wecom` 身份插件，均内置 `identity-plugins.example.yaml` 占位配置模板；以及双架构 `amd64`/`arm64` 的 `opencode` 执行引擎适配器等）与站点配置的私有来源，支持直接在线安装，或先按目标平台版本下载离线包/离线组合包 ZIP 再在离线现场通过 **从文件安装** 上传。落盘后按提示重启对应服务生效：数据适配器重启 `data-engine`；身份插件按模板登记到 `backend_data/identity-plugins.yaml` 并在 `.env` 配好凭据变量后重建 `data-engine`（`docker compose up -d --force-recreate data-engine`）；执行引擎适配器（由 `agent-runtime` 持久卷管理）重启 `agent-runtime`。详见[应用与工作台](../capabilities/apps-and-workbench.md)、[数据适配器插件](../capabilities/data-adapter-plugins.md)与[身份插件开发与安装](../identity-plugins/development-and-install.md)。
  - **启动前离线目录放置（适用全新离线部署启动前或跨代离线迁移前）**：对于需要在首次启动前就绪的 Java 插件，可直接将从市场下载的对应原制品 ZIP 解压至 `<部署目录>/backend_data/adapters/<插件名>/`（数据适配器）或 `<部署目录>/backend_data/identity-plugins/<插件ID>/`（身份插件），**保留包内的 `ontoplato-market.json` 及全部 JAR/驱动文件**；身份插件按原规则配好 `backend_data/identity-plugins.yaml` 与 `.env` 后再启动或重建 `data-engine`。启动后服务自动加载，并在 **超管控制台 → 市场** 凭磁盘目录中的 `ontoplato-market.json` 自动识别，无需额外纳管步骤。公开插件仓 [`ontomato-ai/ontoplato-plugins`](https://github.com/ontomato-ai/ontoplato-plugins) 作为官方插件源码仓与自定义插件开发/构建参考，普通安装无需自行编译官方插件。
  - **现场自备专有执行引擎**：不随镜像或市场分发的专有执行引擎（如 Claude Code），仍按[挂载现场自备执行引擎](configuration.md#site-provided-execution-engines)通过附加编排挂载至 `/usr/local/lib/ontoplato-engines`。
- **可选自动更新（仅建议开发/测试环境）**：参考 `deploy/docker-compose.autoupdate.yml` 与[更新部署](operations.md#更新部署)。

<a name="sign-in-as-the-initial-super-administrator"></a>

## 首次登录与超管权限边界

`docker compose up -d --wait` 返回时，工作台与核心服务均已通过就绪健康检查并拉起网关。在浏览器打开 `http://<你的服务器IP或域名>:3000`（如修改了 `PORT` 或 `PUBLIC_BASE_PATH`，请按实际端口和路径前缀访问），使用账号 `superAdmin` 和 `.env` 中设置的 `ONTOMATO_INITIAL_SUPER_ADMIN_PASSWORD` 登录。

- **超管没有业务域**：`superAdmin` 登录后只会进入 **超管控制台**（`#/super-admin`），包含域管理、全局账号、页签外观、身份插件、市场与系统监控六个入口。配置模型、连接数据源、建本体或查业务数据，都必须改用有相应权限的域管理员或域内成员账号登录。
- **及时修改初始密码**：可在页面右上角打开 **修改我的密码** 改密。改密后使用新密码登录，`.env` 里的 `ONTOMATO_INITIAL_SUPER_ADMIN_PASSWORD` 只在空库第一次创建 `superAdmin` 时生效；后续重启或更新已有部署时，实例会继续沿用库里现有的账号和凭据。详见[配置初始超管](configuration.md#配置初始超管)。

<a name="create-a-domain"></a>

## 创建第一个业务域

1. 使用 `superAdmin` 在 **超管控制台 → 域** 点击 **新建域**。
2. 填写域名称与域管理员账号。**域管理员登录名在整个平台内必须唯一**——如果与平台里任意已有有效账号重名，建域会被直接拒绝并报错 `Admin account already exists!`。
3. 在 **域管理员密码** 栏手动输入一个非空密码并提交（平台不再给域管理员设置默认密码）。
4. 退出超管，改用刚创建的域管理员账号和密码登录，确认能够正常进入新域。

新部署的实例默认为空，不含模型配置与业务数据。进域之后，先按[配置运行中的域](configuration.md#配置运行中的域)配好模型服务商和数据源连接，再用[快速入门](../quickstart.md)跑通第一次只读查询。如果开启了流程执行面（`praxis`），另按本仓 `skills/zh/ontoplato-workflow-admin/SKILL.md` 技能核对流程域开通。
