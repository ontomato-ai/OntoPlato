# AGENTS

This repository is the unified OntoPlato monorepo.

## Directory Layout

| Directory / File | Role |
| --- | --- |
| `ontomato/` | Ontomato core engine: `workbench-server`, `agent-runtime`, `data-engine-core`, `gateway`, open data adapters, Apps SDK, and core UI packages. |
| `platform/` | OntoPlato platform distribution layer: multi-domain identity & RBAC/ABAC governance, Praxis workflow engine, brand tokens, extended adapters (`db2`, `dm`, `m3`, `oracle`), agent skills, and final app entrypoints (`apps/workbench`, `apps/data-engine`). References the sibling core via `../ontomato`. |
| `deploy/` | Public Docker Compose orchestration, `.env.example`, `initdb.sql`, `prepare-env.py`, `runtime_policy.py`, and plugin examples. |
| `docs/` | Bilingual documentation for operators, developers, and AI agents. |
| `Makefile` | Thin root forwarding Makefile delegating image build targets (`build`, `workbench`, `data-engine`, `agent-runtime`, `gateway`, `praxis`) to `platform/`. |
| `.github/` & `scripts/` | Public GitHub Actions workflows, GHCR image build/smoke/publish script (`scripts/registry.sh`), and workflow safety tests. |
| `CONTRIBUTING.md` & `SECURITY.md` | Contribution guidelines (including test writing rules and contributor license terms) and private security disclosure policy. |

## Engineering Conventions

- Write commit messages (`type: description`) and new or changed source-code comments in English.
- Follow the testing principles in [`CONTRIBUTING.md`](CONTRIBUTING.md#tests); do not run unfiltered database/model Java tests locally.
- Spring's Jackson converter binds nested JSON request objects/arrays as `Map` and `List` (never fastjson `JSONObject`/`JSONArray`); HTTP boundary tests must exercise the real message converter.

## Common Local Commands

- Platform workspace checks: `cd platform && pnpm install --frozen-lockfile && pnpm typecheck && pnpm test && pnpm test:scripts`
- Core workspace checks: `cd ontomato && pnpm install --frozen-lockfile && pnpm test:scripts`
- Java compilation (all 19 modules): `cd platform && ../ontomato/mvnw -B -ntp -pl apps/data-engine -am -DskipTests package`
- Container image builds: `make build` (from repository root) or `make -C platform <target>`
