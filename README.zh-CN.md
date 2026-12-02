# OntoPlato

[English](README.md) | [简体中文](README.zh-CN.md)

OntoPlato 是基于开源本体底座 [Ontomato](https://github.com/ontomato-ai/Ontomato) 构建的开源企业级本体平台发行版，在 Ontomato 核心之上扩展了多域身份与 RBAC/ABAC 权限治理、组织数据范围、统一认证插件体系、企业级数据适配器、流程执行引擎（Praxis）与 OntoPlato 工作台发行套件。

## 快速开始

宿主机需提前安装 **Docker 26+**（含 Docker Compose v2 插件）、**Python 3.8+** 和 `openssl`。

**1. 克隆仓库并初始化 `.env`**（自动识别本机架构为 `amd64` 或 `arm64`，并随机生成数据库密码与模型运行令牌）：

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

**2. 在 `.env` 末尾补充访问地址与初始超管密码**（编辑 `.env` 并填入你自己的服务器地址与强密码）：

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

- `ARCH` 应与服务器架构一致（`amd64` 或 `arm64`，第 1 步命令已自动识别）。
- `5.0.0-preview` 为预览标签，其镜像内容会随问题修复持续更新。
- PostgreSQL（`pgvector/pgvector:pg18`）与可选自动更新 Watchtower（`nickfedor/watchtower:1.23.1`）默认使用 Docker Hub 上游官方镜像（应用镜像默认来自 `ghcr.io/ontomato-ai`）；国内网络如拉不动，请自行配置 Docker 镜像加速或在 `.env` 中覆盖 `POSTGRES_IMAGE` / `WATCHTOWER_IMAGE`。
- `docker compose up -d --wait` 返回后，请等待约 **30 秒** 再打开浏览器（前约 10 秒工作台尚在启动，网关可能短暂返回 `502`）。
- 浏览器访问 `http://<PUBLIC_HOST>:3000`，使用账号 `superAdmin` 及第 2 步设置的初始超管密码登录。

### 首次初始化指引

新装的系统是空的，登录后的基本步骤如下：

1. 使用 `superAdmin` 登录，在 **超管控制台 → 域 → 新建域** 创建第一个业务域并设置域管理员账号与密码。
2. 退出超管，改用刚创建的域管理员账号登录；在 **系统设置 → 模型 → 服务商和模型** 添加模型服务商与模型，再到 **模型用途** 同时选定**域默认对话模型**和**域向量模型**（两项均需选定才能保存；如所用对话服务商不提供向量模型，请另配一个提供向量模型的服务商）。
3. 进行业务问数前，还需连接数据源并完成本体建模。详见[配置参考](docs/zh/deployment/configuration.md#configure-a-running-domain)、[模型与数据](docs/zh/capabilities/model-and-data.md)与[快速入门](docs/zh/quickstart.md)。

### 可选外部数据适配器插件

OntoPlato 内置开放数据源适配器，并支持通过标准 Java SPI 加载外部数据适配器插件，无需改动公开镜像。如需接入自定义或第三方数据源，将插件子目录（含插件 JAR 与对应的厂商 JDBC 驱动 JAR）放入 `deploy/backend_data/adapters/`（容器内路径 `/deploy/adapters/`），然后重启数据引擎即可：

```bash
docker compose restart data-engine
```

目录规范、类加载隔离与插件接口版本规则见[数据适配器插件](docs/zh/capabilities/data-adapter-plugins.md)；达梦、IBM DB2、Oracle 等官方外部适配器见公开插件仓 [`ontomato-ai/ontoplato-plugins`](https://github.com/ontomato-ai/ontoplato-plugins)。

## Agent 技能

OntoPlato 将全部 **20 个内置 `ontoplato-*` 技能**统一维护在仓根 [`skills/`](skills/README.md)（`skills/zh/` 与 `skills/en/`），平台内智能体与外部 Agent 共用完全同一份技能源（外部执行技能脚本需 **Node.js 24+**）：

- **安装中文版技能**：

```bash
npx skills add https://github.com/ontomato-ai/OntoPlato/tree/main/skills/zh --skill <ontoplato-*>
```

- **安装英文版技能**：

```bash
npx skills add https://github.com/ontomato-ai/OntoPlato/tree/main/skills/en --skill <ontoplato-*>
```

例如安装 `ontoplato-query`、`ontoplato-analyst`、`ontoplato-model-builder`、`ontoplato-app-builder`、`ontoplato-workflow-admin` 或 `ontoplato-permission`。也可以直接在运行实例的 **本体管理器 → 能力层 → 技能** 页面浏览全部 20 个内置技能并导出完整技能 ZIP（需要离线渲染 PPT 等完整运行依赖时推荐使用）。完整技能清单与使用说明见 [`skills/README.md`](skills/README.md)。

## 文档导航

面向运维人员与 AI Agent 的完整中英文文档维护在 [`docs/`](docs/README.md)：

- [简体中文文档](docs/zh/README.md) — [快速开始](docs/zh/quickstart.md) · [系统架构](docs/zh/architecture.md) · [安装部署](docs/zh/deployment/install.md) · [配置参考](docs/zh/deployment/configuration.md) · [运维与更新](docs/zh/deployment/operations.md)
- [English Documentation](docs/en/README.md) — [Quick Start](docs/en/quickstart.md) · [Architecture](docs/en/architecture.md) · [Installation](docs/en/deployment/install.md) · [Configuration](docs/en/deployment/configuration.md) · [Operations](docs/en/deployment/operations.md)

## 仓库目录结构

OntoPlato 为按职能组织的单一仓库（核心底座的早期提交历史保留在 [`ontomato-ai/Ontomato`](https://github.com/ontomato-ai/Ontomato)）：

- `apps/` — 最终应用入口（`workbench`、`data-engine`、`agent-runtime`、`gateway`、`praxis`）
- `packages/` — 共享的 TypeScript、Vue 与 Java 代码包（`workbench-server`、`agent-runtime`、`data-engine-core`、含 `m3` 在内的 `data-adapters/*`、`apps-sdk`、`contracts`、`platform-auth`、`skill-scripts` 及 UI 组件包等）。外部身份插件与外部数据适配器插件均通过标准 Java SPI 以部署目录 JAR 形式接入，分别见[`docs/zh/identity-plugins/development-and-install.md`](docs/zh/identity-plugins/development-and-install.md)与[`docs/zh/capabilities/data-adapter-plugins.md`](docs/zh/capabilities/data-adapter-plugins.md)；官方标准 LDAP 等外部插件托管在公开插件仓 [`ontomato-ai/ontoplato-plugins`](https://github.com/ontomato-ai/ontoplato-plugins)。
- `applications/` — 内置应用源文件（`data-agent`）
- `skills/` — 统一内置技能目录（`skills/zh/` 与 `skills/en/`，20 个 `ontoplato-*` 技能对内对外同源；见 [`skills/README.md`](skills/README.md)）
- `deploy/` — Docker Compose 编排文件、环境变量模板、初始化 SQL、密钥与沙箱预检脚本及插件示例（见 [`deploy/README.md`](deploy/README.md)）
- `docker/` 与 `dev/` — 容器镜像构建 Dockerfile 与本地开发 Compose 编排
- `docs/` — 平台能力、部署、配置、插件契约与接口文档
- `Makefile` — 仓根镜像构建入口（`make build`、`workbench`、`data-engine`、`agent-runtime`、`gateway`、`praxis`）

## 本地构建与开发

克隆本仓库后直接在仓根执行依赖安装、测试与构建：

```bash
pnpm install --frozen-lockfile
pnpm typecheck
pnpm test
```

在仓库根目录执行 `make build`（或单服务目标 `make workbench`、`make data-engine` 等）即可本地构建容器镜像。应用镜像默认发布在 GHCR `ghcr.io/ontomato-ai/ontoplato-*`（可通过 `IMAGE_REGISTRY` 覆盖）。详见[`docs/zh/deployment/build-and-release.md`](docs/zh/deployment/build-and-release.md)。

## 开源协议

本仓库全部内容统一采用附带附加条款的修改版 Apache License 2.0 许可协议，完整条款见 [`LICENSE`](LICENSE) 与 [`NOTICE`](NOTICE)。早期 Ontomato 核心此前在 [`ontomato-ai/Ontomato`](https://github.com/ontomato-ai/Ontomato) 仓库按 Apache License 2.0 开发和发布，在那里发布过的版本仍按该协议提供。
