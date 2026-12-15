# 本地开发与构建

本页面向 OntoPlato 开发者，说明仓库目录结构、本地开发启动入口以及容器镜像构建方式。使用预构建镜像部署生产环境请看[安装 OntoPlato](install.md)与仓根 `README.zh-CN.md`。

## 仓库目录结构

- `apps/`：最终应用入口（`workbench`、`data-engine`、`agent-runtime`、`gateway`、`praxis`）。
- `packages/`：共享的 TypeScript、Vue 与 Java 包（服务端 `workbench-server`、`agent-runtime`、`data-engine-core`、含 `m3` 在内的 `data-adapters/*`、`skill-scripts`，以及按层拆分的前端与产品层包 `contracts`、`design-tokens`、`markdown`、`platform-auth`、`platform-core`、`foundation-ui`、`agent-shell-ui`、`panel-runtime`、`apps-sdk`、`platform-shell`、`platform-web`、`builtin-panels`、`platform-admin`）。
- `applications/`：内置应用源文件（`data-agent`）。
- `skills/`：全部 22 个中英文内置 `ontoplato-*` 技能（`skills/zh/` 与 `skills/en/`）。
- `deploy/`：公开 Docker Compose 编排、`.env.example`、`initdb.sh`、`prepare-env.py` 与 `runtime_policy.py`。
- `docker/` 与 `dev/`：容器构建 Dockerfile 与本地开发 Compose 编排。

## 产品镜像构建入口

在仓库根目录执行 `make build ARCH=amd64`（或 `arm64`），按顺序构建 5 张可运行镜像：`workbench`、`data-engine`、`agent-runtime`、`gateway` 与 `praxis`。每个服务也都有各自的 Make 目标（`workbench`、`data-engine`、`agent-runtime`、`gateway`、`praxis`）。Docker 会缓存依赖层，之后再拷贝应用源码；`workbench` 镜像同时包含统一浏览器前端。

本地构建别名分别为 `workbench:deploy-<arch>`、`data-engine:deploy-<arch>`、`ontomato-agent-runtime:deploy-<arch>`、`ontomato-gateway:deploy-<arch>` 和 `ontomato-praxis:deploy-<arch>`（GHCR 发布镜像名见 `scripts/registry.sh`）。带版本号的标签包含源码提交哈希；任一参与构建的源码树存在未提交改动时会附带 dirty 标记。

构建宿主机需要 Node.js 24+、Git、Make 以及支持 Buildx 的 Docker。`ARCH` 默认取宿主机架构，`PROMPT_LANG`（默认 `en`，支持 `zh` 或 `en`）选择 Java 提示词语言。基础镜像摘要与 pnpm 版本写在各自的 Dockerfile 中。宿主机级构建参数保留 `DEBIAN_MIRROR`、`DEBIAN_SECURITY_MIRROR` 和 `PIP_INDEX_URL`：配置 Debian 镜像源时先从该源安装包再恢复基础镜像原源，安装失败则自动回退原源重试一次；留空则直接使用官方源。`GITHUB_DOWNLOAD_PROXIES` 可选填写空格分隔的 URL 前缀，供 `agent-runtime` 镜像在从 GitHub 下载固定版本的 Codex、nsjail 前依次尝试；每次下载都会校验锁定 SHA256。

CI 负责发布最终镜像：推送 `develop` 发布流动标签 `dev`（仅 `linux/amd64`）；在 `release/*` 分支上打 `v<主>.<次>.<补>-rc.<N>` 标签发布固定 `<版本>` 与流动标签 `rc`（双架构 `linux/amd64`、`linux/arm64`，不动 `main` 与 `latest`）；在 `main`（从 `release/<主>.<次>` 快进）上打正式 `v<主>.<次>.<补>` 标签发布固定 `<版本>` 与流动标签 `latest`（双架构）。其他形状的 `v*` 标签不再发布镜像。指向 `develop`、`release/*` 或 `main` 的 PR 只运行检查，不发布镜像（见 `.github/workflows/pr-checks.yml`）。GitHub Runner 通过 `BUILD_CACHE_REF` 在独立缓存包（`ghcr.io/ontomato-ai/ontoplato-build-cache`）中维护 BuildKit 缓存：每张镜像与每种架构各用一个 `<image>-<arch>` 引用，主干与发版标签使用 `mode=max` 读写，彩排分支只读（`BUILD_CACHE_READ_ONLY=true`），使中间层可在全新 Runner 上复用。`make build` 不会推送镜像。

