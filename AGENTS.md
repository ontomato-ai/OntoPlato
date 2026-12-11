# AGENTS

This repository is the unified OntoPlato monorepo.

## Directory Layout

| Directory / File | Role |
| --- | --- |
| `apps/` | Final application entrypoints: `workbench`, `data-engine`, `agent-runtime`, `gateway`, `praxis`. |
| `packages/` | Shared TypeScript, Vue, and Java packages: Java/backend (`data-engine-core`, `data-adapters/*`, `workbench-server`, `agent-runtime`, `skill-scripts`) plus the strictly layered frontend and product-layer packages below. |
| `applications/` | Built-in application sources (`data-agent`). |
| `skills/` | Unified bilingual built-in Agent Skills (`skills/zh/` and `skills/en/`). |
| `deploy/` | Public Docker Compose orchestration, `.env.example`, `initdb.sh`, `prepare-env.py`, `runtime_policy.py`, and plugin examples. |
| `docker/` & `dev/` | Container build Dockerfiles (`workbench`, `data-engine`, `gateway`) and local development Compose files (`postgres`, `gateway`). |
| `docs/` | Public documentation, the single source for operators, developers, and AI agents: `docs/zh/` and `docs/en/` (kept in step), `docs/assets/` (diagrams), and `docs/design/` (product UI and agent-interaction design standards for contributors). |
| `Makefile` | Root image build Makefile (`build`, `workbench`, `data-engine`, `agent-runtime`, `gateway`, `praxis`). |
| `.github/` & `scripts/` | Public GitHub Actions workflows, Maven CI settings, GHCR image build/smoke/publish script (`scripts/registry.sh`), dev/build tooling, and script/workflow tests. |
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
- Spring's Jackson converter binds nested JSON request objects/arrays as `Map` and `List` (never fastjson `JSONObject`/`JSONArray`); HTTP boundary tests must exercise the real message converter.

- After changing service code, rebuild the affected Docker images, recreate the local services with those images, and verify their UI/API behavior before reporting completion. Source changes or a successful image build alone do not satisfy local deployment verification.

## Public Repository Hygiene

This repository is public; every commit, pull request, and release artifact is visible externally. Never commit or introduce any of the following into code, tests, fixtures, docs, or workflow files:

- **Internal network addresses**: private/RFC1918 LAN IPs or internal hosts (use RFC 5737 / RFC 2606 placeholders such as `192.0.2.x`, `127.0.0.1`, or `*.example.com` in examples and tests).
- **Internal domains, emails, and private infrastructure**: internal GitLab, private registries, company email domains, or private file-share/NAS URLs.
- **Credentials and secrets**: real passwords, API tokens, private keys, certificates, `.env` secrets, or internal secret paths.
- **Customer names and customer-specific assets**: customer identifiers, proprietary/closed-source plugin bundles, or deployment-specific overrides.
- **Misstated self-licensing**: the entire repository is governed by the modified Apache License 2.0 in root [`LICENSE`](LICENSE) (OCI `LicenseRef-OntoPlato`). Do not add standalone `LICENSE` files, pure Apache 2.0 badges, plain Apache 2.0 package/POM license fields, or prose claiming OntoPlato itself is under standard Apache 2.0; keep third-party license notices in root [`NOTICE`](NOTICE).

## Common Local Commands

- Workspace checks (from repository root): `pnpm install --frozen-lockfile && pnpm lint && pnpm typecheck && pnpm test && pnpm test:scripts`
- Skill build & parity check: `pnpm build:skills && pnpm check:skills`
- Java compilation (data-engine reactor): `./mvnw -B -ntp -pl apps/data-engine -am -DskipTests package`
- Container image builds: `make build` (or individual targets such as `make workbench`, `make data-engine`, `make agent-runtime`, `make gateway`, `make praxis`)
