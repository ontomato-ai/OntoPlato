# AGENTS

This repository is the unified OntoPlato monorepo.

> **Before any non-trivial change**: register the task in the requirement ledger, and close the
> record out (status, progress, note) when the work lands. Details in
> [Requirement Ledger](#requirement-ledger-task-bookkeeping).

## Directory Layout

| Directory / File | Role |
| --- | --- |
| `apps/` | Final application entrypoints: `workbench`, `data-engine`, `agent-runtime`, `gateway`, `praxis`. |
| `packages/` | Shared TypeScript, Vue, and Java packages (`workbench-server`, `agent-runtime`, `data-engine-core`, `data-adapters/*`, `apps-sdk`, `contracts`, `platform-auth`, `skill-scripts`, UI packages, etc.). |
| `applications/` | Built-in application sources (`data-agent`, `data-governance`). An application may ship its own interface source in `applications/<id>/ui/`; that directory is the single source for its UI and is built from here, never from another repository. |
| `services/` | Reused external runtimes that are not platform capabilities (currently `sync-engine`: frozen release plan in, batches/tasks/receipts out, internal network only). Every service needs `README.md` and an entry in `services/README.md`; `packages/` must never import them. |
| `skills/` | Unified bilingual built-in Agent Skills (`skills/zh/` and `skills/en/`). |
| `deploy/` | Public Docker Compose orchestration, `.env.example`, `initdb.sh`, `prepare-env.py`, `runtime_policy.py`, and plugin examples. |
| `docker/` & `dev/` | Container build Dockerfiles (`workbench`, `data-engine`, `gateway`) and local development Compose files (`postgres`, `gateway`). |
| `docs/` | Public documentation, the single source for operators, developers, and AI agents: `docs/zh/` and `docs/en/` (kept in step), `docs/assets/` (diagrams), and `docs/design/` (product UI and agent-interaction design standards for contributors). |
| `Makefile` | Root image build Makefile (`build`, `workbench`, `data-engine`, `agent-runtime`, `gateway`, `praxis`). |
| `.github/` & `scripts/` | Public GitHub Actions workflows, Maven CI settings, GHCR image build/smoke/publish script (`scripts/registry.sh`), dev/build tooling, script/workflow tests, and the requirement ledger skill (`scripts/feishu-requirement-ledger/`). |
| `CONTRIBUTING.md` & `SECURITY.md` | Contribution guidelines (including test writing rules and contributor license terms) and private security disclosure policy. |

### Frontend & Product-Layer Package Architecture

Frontend and product-layer packages follow a strict unidirectional dependency hierarchy enforced by `no-restricted-imports` rules in root [`eslint.config.js`](eslint.config.js) (verified by `scripts/eslint-layer-guards.node-test.mjs`):

| Layer | Packages | Responsibility |
| --- | --- | --- |
| **Layer 0** | `contracts`, `design-tokens`, `markdown`, `service-logging`, `model-directory` | Pure contracts, design tokens, Markdown parser wrapper, logging, and model directory; no upward dependencies. |
| **Layer 1A** | `platform-auth`, `platform-core` | Frontend runtime core: authentication state, HTTP client (`nodeApiRequest`/`ApiRequestError`), i18n and base locales, theme, time formatting, and `assistant-host` client. |
| **Layer 1B** | `foundation-ui`, `agent-shell-ui` | Pure reusable UI components and the shared agent conversation shell; zero host/router/store dependencies. |
| **Layer 2A** | `panel-runtime` | Single product-layer panel host and direct rendering core (`PanelHost.vue`, definition cache, live reads, preview, static assets, local drafts); routing and navigation are injected via ports. |
| **Layer 2B** | `apps-sdk` | Official SDK UI component catalogue and versioned SDK release build (`dist/apps-sdk`); depends downward on Layer 0–2A only, never on Layer 3–4 or `workbench-server`. |
| **Layer 3** | `platform-shell`, `platform-web` | Thin platform shell (rail, account area, page header/tabs) and platform assembly (startup, route guards, conversation shell, and native fallback page assembly). |
| **Layer 4A** | `builtin-panels` | All built-in product panel definitions grouped by domain (`ontology/`, `governance/`, `settings/`, `ops/`, `workspace/`, `agents/`, `schedules/`); scripts import only `vue` and public `@ontomato/sdk/*` contracts. |
| **Layer 4B** | `platform-admin`, `apps/workbench/web` | Retained domainless ops/login native pages (`SuperAdminConsole`, `SystemMonitorPage`, login/callback, site appearance) and the unified browser entrypoint (including `episteme`). |

Server packages (`workbench-server`, `agent-runtime`) depend only on Layer 0 shared packages and never import frontend packages.

## Engineering Conventions

- Write commit messages (`type: description`) and new or changed source-code comments in English.
- Branch and image channels: `develop` is the daily development branch (pushes publish `:dev`); `release/<major>.<minor>` carries RC stabilization and same-minor patch fixes via PRs (merge every fix back to `develop` via a merge commit, never squashed; `v<major>.<minor>.<patch>-rc.<N>` tags on `release/*` publish `<version>` and `:rc` without updating `:latest` or `main`); `main` holds formal releases only (no direct changes or PRs; fast-forward from `release/<major>.<minor>` and tag `v<major>.<minor>.<patch>` to publish `<version>` and `:latest`).
- Follow the testing principles in [`CONTRIBUTING.md`](CONTRIBUTING.md#tests); do not run unfiltered database/model Java tests locally.
- Repository layout and admission rules for fused content: [`docs/architecture/2026-12-08-repository-layout-and-admission-rules.md`](docs/architecture/2026-12-08-repository-layout-and-admission-rules.md). `scripts/repo-layout.node-test.mjs` enforces it as part of `pnpm test:scripts`: new top-level directories, undocumented services, generated artifacts and private addresses fail the check.
- Spring's Jackson converter binds nested JSON request objects/arrays as `Map` and `List` (never fastjson `JSONObject`/`JSONArray`); HTTP boundary tests must exercise the real message converter.

- After changing service code in a container deployment, rebuild the affected Docker images, recreate the local services with those images, and verify their UI/API behavior before reporting completion. In native development mode, rebuild and restart the affected native service through its development entrypoint; retain frontend hot reload for changes it can apply. Source changes or a successful build alone do not satisfy local deployment verification.

### Synchronize the local environment after every code update

- Before a pull, merge, rebase, or checkout update, record the starting revision and preserve unrelated working-tree changes. After the update, inspect the changed paths and the existing uncommitted service inputs before choosing which running services to reuse.
- Check the running implementation, not just the checkout. A listening port, a healthy process, or `GET /api/health` returning 200 does not prove that the process loaded the current code. `pnpm dev:up` may reuse an already running Java process; do not treat that reuse as version verification.
- Java source, Maven configuration, resources, generated product catalogs, authorization definitions, or migration changes require recompilation and a Java restart. Use the native Java development entrypoint for a native setup and wait for startup migrations to finish. Confirm that the running process started after the relevant build. Do not leave an older JVM behind a newer Workbench.
- For Node services, confirm that the development watcher actually restarted after affected changes; restart explicitly when dependencies, environment, or startup-generated resources changed. Synchronize dependencies when lockfiles or package manifests changed. Frontend-only styles and components normally use Vite hot reload. Rebuild runtime or other container images only when their inputs changed; do not rebuild unaffected services.
- Verify with the current signed-in identity after synchronization: check the affected business APIs and representative pages, including Personal workspace, Agent platform, and Ontology Manager when shared contracts or authorization changed. Check panel loading and authenticated read requests, not only public health endpoints. Investigate unexpected 401/403 responses instead of changing roles, granting broader access, or disabling authorization to make the check pass.
- Report a code update as complete only after the running services and required migrations match the updated working tree and the affected UI/API checks pass. If any check remains unresolved, state the concrete failure. Preserve local data and unrelated edits throughout synchronization.

## Public Repository Hygiene

This repository is public; every commit, pull request, and release artifact is visible externally. Never commit or introduce any of the following into code, tests, fixtures, docs, or workflow files:

- **Internal network addresses**: private/RFC1918 LAN IPs or internal hosts (use RFC 5737 / RFC 2606 placeholders such as `192.0.2.x`, `127.0.0.1`, or `*.example.com` in examples and tests).
- **Internal domains, emails, and private infrastructure**: internal GitLab, private registries, company email domains, or private file-share/NAS URLs.
- **Credentials and secrets**: real passwords, API tokens, private keys, certificates, `.env` secrets, or internal secret paths.
- **Customer names and customer-specific assets**: customer identifiers, proprietary/closed-source plugin bundles, or deployment-specific overrides.
- **Misstated self-licensing**: the entire repository is governed by the modified Apache License 2.0 in root [`LICENSE`](LICENSE) (OCI `LicenseRef-OntoPlato`). Do not add standalone `LICENSE` files, pure Apache 2.0 badges, plain Apache 2.0 package/POM license fields, or prose claiming OntoPlato itself is under standard Apache 2.0; keep third-party license notices in root [`NOTICE`](NOTICE).

## Requirement Ledger (task bookkeeping)

Every non-trivial change is one record in the team requirement ledger (Feishu Bitable, operated
through the skill in [`scripts/feishu-requirement-ledger/`](scripts/feishu-requirement-ledger/SKILL.md)).
The ledger — not a scratch list — is the single source of truth for what is in flight, who owns it,
and how far it got. Run it from the repository root as `pnpm ledger --action …`; the first run on a
machine is `pnpm ledger --action setup` followed by `--action init --url "<ledger link>"` (see the
skill's README).

1. **Before starting**, register the task (`--action add`): a verb-object title, the `模块`, a
   description of "current problem → target → done criteria", priority and owner. Search first
   (`--action list --query ...`, duplicate candidates in the add response) and update the existing
   record instead of adding a duplicate.
2. **Then break it into tasks** (`--action task --op add --req R-...`): one task per independently
   verifiable change, each with a `类型` (前端 / 后端 / 数据 / 算法模型 / 测试 / 部署运维 / 文档),
   owner and due date. Split frontend and backend separately; do not start coding before the
   requirement has at least one task.
3. **After finishing**, close the tasks first (`--action task --op update --id T-...`) and then the
   requirement (`--action update`): real `状态` and `进度` (the requirement percentage follows its
   tasks), and a `备注` with what changed, what was verified, what remains, and the commit/PR or
   files touched. A task is not done until its record says so.
4. **Never** hand-write or invent `需求ID` / `任务ID` (Feishu auto-numbers them, read-only), never
   delete records, and never rewrite history: correct a record by updating fields.
5. The requirement view stays grouped by `模块` and the task views stay grouped by `状态` /
   `所属需求` (`--action view`, `--action task-init`); `doctor` checks both tables, the two-way link
   and the requirement grouping.
6. Ledger coordinates live in the skill's local `config.json`, which is git-ignored and never
   committed; each machine signs in with its own Feishu identity.

## Common Local Commands

- Workspace checks (from repository root): `pnpm install --frozen-lockfile && pnpm lint && pnpm typecheck && pnpm test && pnpm test:scripts`
- Skill build & parity check: `pnpm build:skills && pnpm check:skills`
- Java compilation (data-engine reactor): `./mvnw -B -ntp -pl apps/data-engine -am -DskipTests package`
- Container image builds: `make build` (or individual targets such as `make workbench`, `make data-engine`, `make agent-runtime`, `make gateway`, `make praxis`)
