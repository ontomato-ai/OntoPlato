# AGENTS

This repository is the unified OntoPlato monorepo.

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
| `.github/` & `scripts/` | Public GitHub Actions workflows, Maven CI settings, GHCR image build/smoke/publish script (`scripts/registry.sh`), dev/build tooling, and script/workflow tests. |
| `CONTRIBUTING.md` & `SECURITY.md` | Contribution guidelines (including test writing rules and contributor license terms) and private security disclosure policy. |

## Engineering Conventions

- Write commit messages (`type: description`) and new or changed source-code comments in English.
- Branch and image channels: `develop` is the daily development branch (pushes publish `:dev`); `release/<major>.<minor>` carries RC stabilization and same-minor patch fixes via PRs (merge every fix back to `develop` via a merge commit, never squashed; `v<major>.<minor>.<patch>-rc.<N>` tags on `release/*` publish `<version>` and `:rc` without updating `:latest` or `main`); `main` holds formal releases only (no direct changes or PRs; fast-forward from `release/<major>.<minor>` and tag `v<major>.<minor>.<patch>` to publish `<version>` and `:latest`).
- Follow the testing principles in [`CONTRIBUTING.md`](CONTRIBUTING.md#tests); do not run unfiltered database/model Java tests locally.
- Repository layout and admission rules for fused content: [`docs/architecture/2026-12-08-repository-layout-and-admission-rules.md`](docs/architecture/2026-12-08-repository-layout-and-admission-rules.md). `scripts/repo-layout.node-test.mjs` enforces it as part of `pnpm test:scripts`: new top-level directories, undocumented services, generated artifacts and private addresses fail the check.
- Spring's Jackson converter binds nested JSON request objects/arrays as `Map` and `List` (never fastjson `JSONObject`/`JSONArray`); HTTP boundary tests must exercise the real message converter.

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
