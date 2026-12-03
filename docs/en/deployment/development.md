# Local development and builds

This page is for OntoPlato developers: the repository layout, local development entry points, and container image builds. For production deployment with pre-built images, see [Install](install.md) and the repository root [README](../../../README.md).

## Repository layout

- `apps/`: final application entrypoints (`workbench`, `data-engine`, `agent-runtime`, `gateway`, `praxis`).
- `packages/`: shared TypeScript, Vue, and Java packages (`workbench-server`, `workbench-ui`, `data-engine-core`, `data-adapters/*` including `m3`, `apps-sdk`, `contracts`, `platform-auth`, `skill-scripts`, and UI/governance packages).
- `applications/`: built-in application sources (`data-agent`).
- `skills/`: all 20 built-in bilingual `ontoplato-*` skills (`skills/zh/` and `skills/en/`).
- `deploy/`: public Docker Compose orchestration, `.env.example`, `initdb.sh`, `prepare-env.py`, and `runtime_policy.py`.
- `docker/` and `dev/`: container build Dockerfiles and local development Compose files.

## Product build entry points

`make build ARCH=amd64` (or `arm64`) from the repository root builds the five runnable images in order: workbench, data engine, agent runtime, gateway, and praxis. Each service also has its own Make target (`workbench`, `data-engine`, `agent-runtime`, `gateway`, `praxis`). Docker caches the dependency layers; application source is copied afterwards. The workbench image also contains the unified browser application.

Local image aliases are `workbench:deploy-<arch>`, `data-engine:deploy-<arch>`, `ontomato-agent-runtime:deploy-<arch>`, `ontomato-gateway:deploy-<arch>`, and `ontomato-praxis:deploy-<arch>` (see `scripts/registry.sh` for GHCR publication names). Versioned tags include the source revision and a dirty marker when any participating source tree has uncommitted changes.

The build host needs Node.js 24+, Git, Make, and Docker with Buildx. `ARCH` defaults to the host architecture. `PROMPT_LANG` (`zh` or `en`) selects the Java prompt language. Base image digests and pnpm versions live in the Dockerfiles. `DEBIAN_MIRROR`, `DEBIAN_SECURITY_MIRROR`, and `PIP_INDEX_URL` remain host-level build settings. When a Debian mirror is set, the image installs its packages from it and then restores the base image's sources; if that install fails, it retries once from the original sources. Leaving the mirrors unset uses the official sources. `GITHUB_DOWNLOAD_PROXIES` optionally lists space-separated URL prefixes that the agent-runtime image tries, in order, before GitHub for its pinned downloads (Codex, nsjail); every download is still checked against its locked SHA256.

CI publishes final images. Pushes to `develop` publish the moving `dev` tag; `v<major>.<minor>.<patch>-rc.<N>` tags on `release/*` publish `<version>` plus `rc` without touching `main` or `latest`; formal `v<major>.<minor>.<patch>` tags on `main` (fast-forwarded from `release/<major>.<minor>`) publish `<version>` plus `latest`. Other `v*` tag shapes do not publish images. Pull requests into `develop`, `release/*`, or `main` run checks without publishing (see `.github/workflows/pr-checks.yml`). GitHub runners keep a BuildKit cache in a dedicated registry package (`ghcr.io/ontomato-ai/ontoplato-build-cache`) through `BUILD_CACHE_REF`: one `<image>-<arch>` ref per image and architecture, imported and exported with `mode=max` on mainline/tag builds and read-only (`BUILD_CACHE_READ_ONLY=true`) on rehearsal runs so intermediate layers survive a fresh runner. `make build` never publishes images.

## Local development (Node + unified web app)

From the repository root, after `pnpm install`, one command starts the frontend and Node workbench stack:

- `pnpm dev`: starts the agent runtime, then runs the two scripts below in the foreground; Vite waits for the workbench service to be ready. Signals are forwarded to the child processes.
- `pnpm dev:server`: the Node workbench service (`tsx watch src/index.ts` in `apps/workbench`, default port `3000`).
- `pnpm dev:web`: the unified web app's Vite dev server (internal port `5173`; open through the gateway on `8080`).

Node 24+ and pnpm 9+ are required. Dependencies always use exact versions, never `^` or `~` ranges; `.npmrc` sets `save-exact=true`, so `pnpm add` writes exact versions.

