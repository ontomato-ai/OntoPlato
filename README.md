# OntoPlato

OntoPlato is an open-source ontology platform distribution built on top of [Ontomato](https://github.com/ontomato-ai/Ontomato). It extends the Ontomato core with multi-domain identity and RBAC/ABAC governance, organizational data scopes, identity & roster plugins, enterprise data adapters, workflow execution (Praxis), and the OntoPlato workbench distribution.

## Documentation

Full bilingual documentation (oriented to both operators and AI agents) is maintained in [`docs/`](docs/README.md):

- [简体中文文档](docs/zh/README.md) — [快速开始](docs/zh/quickstart.md) · [系统架构](docs/zh/architecture.md) · [安装部署](docs/zh/deployment/install.md) · [配置参考](docs/zh/deployment/configuration.md) · [运维与升级](docs/zh/deployment/operations.md)
- [English Documentation](docs/en/README.md) — [Quick Start](docs/en/quickstart.md) · [Architecture](docs/en/architecture.md) · [Installation](docs/en/deployment/install.md) · [Configuration](docs/en/deployment/configuration.md) · [Operations & Upgrade](docs/en/deployment/operations.md)

## Repository Layout

OntoPlato consumes the sibling [`../ontomato`](https://github.com/ontomato-ai/Ontomato) repository directly without duplicating core source code. The paired Ontomato commit is pinned in `scripts/ci-public-pin`.

- `apps/` — Application assembly and entrypoints (`workbench`, `data-engine`)
- `applications/` — Built-in platform applications (`data-agent`)
- `packages/` — Platform identity, governance, identity plugin SDK, workbench extensions, brand tokens, Praxis execution engine, and additional data adapters (`db2`, `dm`, `m3`, `oracle`)
- `plugins/` & `examples/` — Standard LDAP identity plugin and CAS plugin reference example
- `agent-skills/` — Agent skill packages for modeling, querying, application building, permission management, and workflow operations
- `deploy/` — Docker Compose definitions, environment templates, database init SQL, and plugin examples (see [`deploy/README.md`](deploy/README.md))
- `docs/` — Platform capability, deployment, configuration, plugin, and interface documentation

## Local Build & Development

Place `OntoPlato` and `ontomato` side by side in the same parent directory (`../ontomato`):

```bash
pnpm install --frozen-lockfile
pnpm typecheck
pnpm test
```

Container images are published to GHCR under `ghcr.io/ontomato-ai/ontoplato-*` (configurable via `IMAGE_REGISTRY`). See [`docs/en/deployment/build-and-release.md`](docs/en/deployment/build-and-release.md) / [`docs/zh/deployment/build-and-release.md`](docs/zh/deployment/build-and-release.md) for build targets and deployment details.

## License

OntoPlato is licensed under a modified Apache License 2.0 — see [`LICENSE`](LICENSE) and [`NOTICE`](NOTICE) for full terms and conditions. The upstream [`ontomato-ai/Ontomato`](https://github.com/ontomato-ai/Ontomato) core repository remains licensed under the standard Apache License 2.0.
