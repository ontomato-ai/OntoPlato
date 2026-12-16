# Local development and builds

This page is for OntoPlato developers, covering the repository layout, local development entry points, and container image builds. For production deployment with pre-built images, see [Install OntoPlato](install.md) and the repository root `README.md`.

## Repository layout

- `apps/`: final application entry points (`workbench`, `data-engine`, `agent-runtime`, `gateway`, `praxis`).
- `packages/`: shared TypeScript, Vue, and Java packages (backend `workbench-server`, `agent-runtime`, `data-engine-core`, `data-adapters/*` including `m3`, `skill-scripts`, plus layered frontend and product-layer packages `contracts`, `design-tokens`, `markdown`, `platform-auth`, `platform-core`, `foundation-ui`, `agent-shell-ui`, `panel-runtime`, `apps-sdk`, `platform-shell`, `platform-web`, `builtin-panels`, and `platform-admin`).
- `applications/`: built-in application sources (`data-agent`).
- `skills/`: all 22 bilingual built-in `ontoplato-*` skills (`skills/zh/` and `skills/en/`).
- `deploy/`: public Docker Compose orchestration, `.env.example`, `initdb.sh`, `prepare-env.py`, and `runtime_policy.py`.
- `docker/` and `dev/`: container build Dockerfiles and local development Compose files.

## Product image build entry points

Run `make build ARCH=amd64` (or `arm64`) at the repository root to build the five runnable images in order: `workbench`, `data-engine`, `agent-runtime`, `gateway`, and `praxis`. Each service also has its own Make target (`workbench`, `data-engine`, `agent-runtime`, `gateway`, `praxis`). Docker caches dependency layers before copying application source; the `workbench` image also bundles the unified browser frontend.

Local build aliases are `workbench:deploy-<arch>`, `data-engine:deploy-<arch>`, `ontomato-agent-runtime:deploy-<arch>`, `ontomato-gateway:deploy-<arch>`, and `ontomato-praxis:deploy-<arch>` (see `scripts/registry.sh` for GHCR publication names). Versioned tags include the source commit hash, and append a dirty marker whenever any participating source tree has uncommitted changes.

The build host needs Node.js 24+, Git, Make, and Docker with Buildx. `ARCH` defaults to the host architecture, and `PROMPT_LANG` (default `en`, supporting `zh` or `en`) selects the Java prompt language. Base image digests and pnpm versions are pinned in each Dockerfile. Host-level build arguments `DEBIAN_MIRROR`, `DEBIAN_SECURITY_MIRROR`, and `PIP_INDEX_URL` remain supported: when a Debian mirror is set, the build installs packages from it and restores the base image's original sources afterward, automatically falling back once to the original sources on failure; leave them empty to use official sources directly. `GITHUB_DOWNLOAD_PROXIES` optionally accepts space-separated URL prefixes tried in order before GitHub when `agent-runtime` downloads pinned Codex and nsjail binaries; every download is still verified against its locked SHA256.

CI publishes final images: pushes to `develop` publish the moving `dev` tag (`linux/amd64` only); `v<major>.<minor>.<patch>-rc.<N>` tags on `release/*` publish fixed `<version>` and moving `rc` tags (multi-architecture `linux/amd64` and `linux/arm64`, without touching `main` or `latest`); formal `v<major>.<minor>.<patch>` tags on `main` (fast-forwarded from `release/<major>.<minor>`) publish fixed `<version>` and moving `latest` tags (multi-architecture). Other `v*` tag shapes do not publish images. PRs targeting `develop`, `release/*`, or `main` run checks only without publishing images (see `.github/workflows/pr-checks.yml`). GitHub Runners maintain BuildKit cache via `BUILD_CACHE_REF` in a dedicated cache package (`ghcr.io/ontomato-ai/ontoplato-build-cache`): one `<image>-<arch>` ref per image and architecture, read/write with `mode=max` on mainline and release tags and read-only (`BUILD_CACHE_READ_ONLY=true`) on rehearsal branches so intermediate layers are reused on fresh runners. `make build` never pushes images.

## Local development (Node and unified frontend)

After running `pnpm install` at the repository root, start the frontend and Node workbench processes with:

- `pnpm dev`: starts the agent runtime first, then runs the two processes below in the foreground (without the `8080` gateway); Vite waits for the workbench service to be ready, and signals are forwarded to child processes.
- `pnpm dev:server`: Node workbench service (`tsx watch src/index.ts` in `apps/workbench`, default port `3000`).
- `pnpm dev:web`: standalone Vite dev server for the unified frontend (port `5173`; to access via the unified gateway at `http://localhost:8080/`, use the one-command full-stack entry `pnpm dev:up` below).

Node.js 24+ and pnpm 9+ are required. Dependencies always use exact versions without `^` or `~`; `.npmrc` sets `save-exact=true` so `pnpm add` writes exact versions.

The agent runtime runs in a Docker container with a Linux session sandbox. Set `AGENT_RUNTIME_DEV_IMAGE` in the repository root `.env` to choose a compatible runtime image. PostgreSQL and the runtime's configured callback URLs must be reachable from the Docker container.

The Node service reads `.env` at the repository root (process environment variables take precedence) and writes runtime data to `data/`. Ontology Manager requests are proxied through the gateway to the data engine. When running `pnpm dev` alone, the Java data engine and PostgreSQL must be started separately.

## Local development (Java data engine)

