# 配置 OntoPlato

需要调整部署的访问地址、管理初始超管与认证密钥、启用可选扩展服务，或给业务域配好模型与数据源连接时，读本页。

## 部署级配置（`.env`）

整套实例的部署参数都保存在部署目录的 `.env` 文件里，所有配置项的用途和默认说明见仓内 `deploy/.env.example`。

- **全新部署**：先复制 `.env.example` 为权限 `0600` 的 `.env`，填写架构、版本、数据库密码、模型运行时密钥和初始超管密码，再运行 `python3 prepare-env.py .env` 自动补齐内部服务令牌、登录令牌签名密钥和口令盐，详见[使用 Docker Compose 部署](install.md#使用-docker-compose-部署)。
- **启用高级或可选功能**：从 `.env.example` 找到对应项，复制到实际 `.env` 中取消注释并赋值，再按需重建受影响的容器。常用可选项包括：
  - **部署标识与数据库名称**：统一只在 `.env` 中配置（`COMPOSE_PROJECT_NAME` 默认 `ontoplato`，`POSTGRES_USER` 默认 `ontoplato`，`POSTGRES_DB` 默认 `ontoplato`，`DATA_ENGINE_DB` 默认 `ontoplato_engine`，`AGENT_RUNTIME_DATABASE` 默认继承 `POSTGRES_DB`）。容器名称由 Docker Compose 按 `COMPOSE_PROJECT_NAME` 自动派生。注意：PostgreSQL 镜像入口负责创建 `POSTGRES_DB`，`deploy/initdb.sh` 仅补建 `DATA_ENGINE_DB`；若将 `AGENT_RUNTIME_DATABASE` 设为独立数据库，必须在启动或重建 `agent-runtime` 之前先在 PostgreSQL 中手工创建该库，并授予 `POSTGRES_USER` 创建 `agent_runtime` schema、执行建表迁移及读写该库对象的权限。
  - **访问入口与反代**：`PORT`（默认 `3000`，网关对外端口）、`PUBLIC_BASE_PATH`（统一路径前缀，默认为空）、`TRUSTED_PROXY_CIDR`（外层反代来源网段）。
  - **镜像仓库覆盖**：`IMAGE_REGISTRY`（默认 `ghcr.io/ontomato-ai`）仅控制 OntoPlato 自己的 5 张应用镜像（`workbench`、`data-engine`、`agent-runtime`、`gateway`、`praxis`）。PostgreSQL（`pgvector/pgvector:pg18`）和 Watchtower（`nickfedor/watchtower:1.23.1`）为上游官方镜像；国内网络拉不动或需切换私有镜像仓库时，请自行配置 Docker 镜像加速，或在 `.env` 中通过 `POSTGRES_IMAGE`、`WATCHTOWER_IMAGE` 等单项 `*_IMAGE` 变量覆盖镜像地址。
  - **可选 Profile 与插件**：通过 `COMPOSE_PROFILES=praxis` 开启流程执行面；官方外部身份插件（`ontoplato:identity-plugin:standard-ldap`、`ontoplato:identity-plugin:wecom`）、官方外部数据适配器（`dm`、`db2`、`oracle`）与开源外置执行引擎（`ontoplato:execution-engine-adapter:opencode`）推荐通过 **超管控制台 → 市场** 在线安装或以离线包/离线组合包 **从文件安装**（全新离线部署或跨代离线迁移前，可将市场原制品 ZIP 直接解压至 `backend_data/identity-plugins/<插件ID>/` 或 `backend_data/adapters/<插件名>/`，保留 `ontoplato-market.json` 及全部 JAR/驱动文件）；不随镜像分发的现场自备专有执行引擎见下文[挂载现场自备执行引擎](#site-provided-execution-engines)。启用外部身份插件时仍需在 `backend_data/identity-plugins.yaml` 登记（可参考插件包内置的 `identity-plugins.example.yaml` 模板或 `deploy/identity-plugins.example.yaml`），并在 `.env` 配置 `ONTOMATO_IDENTITY_PLUGINS_CONFIG`、凭据变量及可选的 `ONTOMATO_PUBLIC_ORIGIN` / `ONTOMATO_TRUSTED_GATEWAY`（修改 `.env` 后须重建 `data-engine` 容器）。公开插件仓 [`ontomato-ai/ontoplato-plugins`](https://github.com/ontomato-ai/ontoplato-plugins) 保留为官方插件源码与自定义构建参考，详见[身份插件开发与安装](../identity-plugins/development-and-install.md)与[数据适配器插件](../capabilities/data-adapter-plugins.md)。
  - **沙箱出网策略（`SANDBOX_EGRESS_POLICY`）**：统一管控 `agent-runtime` 内智能体沙箱与动作/函数 Python 代码执行的全部 HTTP/HTTPS 出网请求（未设置时采用默认策略：`enabled: true`、`locked: false`、`defaultAction: "ask"`、`allowPrivateNetworks: false`、`retentionDays: 30`、`approvalTimeoutSeconds: 180`、`rules: []`）。`locked: true` 时锁定部署边界，未命中部署规则的目标按部署 `defaultAction` 处理；域级策略始终只能收紧、不能放宽部署规则。若动作或智能体需要访问企业内网服务（包括按私网 IP 或网段直连），须在部署级将 `allowPrivateNetworks` 设为 `true` 并在规则中显式放行目标域名、IP 或 CIDR 网段（部署自身容器网段、环回地址、链路本地地址、云元数据地址与单标签内部主机名始终拦截，不受 `allowPrivateNetworks` 或任何放行规则影响）。仅当有效规则按 HTTP 方法限定时代理才解开 HTTPS TLS，其余场景通过 `CONNECT` 原样转发以保留代码自带的私有 CA 校验；动作与脚本必须沿用 `HTTP_PROXY`/`HTTPS_PROXY` 环境变量，显式关闭代理的直连写法无法在隔离沙箱内连通。修改 `.env` 后须执行 `docker compose up -d --force-recreate --no-deps agent-runtime` 使配置生效；JSON 非法时 `agent-runtime` 启动即失败。
  - **动作文件参数限额（`ACTION_FILE_MAX_MIB` / `ACTION_FILES_TOTAL_MAX_MIB`）**：按原始文件字节数（单位 MiB）统一控制写动作 `TYPE_FILE` 参数的单文件与单次执行总计上限。`ACTION_FILE_MAX_MIB` 默认 `500`（本次实现支持配置范围 `1`–`4096` MiB）；`ACTION_FILES_TOTAL_MAX_MIB` 可选，未设置时默认跟随 `ACTION_FILE_MAX_MIB`，若一次执行需同时提交多份文件且总大小超过单文件上限可单独配置（须大于等于 `ACTION_FILE_MAX_MIB` 且不超过 `4096`）。两项变量仅由 `data-engine` 读取，修改 `.env` 后执行 `docker compose up -d --force-recreate --no-deps data-engine` 即可使工作台、面板提示、正式执行与试跑自动按最新生效字节数运行，无需修改其他服务配置、重编前端或重打镜像；非法或冲突配置会导致 `data-engine` 启动即失败。其他接口、市场包与普通代码执行的既有限额保持不变。
- **更新已有部署**：**不要用新版模板直接覆盖现场的 `.env`**；只按对应版本说明增改发生变化的项，保留原有的配置、密钥和数据目录，见[更新部署](operations.md#更新部署)。

<a name="site-provided-execution-engines"></a>

## 配置单域 Taxis 服务

`deploy/docker-compose.taxis.yml` 是可选的单域配置。将它追加到当前部署的 Compose 文件列表，保留站点原有的覆盖文件。使用包含 Taxis 的工作台镜像，准备独立的 `taxis.env`（权限 `0600`），每次运行 Compose 时通过 `--env-file .env --env-file taxis.env` 加载。以下配置仅用于该部署。

- `TAXIS_PLATFORM_DOMAIN_ID` 为平台域 ID。`TAXIS_DOMAIN` 为库内别名，以小写字母开头，仅使用小写字母、数字与下划线，最多 37 个字符。
- `TAXIS_DB_PASSWORD`、`TAXIS_RUNTIME_PASSWORD`、`TAXIS_READER_PASSWORD` 和 `TAXIS_BRIDGE_KEY` 分别使用独立的 32 字节随机值，编码为十六进制。数据引擎通过 `TAXIS_DOMAINS` 连接指定域。运行服务与一次性迁移使用不同数据库身份。
- 每个域自带 OntoPlato 智能体和工作流两个执行适配器。Compose 将 `TAXIS_PLATFORM_DOMAIN_ID` 和当前部署的内部网关地址 `TAXIS_PLATFORM_URL` 传给 Taxis。由域管理员登记资源、选择执行成员并授权给项目。管理入口需要 `taxis.executors` 权限和域管理员身份。项目查询还会校验动作范围及项目职责。
- 可在 **系统设置 → 连接 → 执行适配器** 新增多套 Hermes 或外部网关实例。服务端可选的 `TAXIS_EXECUTORS` 保留已有连接、别名和授权范围，平台预置资源归入对应内置适配器。使用该配置预置的连接由部署人员维护。
- 本次升级先备份数据库和站点配置，再用新镜像执行 `taxis-migrate` 至 `015_project_conversation.sql`，然后重新创建 Taxis 服务。资源执行凭据和外部令牌在私有表中加密保存。恢复时需使用原域别名和 `TAXIS_BRIDGE_KEY`。轮换桥接密钥后，在管理界面为外部实例重新填写令牌，并重新保存内置资源授权。
- 已开通的域升级后，由域管理员调用 `POST /api/data-query/taxis/install` 并提交 `{}`，登记只读视图 `taxis_goal_control_v1` 和 `taxis_effect_review_v1`。将外部操作核实视图限于获授权的项目负责人、经理和协调人。新增的 `taxis_effect_decision_v1` 包含凭据引用和说明，按项目仅授权给负责人。核实与重试分别检查 `ResolveIssue` 和 `RetryExecution` 动作权限。核对升级前未结的执行记录。按项目范围授权，将 `review_reason` 限于获授权的管理人员。升级后检查原有目标的达成判据和等待中的复查时间。
- 重新登记后，按项目向需要起草的成员授权 `RequestDraft`，核对该成员的智能体登记及独立的 `SubmitDeliverable` 权限。起草授权包含查看本人当前委派的输入正文和草稿。草稿保存在 Taxis 私有执行记录中。
- 启动 `taxis-db`，运行 `taxis-migrate`，确认成功退出，再启动 `taxis`。确认健康后重新创建 `data-engine`，从应用广场开通并检查原业务源及只读源。数据库使用独立卷 `taxis_data`。包含数据库变更的升级需要先备份并重新运行迁移，自动更新镜像时也要执行这一步。

## 挂载现场自备执行引擎

开源、可分发的官方外置执行引擎（例如双架构 `amd64`/`arm64` 的 `ontoplato:execution-engine-adapter:opencode`，已从默认 `agent-runtime` 镜像移出）通过 **超管控制台 → 市场** 在线安装或从离线包上传安装，由 `agent-runtime` 持久卷（`./agent_runtime_data:/data`）管理，落盘后重启 `agent-runtime` 生效，无需手动挂载宿主机目录。

本节适用于不随镜像或市场分发的现场自备专有执行引擎程序（如 Claude Code）：默认 `docker-compose.yml` 不挂载宿主机引擎目录，由现场通过自维护附加编排挂载到 `agent-runtime` 容器内固定的 `/usr/local/lib/ontoplato-engines`（该目录随 `/usr` 只读进入每个会话沙箱，适配器的探测与启动共用这一路径）：

1. 在宿主机自建引擎目录（例如 `./agent_runtime_engines` 或绝对路径）并放入对应引擎程序。
2. 在部署目录新建现场自维护附加编排（例如 `docker-compose.site-engines.yml`）：

   ```yaml
   services:
     agent-runtime:
       volumes:
         - <宿主目录>:/usr/local/lib/ontoplato-engines:ro,z
   ```

3. 在 `.env` 的 `COMPOSE_FILE` 末尾追加该文件（例如 `COMPOSE_FILE=docker-compose.yml:docker-compose.site-engines.yml`；已有其他附加编排时继续以 `:` 追加），然后执行 `docker compose up -d --force-recreate --no-deps agent-runtime` 使挂载生效。升级与更新部署时，该文件会随其他现场自维护附加编排一起保留。

各引擎的现场安装要求见对应适配器的能力清单。

<a name="back-up-authentication-secrets"></a>

## 认证密钥的保管与备份

下面两项配置直接关系到账号登录和 API Key 校验，日常运维与迁移时务必区分清楚：

- **`ONTOMATO_AUTH_SALT`（口令与 API Key 共用盐）**：全新部署时由 `python3 prepare-env.py .env` 随机生成（迁移恢复时可通过 `prepare-env.py --auth-salt-file` 导入原盐）。账号密码和已签发 API Key 的存储校验全部依赖这个盐。只要换掉盐，或者丢了包含原盐的 `.env` 且没有备份，现有密码和 API Key 都会全部失效。因此**数据库和 `.env` 必须一起备份、一起恢复**；把数据库恢复到另一套新装实例时，一定要把原来的盐一并带过去。
- **`SA_TOKEN_JWT_SECRET`（登录令牌签名密钥）**：全新部署时由 `python3 prepare-env.py .env` 随机生成，用来签发和验证登录令牌。更换或轮换这个密钥后，此前签发的登录令牌会失效，用户重新登录一次即可，不会影响已有密码和 API Key。

另外，`ONTOMATO_MODEL_RUNTIME_TOKEN` 用于加密和解密数据库中已保存的模型 API Key（以及服务商连接密钥）：

- **备份与迁移须带回原令牌**：恢复或迁移数据库时，必须将原来的 `ONTOMATO_MODEL_RUNTIME_TOKEN` 随 `.env` 一并带回，否则无法解密库内既有模型密钥。
- **不要在已有密文时直接换令牌**：`agent-runtime` 启动时会读取并解密库内既有模型配置，配置保存前也会先读旧配置；若直接修改 `ONTOMATO_MODEL_RUNTIME_TOKEN`，遇到旧令牌加密的存量密文可能导致服务启动即失败，且无法在界面通过重新录入或覆盖保存恢复。日常运维应保留原令牌；确需轮换时，须在切换前完成存量密文的配套迁移，并在修改 `.env` 后只重建这三个服务以注入新环境变量：`docker compose up -d --force-recreate --no-deps workbench data-engine agent-runtime`（不加服务名会连 PostgreSQL 和网关一起重建）。

<a name="configure-the-initial-super-administrator"></a>

## 配置初始超管

- **首次部署设置**：在空库首次启动前，在部署目录权限为 `0600` 的 `.env` 文件中明文写入 `ONTOMATO_INITIAL_SUPER_ADMIN_PASSWORD`（为空或未设置时，数据引擎初始化 `superAdmin` 会直接报错中止）。请把 `.env` 当作敏感密钥文件妥善保管，不要提交到代码库或随手转发。具体启动步骤见[使用 Docker Compose 部署](install.md#使用-docker-compose-部署)。
- **生效边界**：该变量只在空库首次初始化 `superAdmin` 时使用。一旦数据库里已经存在 `superAdmin`，服务启动就会沿用库里的既有凭据；重启、更新部署或事后修改 `.env` 里的这个值，都不会重置已有超管账号的密码。

域管理员的密码不在 `.env` 里配置，而是在[创建第一个业务域](install.md#创建第一个业务域)时由建域人单独指定。

<a name="configure-a-running-domain"></a>

## 配置运行中的域

`superAdmin` 不进入业务域，以下配置请使用目标域的域管理员账号登录后完成：

1. **配置模型与向量重建**：
   - 打开 **系统设置 → 模型 → 服务商和模型**，添加模型服务商并登记对话模型与向量模型（向量模型必填正整数维度；`anthropic` 服务商不支持向量模型，如需启用业务知识、指标与动作语义召回，至少需配置一个提供向量模型的服务商）。点击模型行的 **测试** 可直接验证连通性。
   - 专用重排模型：在 **服务商和模型** 中把类型设为 **重排序**，填写支持 `/v1/rerank` 的 OpenAI 兼容服务商和模型名，并测试连接。每个域最多配置一个重排模型。知识检索默认开启重排，直接使用该模型的分数筛选和排序，不再让对话模型生成排序 JSON；未配置重排模型时返回经权限复核的基础检索结果。可在检索设置中关闭重排。按服务延迟设置超时和重试次数，例如 12 秒、0 次重试。
   - 再到 **系统设置 → 模型 → 模型用途** 为本域指定默认对话模型（及可选思考档位）、向量模型以及各系统后台任务与本体服务智能体的模型选择（留空则跟随域默认）。默认对话模型与向量模型可独立保存或清空（清空向量模型不触发重建，但向量召回会报未配置）。更换向量模型或修改维度会进入待重建状态，需在该页启动并完成向量重建，重建完成前本域向量检索暂停。
2. **调通用问数参数**：打开 **系统设置 → 系统 → 通用**，按需调整知识召回条数（默认 `10`）、DSL 时限（界面按秒输入，默认 `300` 秒）与后端语言。整页一次校验落库，改动影响下一次读取与执行，不改变已在途的任务。
3. **检查业务数据源**：打开 **系统设置 → 连接 → 数据适配器**，配置单源或多数据源连接、查看动作试跑沙箱权限检查结果，并用当前草稿测试连通性（测试不保存也不切换已生效配置）。
   - **外部数据适配器插件**：如需接入未内置的数据源（如官方已内置对应厂商 JDBC 驱动的达梦 `dm`、DB2 `db2`、Oracle `oracle`），推荐由 `superAdmin` 在 **超管控制台 → 市场** 在线安装或通过 **从文件安装** 导入按目标平台版本下载的离线包/离线组合包，落盘后执行 `docker compose restart data-engine` 生效。若需在首次离线启动或跨代离线迁移前就绪，可直接将市场原制品 ZIP 解压至部署目录的 `backend_data/adapters/<插件名>/`（容器内对应 `/deploy/adapters/`，复用现有 `./backend_data:/deploy` 挂载，**保留包内 `ontoplato-market.json` 及全部 JAR/驱动文件**）后再启动 `data-engine`，服务启动自动加载并由市场自动识别。若通过 `.env` 的 `ONTOMATO_ADAPTER_PLUGINS_DIR` 覆盖插件目录，须确保目标路径已挂载且在 `data-engine` 容器内可见，并执行 `docker compose up -d --force-recreate data-engine` 重建容器使新环境变量生效。目录结构、SPI 发现与插件接口版本约定见[数据适配器插件](../capabilities/data-adapter-plugins.md)。
4. **配置沙箱出网**：打开 **系统设置 → 连接 → 沙箱出网**，查看当前部署级只读摘要，并在「出网策略」页签维护本域默认策略与目标规则（支持写域名如 `example.com`，同时覆盖自身与全部子域名、不另设 `*.` 通配写法，也支持 IP 如 `10.20.30.40` 或 CIDR 网段如 `10.20.30.0/24`，可选限定 HTTP 方法；拒绝通配符 `*`、路径、单段内部主机名与回环/链路本地/云元数据地址；访问部署自身容器网段之外的普通私网 IP 须同时在部署级开启 `allowPrivateNetworks`，部署自身容器网段始终永久禁止）。不限定 HTTP 方法时，代理通过 `CONNECT` 原样转发 HTTPS（不解开 TLS，动作代码自带的私有 CA 证书校验照常生效）；限定 HTTP 方法时代理再解开 TLS 按方法判定。在交互对话中命中「询问」的请求会向发起人提供「拒绝（默认） / 允许本次 / 本次会话允许此域名」三个选项；动作、函数与后台任务命中「询问」或未命中规则时一律拒绝，须由域管理员在此处放行目标。切换到「出网记录」页签可按判定结果、来源、方法（含 `CONNECT` 透传隧道）与目标检索审计记录（仅留存元数据，不记录请求头、查询参数或正文，按部署级 `retentionDays` 滚动清理）；本域出网策略随域配置包 v5 一并导出和恢复。

模型和数据连接就绪后，继续按[模型与数据](../capabilities/model-and-data.md#连接数据源导入与验证)完成建模、映射和验证。
