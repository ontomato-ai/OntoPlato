# AGENTS

This repository is the unified OntoPlato monorepo.

## Directory Layout

| Directory / File | Role |
| --- | --- |
| `ontomato/` | Ontomato core engine: `workbench-server`, `agent-runtime`, `data-engine-core`, `gateway`, open data adapters, Apps SDK, and core UI packages. |
| `platform/` | OntoPlato platform distribution layer: multi-domain identity & RBAC/ABAC governance, Praxis workflow engine, brand tokens, extended adapter (`m3`), agent skills, and final app entrypoints (`apps/workbench`, `apps/data-engine`). References the sibling core via `../ontomato`. |
| `deploy/` | Public Docker Compose orchestration, `.env.example`, `initdb.sql`, `prepare-env.py`, `runtime_policy.py`, and plugin examples. |
| `docs/` | Bilingual documentation for operators, developers, and AI agents. |
| `Makefile` | Thin root forwarding Makefile delegating image build targets (`build`, `workbench`, `data-engine`, `agent-runtime`, `gateway`, `praxis`) to `platform/`. |
| `.github/` & `scripts/` | Public GitHub Actions workflows, GHCR image build/smoke/publish script (`scripts/registry.sh`), and workflow safety tests. |
| `CONTRIBUTING.md` & `SECURITY.md` | Contribution guidelines (including test writing rules and contributor license terms) and private security disclosure policy. |

## Engineering Conventions

- Write commit messages (`type: description`) and new or changed source-code comments in English.
- Follow the testing principles in [`CONTRIBUTING.md`](CONTRIBUTING.md#tests); do not run unfiltered database/model Java tests locally.
- Spring's Jackson converter binds nested JSON request objects/arrays as `Map` and `List` (never fastjson `JSONObject`/`JSONArray`); HTTP boundary tests must exercise the real message converter.

## Public Repository Hygiene

This repository is public; every commit, pull request, and release artifact is visible externally. Never commit or introduce any of the following into code, tests, fixtures, docs, or workflow files:

- **Internal network addresses**: private/RFC1918 LAN IPs or internal hosts (use RFC 5737 / RFC 2606 placeholders such as `192.0.2.x`, `127.0.0.1`, or `*.example.com` in examples and tests).
- **Internal domains, emails, and private infrastructure**: internal GitLab, private registries, company email domains, or private file-share/NAS URLs.
- **Credentials and secrets**: real passwords, API tokens, private keys, certificates, `.env` secrets, or internal secret paths.
- **Customer names and customer-specific assets**: customer identifiers, proprietary/closed-source plugin bundles, or deployment-specific overrides.
- **Misstated self-licensing**: the entire repository is governed by the modified Apache License 2.0 in root [`LICENSE`](LICENSE) (OCI `LicenseRef-OntoPlato`). Do not add standalone `LICENSE` files, pure Apache 2.0 badges, plain Apache 2.0 package/POM license fields, or prose claiming OntoPlato itself is under standard Apache 2.0; keep third-party license notices in root [`NOTICE`](NOTICE).

## Common Local Commands

- Platform workspace checks: `cd platform && pnpm install --frozen-lockfile && pnpm typecheck && pnpm test && pnpm test:scripts`
- Core workspace checks: `cd ontomato && pnpm install --frozen-lockfile && pnpm test:scripts`
- Java compilation (data-engine reactor): `cd platform && ../ontomato/mvnw -B -ntp -pl apps/data-engine -am -DskipTests package`
- Container image builds: `make build` (from repository root) or `make -C platform <target>`