Instance graph browsing queries the data source on demand; startup neither scans business tables nor builds an in-memory instance graph. Overview counts instances per authorized object type and then proportionally reads at most 1,000 records using the largest-remainder method (ties broken by class name), reserving at least one node for each non-empty class when the budget allows; if the total is 1,000 or less all records are returned. Overview reads at most 2,000 relationships between sampled records; search returns up to 50 matches, and neighborhood expansion returns 100 relationships per page. Queries are read-only with a 10-second per-statement timeout and a shared concurrency limit of 4. Refreshing the overview recounts instances and caches the statistics for 60 seconds; full connection counts and connectivity statistics are not computed during browsing.

**JDK 21** is required locally. Running `node apps/data-engine/dev.mjs [extra Maven args]` from the repository root launches the official Maven Wrapper (`./mvnw` on POSIX, `.\mvnw.cmd` on Windows) in the foreground from the reactor root with `-B -ntp -DskipTests -pl apps/data-engine -am spring-boot:run`, running the current working tree directly without `mvn install`. Extra arguments are passed through to Maven as-is (for example `-o`).

- Before Spring starts, the JVM prepares `apps/data-engine/.dev` (`conf`, `skills`, `logs`, `python`; used as the JVM working directory with `conf` first on the classpath) using the same sync rules as the container: same-name files are overwritten, new files are added, extra files are kept, and `application.yml` is copied only when missing.
- Prepare `.env` from `.env.example` at the repository root; Node and Java share it, with process environment variables taking precedence. Missing files fail before Maven starts.
- This entry point starts only the JVM; PostgreSQL must be ready separately. External MCP servers are configured in the agent runtime.
- Foreground signal handling matches the full-stack entry: on Unix, `SIGINT`/`SIGTERM` are forwarded to the Maven Wrapper; on Windows, it waits for child processes in the same console to exit.

## Synchronize running versions after code updates

After pulling, merging, or switching code, confirm that local services loaded the current code and then verify page access. An open port or a health endpoint returning 200 does not establish version consistency. `pnpm dev:up` reuses an already running Java service without automatically determining whether its source changed.

1. Record the starting revision and uncommitted changes before updating. Inspect the changed paths and any uncommitted service sources or resources to identify affected services. Preserve local data and unrelated edits.
2. Changes to Java sources, Maven configuration, resources, generated product catalogs, authorization definitions, or migrations require recompilation and restarting the affected Java service through `node apps/data-engine/dev.mjs`. Confirm that the previous process stopped and wait for startup migrations to complete. The running process must have started after the relevant build.
3. Confirm that Node service watchers restarted their processes; explicitly synchronize and restart when dependencies, environment, or startup-generated resources changed. Synchronize dependencies when package manifests or lockfiles changed. Frontend-only styles and components normally use Vite hot reload. Rebuild containers only when their build inputs changed.
4. Check affected business APIs and pages with the current signed-in identity. When shared contracts or authorization changed, verify at least Personal workspace, Agent Platform, and Ontology Manager, including panel loading and authenticated read requests. Investigate unexpected 401/403 responses as version, migration, or request problems instead of bypassing them with broader permissions.

A local update is complete only after running versions, migrations, and access checks pass. Report unresolved failures explicitly; a successful pull or build alone is insufficient.

## One-command full-stack development entry point

From the repository root, `pnpm dev:up` / `pnpm dev:down` / `pnpm dev:status` / `pnpm dev:logs` manage the entire local development stack in order: PostgreSQL → Java ready → standalone runtime, gateway, and foreground Node processes. Java logs append to `apps/data-engine/.dev/logs/dev-backend.log`. The host must have **Node.js 24+, pnpm 9+, JDK 21, Docker, and Docker Compose v2** pre-installed (the orchestration scripts themselves require no extra third-party runtime tools).

- `dev:up`: checks ports, `.env`, and `dev/postgres.compose.yml`, then starts Compose. Only Node/Vite processes run in the foreground (explicitly setting `PORT=3000`), and `Ctrl-C` stops only that group; if PG/Java are already running for this worktree they are reused, and if a port is occupied by another process it exits with an error without touching other processes.
- `dev:down`: identifies and stops the frontend, Java entry point, and leftover Maven/RAGMain processes belonging to this worktree, re-verifying each PID's launch identity before stopping; finally runs `docker compose down` without `-v` to preserve data volumes.
- `dev:status` reports process ownership for this worktree and external port usage; `dev:logs` tails `dev-backend.log`.

Worktree identity: Compose project and volume names derive from the realpath of the product root (`<basename>-dev-<hash8>`), and services and volumes carry `dev.stack.root` and `dev.stack.product` labels; distinct worktrees stay isolated even when sharing a directory basename. After moving a directory, locate old volumes with `docker volume ls --filter label=dev.stack.product=<name>`; old volumes are not automatically migrated or deleted, and the database initialization script (`deploy/initdb.sh`) runs only when an empty volume is initialized for the first time.

Port conventions: Node (`3000`) and the unified frontend (`5173`) are fixed; PostgreSQL uses `POSTGRES_PORT` (default `5432`), and Java uses `SERVER_PORT` from `.env` (default `18087`). The browser entry for `pnpm dev:up` is `http://localhost:8080/`, with Ontology Manager at `/#/ontology`. `PUBLIC_BASE_PATH` prefixes both pages and APIs. Docker mounts the shared route template directly onto a pinned Nginx base image, so no product image build is needed for local development.
