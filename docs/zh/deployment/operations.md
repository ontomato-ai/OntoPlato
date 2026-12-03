# 运维

需要核对运行版本、查看服务与运行日志、备份数据、在域之间发布或恢复配置，或者更新现有部署时，读本页。

## 查版本、日志与备份

- **核对当前版本**：用 `superAdmin` 打开 **超管控制台 → 系统监控** 查看运行版本号，也可以直接看部署目录 `.env` 里的 `ONTOMATO_VERSION`。
- **排查某次问数或智能体运行**：打开 **运维诊断 → Turn 取证**，带上出问题那一轮的轮次号、运行 ID（或关联号）和大致时间，先调出消息、日志和产物，锁定第一处有明确证据的失败点，详见[运行排查](../capabilities/agents-and-skills.md#diagnose-a-run)。
- **按时间和服务查日志**：在界面打开 **运维诊断 → 实时日志**。如果服务本身起不来，或者需要从宿主机侧查看容器状态，切到部署目录执行 `docker compose ps` 和 `docker compose logs --tail 100`。
- **日常备份范围**：完整实例备份必须同时覆盖同一时间点的 PostgreSQL 数据库（平台主库 `POSTGRES_DB`，默认 `ontoplato`；数据引擎库 `DATA_ENGINE_DB`，默认 `ontoplato_engine`）、包含原盐和运行密钥的 `.env`（见[认证密钥的保管与备份](configuration.md#back-up-authentication-secrets)），以及部署目录下的持久化挂载目录（`./backend_data`、`./frontend_data`、`./agent_runtime_data`）和实际使用的 Compose 文件。

<a name="publish-and-restore-domain-configuration"></a>

## 发布、备份与恢复域配置

需要在**同一套本体服务实例**的不同域之间同步配置（例如正式域导出到测试域治理，验收后再发布回正式域），或从备份把目标域配置滚回之前的状态时，使用本仓的 [`ontoplato-domain-config` 技能](../../../skills/zh/ontoplato-domain-config/SKILL.md)。

该配置包只覆盖技能说明中列出的本体、动作、函数、已发布指标视图及其预设参数组、业务知识和组织权限配置（工作流生成的指标及其预设参数组和专属函数、产品操作登记的函数默认排除，导入时目标域这些保留资产保持不动）。底层数据库、业务库数据、数据源连接、模型配置和运行产物文件不在包内，需要按各自的备份方式单独保护。

### 发布已验收的域配置

1. **核对前置条件**：确认源域和目标域位于同一套服务实例、使用完全一致的规范服务 URL、两域均具备内置域管理员凭据且向量配置一致并处于就绪状态，并明确本次被授权覆盖的目标域，见 [`ontoplato-domain-config` 技能说明](../../../skills/zh/ontoplato-domain-config/SKILL.md) 的运行条件。
2. **导出并导入配置包**：从已验收的源域导出配置包，再按 [`ontoplato-domain-config` 技能说明](../../../skills/zh/ontoplato-domain-config/SKILL.md) 的执行步骤导入目标域。导入前，后端会在不落库的前提下走与正式导入同一套属主校验路径做**完整预检**（任意表出现未知列、非法字段或约束违背都会整包拒绝并指明表名与行号）；预检通过后，脚本先自动保存目标域当前配置的备份，再执行替换。每次导出、备份和报告都必须使用全新文件名，按 `0600` 私密文件妥善保管，不要手工改包或混拼不同域的数据。
3. **核对报告并实测验证**：跨域发布时，后端会为包内单 ID 资产（含 `metric_view_binding` 预设参数组）统一生成新 ID 并替换关联，目标域原有账号、成员及 API Key 保持不变。导入结束后，打开报告检查目标域、各表写入数量、授权变更明细以及资产的新旧 ID 对照（`idMap`——外部若有直接按 ID 引用资产的调用方，须按报告更新引用）。接着用目标域验证代表性的本体读取、核对生效授权，并确认原有 API Key 仍能正常调用，见 [`ontoplato-domain-config` 技能说明](../../../skills/zh/ontoplato-domain-config/SKILL.md) 的结果与恢复章节。

### 从目标域备份恢复

**重要提示：恢复会把配置包覆盖的域配置整体退回到备份那一刻的状态。** 备份之后新授予的权限会被撤回，之后新增或修改过的配置会被删除或还原为旧值；业务数据和连接配置需由使用方配合处理。

恢复时必须选用**同一个域**生成的备份文件（跨服务或跨域会被拒绝），并为恢复前自动生成的新备份指定一个未用过的文件名。同域恢复会保留对象原编号，并按备份时点对齐策略、角色与授权（备份中有而现库缺失的授权会恢复，备份后新增的授权会移除；若备份里指向保留资产的授权因目标资产已删除而失效，会跳过该条并在报告的 `skippedGrants` 中逐条列出）。完成后先看报告中的授权变更与跳过项，再复核目标域生效权限。如果提交时发生超时或状态不明，**立刻停止并先读取目标域实际状态**，不要盲目重试，也不要自动重导备份，见 [`ontoplato-domain-config` 技能说明](../../../skills/zh/ontoplato-domain-config/SKILL.md)。

<a name="update-deployment"></a>

## 更新部署

### 手工拉取新镜像更新（推荐用于生产环境）

1. **备份现场**：先备份 PostgreSQL 数据库、包含 `ONTOMATO_AUTH_SALT` 的 `.env`（见[认证密钥的保管与备份](configuration.md#back-up-authentication-secrets)）、现用 Compose 文件与持久化挂载目录，并记下当前各应用容器的镜像摘要以便必要时回滚。
2. **核对配置与编排变更**：对照目标版本变更说明检查 `docker-compose.yml`（及叠加编排、`initdb.sh`）与 `.env.example`，若版本调整了服务名、网络名或环境变量传递，需同步更新编排文件。**不要用新版 `.env.example` 覆盖现有 `.env`**；只在原 `.env` 中将 `ONTOMATO_VERSION`（以及如手动固定过的单项 `*_IMAGE` 变量）改成目标版本，并补齐该版本要求的新配置项。如果更新的是沿用旧默认名称初始化 PostgreSQL 数据卷的存量部署（`COMPOSE_PROJECT_NAME=data-agent-v4`、`POSTGRES_USER=data_agent`、`POSTGRES_DB=data_agent`、`DATA_ENGINE_DB=datarag`），请在重启前于 `.env` 中显式固定上述原名称，以确保新编排继续挂载原数据卷与原库。
3. **补齐密钥、拉取镜像并重启**：进入部署目录依次执行：

```bash
python3 prepare-env.py .env
docker compose pull
python3 prepare-env.py .env --sandbox-preflight
docker compose up -d --wait
```

   - `prepare-env.py .env` 只会为新版本新增的运行密钥生成值，不会覆盖 `.env` 中已有密钥。
   - `agent-runtime` 每次启动都会检查宿主沙箱策略；镜像更新或宿主策略变化后，务必执行 `--sandbox-preflight` 刷新策略文件后再 `up`。
4. **验收**：`docker compose up -d --wait` 返回后打开原访问地址，用 `superAdmin` 在 **超管控制台 → 系统监控** 确认版本号已切换，再以业务账号验证登录和常用查询。

如果当前实例包含旧版定时任务（`platform_task` / `trigger_def`）并需要切换到统一任务触发，请在启动新版服务前先按[将存量定时任务升级为统一任务触发](platform-schedules-upgrade.md)执行一次性转换。

### 可选自动更新（仅建议开发与测试环境）

需要让开发或测试实例自动跟随某个流动镜像标签（如 `dev`、`rc` 或 `latest`）时，可叠加仓库内的[自动更新编排](../../../deploy/docker-compose.autoupdate.yml)：

1. 在部署目录 `.env` 中将 `ONTOMATO_VERSION` 设为 `dev`（`develop` 日常开发版）、`rc`（发布候选版）或 `latest`（最新正式版），并确保未把单项 `*_IMAGE` 固定在旧版本号上。
2. 在 `.env` 中设置 `COMPOSE_FILE` 追加 `docker-compose.autoupdate.yml`（例如 `COMPOSE_FILE=docker-compose.yml:docker-compose.autoupdate.yml`），然后执行 `docker compose up -d`。

注意事项：
- **仅替换容器镜像，不同步编排与配置**：Watchtower 只会按现有容器配置拉取并替换应用镜像，**不会**自动同步 `docker-compose.yml`（及叠加编排、`initdb.sh`）或 `.env` 配置的变化，也不会刷新宿主沙箱策略。
- **跨编排变更版本必须手工更新**：凡是发版说明（Release Notes）中写明需要更新编排文件或 `.env` 的版本，**必须手工连同编排文件和 `.env`（如按需重跑 `python3 prepare-env.py .env` 及 `--sandbox-preflight`）一起按上文手工更新步骤升级**，不要单靠自动更新直接跨过带编排或配置变更的版本，否则可能因缺少新服务、新环境变量或新运行密钥导致服务启动失败或运行异常。
- **作用范围与切换方式**：该编排启动一个作用域限定在本 Compose 项目名（`COMPOSE_PROJECT_NAME`）的 Watchtower 容器（默认使用上游官方镜像 `nickfedor/watchtower:1.23.1`，国内网络拉不动时可配置 Docker 镜像加速或通过 `.env` 的 `WATCHTOWER_IMAGE` 覆盖），定期检查应用镜像标签是否指向新摘要；有更新时自动拉取、按原配置重建应用容器并清理旧镜像，**不触碰 `postgres`**。各个应用镜像独立重建，不保证瞬时同步切换；生产环境建议始终使用固定版本号手工更新。