The agent runtime runs in Docker with the Linux session sandbox. Set `AGENT_RUNTIME_DEV_IMAGE` in `.env` to select the compatible runtime image. PostgreSQL and the runtime's configured callback endpoints must be reachable from Docker.

The Node service reads `.env` at the repository root (process environment variables take priority) and writes runtime data under `data/`. Ontology Manager requests go through the gateway to the data engine. The Java data engine and PostgreSQL are prepared separately when using `pnpm dev` alone.

## Local development (Java data engine)

Instance graph browsing queries PostgreSQL on demand. Startup does not scan business tables or build an in-memory instance graph. Overview counts instances per `inStarChart` object type, then reads at most 500 records in total, allocated proportionally using largest remainders (ties use class name order). If the total is at most 500, all records are shown; very small classes may receive no overview nodes and remain searchable. Overview reads at most 2,000 connections between sampled records; search returns up to 50 matches, and neighborhood expansion returns 100 connections per page. Queries are read-only, have a 10-second statement timeout, and share a four-request concurrency limit. Overview refresh recounts instances and caches those counts for the statistics endpoint for 60 seconds; full connection counts and connectivity statistics are not calculated during browsing.

From the repository root, `node apps/data-engine/dev.mjs [extra Maven arguments]` runs the Maven wrapper (`./mvnw` on POSIX, `.\mvnw.cmd` on Windows) in the foreground from the reactor root with `-B -ntp -DskipTests -pl apps/data-engine -am spring-boot:run`, running the current working-tree source without `mvn install`. Extra arguments are passed through to Maven unchanged (for example `-o`).

- The JVM prepares `apps/data-engine/.dev` before Spring starts (`conf`, `skills`, `logs`, `python`; the JVM working directory, with `conf` first on the classpath) from the build entry's resources and language. Sync rules match the container's: same-name files are overwritten, new ones are added, extra ones are kept, and `application.yml` is copied only when missing.
- Prepare `.env` from `.env.example` at the repository root; Node and Java share it. Process environment variables take priority. A missing file is reported before Maven starts.
- This entry point starts only the JVM; PostgreSQL must be ready separately. External MCP servers are configured in the agent runtime.
- Foreground signals follow the same rules as the full-stack entry: on Unix, `SIGINT`/`SIGTERM` are forwarded to the Maven wrapper; on Windows, Node waits for child processes in the same console to settle.

## Unified full-stack development entry point

From the repository root, `pnpm dev:up` / `pnpm dev:down` / `pnpm dev:status` / `pnpm dev:logs` manage the full local stack in the order PostgreSQL → Java ready → agent runtime and foreground Node processes. Java logs are appended to `apps/data-engine/.dev/logs/dev-backend.log`. The orchestration uses only Node and built-in system tools.

- `dev:up`: checks ports, `.env`, and `dev/postgres.compose.yml`, then starts Compose. Only the Node/Vite processes run in the foreground (with `PORT=3000`), and `Ctrl-C` stops only this group; when PG/Java are already up for this checkout they are reused, and when a port is occupied by another process `dev:up` reports the error and exits without stopping other processes.
- `dev:down`: identifies and stops the frontend, the Java entry point, and any leftover Maven/RAGMain processes belonging to this checkout, re-confirming each PID's start identity before stopping; finally runs `docker compose down` without `-v`, preserving volumes.
- `dev:status` reports this checkout's process ownership and external port usage, and `dev:logs` follows `dev-backend.log`.

Checkout identity: the Compose project name and volume names are derived from the product root's realpath (`<basename>-dev-<hash8>`), and services and volumes carry the `dev.stack.root` and `dev.stack.product` labels; different worktrees use different projects and volumes even with the same basename. After moving a directory, old volumes can be inspected with `docker volume ls --filter label=dev.stack.product=<name>`; existing volumes are not migrated or deleted automatically, and the database initialization script (`deploy/initdb.sh`) runs only on the first initialization of an empty volume.

Ports: Node (`3000`) and the unified web app (`5173`) are fixed; PostgreSQL uses `POSTGRES_PORT` (default `5432`), and Java uses `SERVER_PORT` from `.env` (default `18087`). The browser entry for `pnpm dev:up` is `http://localhost:8080/`; the Ontology Manager is at `/#/ontology`. `PUBLIC_BASE_PATH` prefixes pages and APIs together. Docker runs the pinned Nginx base with the shared route template; no product image needs to be built for local dev.
