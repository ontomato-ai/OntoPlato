# 配置 OntoPlato

需要调整部署的访问地址、管理初始超管与认证密钥、启用可选扩展服务，或给业务域配好模型与数据源连接时，读本页。

## 部署级配置（`.env`）

整套实例的部署参数都保存在部署目录的 `.env` 文件里，所有配置项的用途和默认说明见[配置示例](../../../deploy/.env.example)。

- **全新部署**：先复制 `.env.example` 为权限 `0600` 的 `.env`，填写架构、版本、数据库密码、模型运行时密钥和初始超管密码，再运行 `python3 prepare-env.py .env` 自动补齐内部服务令牌、登录令牌签名密钥和口令盐，详见[使用 Docker Compose 部署](install.md#deploy-with-docker-compose)。
- **启用高级或可选功能**：从 `.env.example` 找到对应项，复制到实际 `.env` 中取消注释并赋值，再按需重建受影响的容器。常用可选项包括：
  - **部署标识与数据库名称**：统一只在 `.env` 中配置（`COMPOSE_PROJECT_NAME` 默认 `ontoplato`，`POSTGRES_USER` 默认 `ontoplato`，`POSTGRES_DB` 默认 `ontoplato`，`DATA_ENGINE_DB` 默认 `ontoplato_engine`，`AGENT_RUNTIME_DATABASE` 默认继承 `POSTGRES_DB`）。容器名称由 Docker Compose 按 `COMPOSE_PROJECT_NAME` 自动派生。
  - **访问入口与反代**：`PORT`（默认 `3000`，网关对外端口）、`PUBLIC_BASE_PATH`（统一路径前缀，默认为空）、`TRUSTED_PROXY_CIDR`（外层反代来源网段）。
  - **镜像仓库覆盖**：`IMAGE_REGISTRY`（默认 `ghcr.io/ontomato-ai`）仅控制 OntoPlato 自己的 5 张应用镜像（`workbench`、`data-engine`、`agent-runtime`、`gateway`、`praxis`）。PostgreSQL（`pgvector/pgvector:pg18`）和 Watchtower（`nickfedor/watchtower:1.23.1`）为上游官方镜像；国内网络拉不动或需切换私有镜像仓库时，请自行配置 Docker 镜像加速，或在 `.env` 中通过 `POSTGRES_IMAGE`、`WATCHTOWER_IMAGE` 等单项 `*_IMAGE` 变量覆盖镜像地址。
  - **可选 Profile 与插件**：通过 `COMPOSE_PROFILES=praxis` 开启流程执行面；需要外部账密认证（如 LDAP）、跳转单点登录或目录同步时，将身份插件 JAR 放入 `backend_data/identity-plugins/<插件ID>/`，在 `backend_data/identity-plugins.yaml` 登记，并在 `.env` 配置 `ONTOMATO_IDENTITY_PLUGINS_CONFIG`、凭据变量及可选的 `ONTOMATO_PUBLIC_ORIGIN` / `ONTOMATO_TRUSTED_GATEWAY`（修改 `.env` 后须重建 `data-engine` 容器）。官方标准 LDAP 插件托管在公开插件仓 [`ontomato-ai/ontoplato-plugins`](https://github.com/ontomato-ai/ontoplato-plugins)，详见[插件登记清单示例](../../../deploy/identity-plugins.example.yaml)与[身份插件开发与安装](../identity-plugins/development-and-install.md)。
- **更新已有部署**：**不要用新版模板直接覆盖现场的 `.env`**；只按对应版本说明增改发生变化的项，保留原有的配置、密钥和数据目录，见[更新部署](operations.md#update-deployment)。

<a name="back-up-authentication-secrets"></a>

## 认证密钥的保管与备份

下面两项配置直接关系到账号登录和 API Key 校验，日常运维与迁移时务必区分清楚：

- **`ONTOMATO_AUTH_SALT`（口令与 API Key 共用盐）**：全新部署时由 `python3 prepare-env.py .env` 随机生成。账号密码和已签发 API Key 的存储校验全部依赖这个盐。只要换掉盐，或者丢了包含原盐的 `.env` 且没有备份，现有密码和 API Key 都会全部失效。因此**数据库和 `.env` 必须一起备份、一起恢复**；把数据库恢复到另一套新装实例时，一定要把原来的盐一并带过去。
- **`SA_TOKEN_JWT_SECRET`（登录令牌签名密钥）**：全新部署时由 `python3 prepare-env.py .env` 随机生成，用来签发和验证登录令牌。更换或轮换这个密钥后，此前签发的登录令牌会失效，用户重新登录一次即可，不会影响已有密码和 API Key。

另外，`ONTOMATO_MODEL_RUNTIME_TOKEN` 用于加密和解密已保存的模型 API Key。更改该值前需确认影响，且变更后必须同步重启工作台（`workbench`）、本体服务（`data-engine`）和 `agent-runtime`。

<a name="configure-the-initial-super-administrator"></a>

## 配置初始超管

- **首次部署设置**：在空库首次启动前，在部署目录权限为 `0600` 的 `.env` 文件中明文写入 `ONTOMATO_INITIAL_SUPER_ADMIN_PASSWORD`（为空或未设置时，数据引擎初始化 `superAdmin` 会直接报错中止）。请把 `.env` 当作敏感密钥文件妥善保管，不要提交到代码库或随手转发。具体启动步骤见[使用 Docker Compose 部署](install.md#deploy-with-docker-compose)。
- **生效边界**：该变量只在空库首次初始化 `superAdmin` 时使用。一旦数据库里已经存在 `superAdmin`，服务启动就会沿用库里的既有凭据；重启、更新部署或事后修改 `.env` 里的这个值，都不会重置已有超管账号的密码。

域管理员的密码不在 `.env` 里配置，而是在[创建第一个业务域](install.md#create-a-domain)时由建域人单独指定。

<a name="configure-a-running-domain"></a>

## 配置运行中的域

`superAdmin` 不进入业务域，以下配置请使用目标域的域管理员账号登录后完成：

1. **配置模型**：打开 **系统设置 → 模型 → 服务商和模型**，添加模型服务商以及所需的对话模型和向量模型；再到 **模型用途** 里为各项场景指定默认模型。注意：**域默认对话模型和域向量模型必须同时选定才能保存**；部分模型服务商不提供向量模型，至少需配置一个提供向量模型的服务商。
2. **检查业务数据源**：打开 **系统设置 → 连接 → 数据适配器**，配置或测试业务数据源连通性。
   - **外部数据适配器插件**：如需接入未内置的数据源，将插件子目录（含插件 JAR 与对应的厂商 JDBC 驱动 JAR）放入部署目录下的 `backend_data/adapters/`（即 `deploy/backend_data/adapters/`，对应 `data-engine` 容器内 `/deploy/adapters/`，复用现有 `./backend_data:/deploy` 挂载，亦可通过 `ONTOMATO_ADAPTER_PLUGINS_DIR` 覆盖目录），放入后执行 `docker compose restart data-engine` 生效。目录结构、SPI 发现与插件接口版本约定见[数据适配器插件](../capabilities/data-adapter-plugins.md)。

模型和数据连接就绪后，继续按[模型与数据](../capabilities/model-and-data.md#connect-and-verify)完成建模、映射和验证。