## 本地开发（Node 与统一前端）

在仓库根目录执行 `pnpm install` 后，可通过以下命令启动前端与 Node 工作台进程：

- `pnpm dev`：先启动 agent 运行时，再在前台运行以下两个进程（不含 `8080` 网关）；Vite 会等待工作台服务就绪，信号会转发给子进程。
- `pnpm dev:server`：Node 工作台服务（在 `apps/workbench` 中执行 `tsx watch src/index.ts`，默认端口 `3000`）。
- `pnpm dev:web`：单独启动统一前端的 Vite 开发服务（端口 `5173`；如需通过统一网关 `http://localhost:8080/` 访问，请使用下文一键全栈入口 `pnpm dev:up`）。

需要 Node 24+ 和 pnpm 9+。依赖一律使用精确版本号，不使用 `^` 或 `~`；`.npmrc` 配置了 `save-exact=true`，`pnpm add` 会写入精确版本。

agent 运行时运行在带 Linux 会话沙箱的 Docker 容器中。在仓库根目录 `.env` 中设置 `AGENT_RUNTIME_DEV_IMAGE` 选择兼容的运行时镜像。PostgreSQL 与运行时配置的回调地址必须可从 Docker 容器访问。

Node 服务读取仓根 `.env`（进程环境变量优先级更高），运行数据写入 `data/`。本体管理器请求经由网关转发到数据引擎。单独运行 `pnpm dev` 时，Java 数据引擎与 PostgreSQL 需另行就绪。

## 本地开发（Java 数据引擎）

实例图谱浏览按需查询数据源，启动时不扫描业务表也不在内存中构建实例图谱。概览会统计每个有权访问的对象类型的实例数，再按最大余数法按比例最多读取 1,000 条记录（并列按类名排序），在配额允许时为每个非空类至少保留 1 个节点；总数不超过 1,000 时全部返回。概览最多读取采样记录间的 2,000 条关系；搜索最多返回 50 条匹配，邻域展开每页返回 100 条关系。查询为只读，单语句超时 10 秒，共享 4 并发上限。刷新概览会重新计数并把统计结果缓存 60 秒；浏览期间不计算全量连接数和连通性统计。

本机需已安装 **JDK 21**。在仓库根目录执行 `node apps/data-engine/dev.mjs [额外 Maven 参数]` 会从聚合根在前台运行官方 Maven Wrapper（POSIX 为 `./mvnw`，Windows 为 `.\mvnw.cmd`），参数为 `-B -ntp -DskipTests -pl apps/data-engine -am spring-boot:run`，直接运行当前工作树源码而无需 `mvn install`。额外参数原样透传给 Maven（例如 `-o`）。

- JVM 在 Spring 启动前准备 `apps/data-engine/.dev`（`conf`、`skills`、`logs`、`python`；作为 JVM 工作目录且 `conf` 排在 classpath 首位），同步规则与容器一致：同名覆盖、新增补齐、多余保留，`application.yml` 仅在缺失时复制。
- 从仓根 `.env.example` 准备 `.env`；Node 与 Java 共用该文件，进程环境变量优先。缺失文件会在启动 Maven 前报错。
- 该入口只启动 JVM，PostgreSQL 需单独就绪；外部 MCP 服务在 agent 运行时中配置。
- 前台信号规则与全栈入口一致：Unix 下 `SIGINT`/`SIGTERM` 转发给 Maven Wrapper；Windows 下等待同一控制台中的子进程自行退出。

