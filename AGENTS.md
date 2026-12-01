# AGENTS

This repository is the unified OntoPlato monorepo.

## Directory Layout

| Directory / File | Role |
| --- | --- |
| `ontomato/` | Ontomato core engine (Apache 2.0): `workbench-server`, `agent-runtime`, `data-engine-core`, `gateway`, open data adapters, Apps SDK, and core UI packages. |
| `platform/` | OntoPlato platform distribution layer: multi-domain identity & RBAC/ABAC governance, unified identity plugins (`plugins/identity-plugin-ldap`), Praxis workflow engine, brand tokens, extended adapters (`db2`, `dm`, `m3`, `oracle`), agent skills, and final app entrypoints (`apps/workbench`, `apps/data-engine`). References the sibling core via `../ontomato`. |
| `deploy/` | Public Docker Compose orchestration, `.env.example`, `initdb.sql`, `prepare-env.py`, `runtime_policy.py`, and plugin examples. |
| `docs/` | Bilingual documentation for operators, developers, and AI agents. |
| `Makefile` | Thin root forwarding Makefile delegating image build targets (`build`, `workbench`, `data-engine`, `agent-runtime`, `gateway`, `praxis`, `identity-plugin-ldap`) to `platform/`. |
| `.github/` & `scripts/` | Public GitHub Actions workflows, GHCR image build/smoke/publish script (`scripts/registry.sh`), and workflow safety tests. |

## Common Local Commands

- Platform workspace checks: `cd platform && pnpm install --frozen-lockfile && pnpm typecheck && pnpm test && pnpm test:scripts`
- Core workspace checks: `cd ontomato && pnpm install --frozen-lockfile && pnpm test:scripts`
- Java compilation (all 19 modules): `cd platform && ../ontomato/mvnw -B -ntp -pl apps/data-engine -am -DskipTests package`
- Container image builds: `make build` (from repository root) or `make -C platform <target>`