## 拉取代码后的运行版本同步

拉取、合并或切换代码后，需要确认本地运行的服务已加载当前代码，再验证页面访问；端口可连通或健康接口返回 200 不能证明运行版本一致。`pnpm dev:up` 会复用已经运行的 Java 服务，不会据此自动判断源码是否变化。

1. 更新前记录当前提交和未提交改动，更新后按变更文件判断受影响的服务，同时检查尚未提交的服务源码与资源。保留本地数据和无关改动。
2. Java 源码、Maven 配置、资源、生成的产品目录、权限定义或迁移发生变化时，重新编译并通过 `node apps/data-engine/dev.mjs` 启动受影响的 Java 服务，确认旧进程已停止，并等待启动迁移完成。运行进程的启动时间应晚于相关构建。
3. Node 服务需要确认监听器已经重启；依赖、环境或启动生成资源改变时显式同步并重启。依赖清单或锁文件改变时同步依赖。纯前端样式和组件通常通过 Vite 热更新，容器仅在其构建输入发生变化时重建。
4. 使用当前登录身份检查受影响的业务接口和页面。共享契约或权限变化时，至少核对个人工作台、智能体平台和本体管理器的页面加载及已认证读取请求。遇到意外的 401/403 应定位版本、迁移或请求问题，不通过放宽权限绕过。

只有运行版本、迁移和访问检查均通过，才算本地更新完成；有未解决的问题时应明确报告，不能仅以拉取或构建成功作为完成依据。

## 一键全栈开发入口

在仓库根目录下，`pnpm dev:up` / `pnpm dev:down` / `pnpm dev:status` / `pnpm dev:logs` 按 PostgreSQL → Java 就绪 → 独立运行时、网关与前台 Node 进程的顺序管理整套本地开发栈。Java 日志追加写入 `apps/data-engine/.dev/logs/dev-backend.log`。本机需预先具备 **Node.js 24+、pnpm 9+、JDK 21、Docker 与 Docker Compose v2**（编排脚本本身不依赖额外第三方运行工具）。

- `dev:up`：检查端口、`.env` 和 `dev/postgres.compose.yml` 后启动 Compose。仅 Node/Vite 进程在前台运行（显式设置 `PORT=3000`），`Ctrl-C` 只停这一组；本工作树的 PG/Java 已在运行时会复用，端口被其他进程占用时报错退出且不动其他进程。
- `dev:down`：按当前工作树的实际命令与入口识别并停止前端、Java 入口和残留的 Maven/RAGMain 进程，停止前会复核 PID 启动身份；最后执行不带 `-v` 的 `docker compose down`，保留数据卷。
- `dev:status` 报告当前工作树的进程归属与外部端口占用，`dev:logs` 跟踪 `dev-backend.log` 末尾。

工作树标识：Compose 项目名与数据卷名由产品根的 realpath 派生（`<basename>-dev-<hash8>`），服务和数据卷带有 `dev.stack.root` 和 `dev.stack.product` 标签；不同 worktree 即使目录基名相同也互相隔离。目录移动后可用 `docker volume ls --filter label=dev.stack.product=<name>` 查旧卷；旧卷不会自动迁移或删除，建库初始化脚本（`deploy/initdb.sh`）仅在空卷首次初始化时执行。

端口约定：Node（`3000`）与统一前端（`5173`）固定；PostgreSQL 使用 `POSTGRES_PORT`（默认 `5432`），Java 使用 `.env` 中的 `SERVER_PORT`（默认 `18087`）。`pnpm dev:up` 的浏览器入口为 `http://localhost:8080/`，本体管理器位于 `/#/ontology`。`PUBLIC_BASE_PATH` 会同时为页面与 API 加前缀。Docker 直接以固定版本的 Nginx 基础镜像挂载共用路由模板，本地开发无需构建产品镜像。
