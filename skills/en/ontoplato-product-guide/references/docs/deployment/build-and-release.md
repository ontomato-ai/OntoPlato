# Build and release

Read this page to understand the monorepo source layout, build locally from source, or find public container images.

## Repository source layout

OntoPlato is organized by function at the single repository root: final application entry points (`apps/`), shared TypeScript/Vue/Java packages (`packages/`), built-in application sources (`applications/`), bilingual built-in skills (`skills/`; see `skills/README.md` for the full catalog), and public deployment orchestration (`deploy/`). Clone this single repository to run the unified pnpm workspace and Maven build directly from the repository root without checking out a separate core repository or maintaining cross-repo pins.

For local development tooling and full-stack startup, see [Local development and builds](development.md).

If you do not need to compile source code yourself and only want to pull pre-built images to start services, see [Install OntoPlato](install.md) instead.

## Public container images

OntoPlato's pre-built multi-architecture (`amd64`, `arm64`) container images are published on GitHub Container Registry (`ghcr.io/ontomato-ai`):

| Service | Image | Description |
| --- | --- | --- |
| Workbench application (`workbench`) | `ghcr.io/ontomato-ai/ontoplato-workbench` | Unified frontend and workbench Node service |
| Ontology service / data engine (`data-engine`) | `ghcr.io/ontomato-ai/ontoplato-data-engine` | Semantic model, data query, identity, and permission services |
| Agent runtime (`agent-runtime`) | `ghcr.io/ontomato-ai/ontoplato-agent-runtime` | Runtime for model calls and sandboxed tool execution |
| Gateway (`gateway`) | `ghcr.io/ontomato-ai/ontoplato-gateway` | Sole external HTTP entry point for the entire deployment |
| Workflow execution plane (`praxis`, optional) | `ghcr.io/ontomato-ai/ontoplato-praxis` | Used when `COMPOSE_PROFILES=praxis` is enabled |
| Data Governance backend (`data-gov-api`, optional) | `ghcr.io/ontomato-ai/ontoplato-data-gov-api` | Used with `deploy/docker-compose.datagov.yml`; contains the Metron backend, workers, and governance/sync frontend assets |
| Data sync engine (`sync-engine`, optional) | `ghcr.io/ontomato-ai/ontoplato-sync-engine` | Used with the governance overlay; provides the sync API, sync worker, and DAG source runtime |
| Data sync DAG worker (`data-gov-dag`, optional) | `ghcr.io/ontomato-ai/ontoplato-data-gov-dag` | Used with the governance overlay; built from the same `sync-engine` source with Node 24 and JDK 21, and updated by Watchtower with the `rc`/version tags |

`IMAGE_REGISTRY` (default `ghcr.io/ontomato-ai`) controls every OntoPlato application image above; deployments without the governance overlay pull only the five core images, while enabling it adds `ontoplato-data-gov-api`, `ontoplato-sync-engine`, and `ontoplato-data-gov-dag`. PostgreSQL (`pgvector/pgvector:pg18`) and optional Watchtower (`nickfedor/watchtower:1.23.1`) use upstream official images directly by default; if direct pulls are slow or blocked on your network, configure a Docker registry mirror or override `POSTGRES_IMAGE` and `WATCHTOWER_IMAGE` in `.env`. External plugins do not ship as standalone containers: external identity plugins and external data adapters are Java SPI JAR packages in the deployment directory (the `ontoplato-data-engine` image labels `io.ontomato.identity-api-version` and `io.ontomato.adapter-api-version` declare the expected plugin API versions), while official external execution engine adapters (such as the dual-architecture `amd64`/`arm64` `ontoplato:execution-engine-adapter:opencode`, moved out of the default `agent-runtime` image) are distributed as market packages managed inside `agent-runtime`'s persistent volume (site-provided proprietary engines such as Claude Code still follow [Mount site-provided execution engines](configuration.md#site-provided-execution-engines)). All official external plugins—data adapters (Dameng `dm`, DB2 `db2`, Oracle `oracle`, each bundling its matching vendor JDBC driver), identity plugins (standard LDAP `standard-ldap`, WeCom self-built app `wecom`, each bundling an `identity-plugins.example.yaml` placeholder template), and the execution engine adapter (`opencode`)—are published under official publisher `ontoplato` in the public plugin market for online or offline-package installation in **Super Admin Console → Market**, without requiring ordinary installers to compile them from source. The public plugin repository [`ontomato-ai/ontoplato-plugins`](https://github.com/ontomato-ai/ontoplato-plugins) remains the official plugin source repository and reference for custom plugin builds; see [Identity plugin development and installation](../identity-plugins/development-and-install.md) and [Data adapter plugins](../capabilities/data-adapter-plugins.md).

To build a single image or the complete set locally from source, run the corresponding target in `Makefile` from the OntoPlato root directory (for example `make build ARCH=amd64`, or single-service targets `workbench`, `data-engine`, `agent-runtime`, `gateway`, `praxis`, `data-gov-api`, `sync-engine`, `data-gov-dag`).

## Branch model and installable image channels

The public workflows are `.github/workflows/pr-checks.yml` and `.github/workflows/images.yml`. Build and publish commands live in `scripts/registry.sh`. Each build produces immutable build tags. Rehearsals on `ci/**` branches publish only build tags containing `-ci`.

| Trigger | Installable image tags / channels | CI guards and release notes |
| --- | --- | --- |
| Push to `develop` | `dev` (moving) | Regular PRs merge into `develop`; builds `linux/amd64` only and publishes as soon as the build, license checks, and smoke tests pass (post-merge checks run independently in `.github/workflows/pr-checks.yml`), and automatic builds can be paused via repository variable `IMAGES_AUTO_BUILD=false`. |
| Push `v<major>.<minor>.<patch>-rc.<N>` tag | `<version>` (fixed), `rc` (moving) | CI guard verifies that the tagged commit is an ancestor of any `origin/release/*` branch (otherwise the workflow fails), builds and publishes multi-architecture (`linux/amd64`, `linux/arm64`) images, without touching `latest` or `main`. Release policy requires fixes merged into `release/*` to merge back into `develop` via merge commits (no squash). |
| Push `v<major>.<minor>.<patch>` tag | `<version>` (fixed), `latest` (moving) | After accepting the highest-numbered RC for this version, fast-forward `main` from `release/<major>.<minor>`. The formal tag must point to the same commit as that RC on `origin/main`. CI verifies the full set of dual-architecture images and reuses the RC indexes by digest, preserving the build ID. A missing candidate or inconsistent build fails publication. |

Other `v*` tag shapes neither build nor publish images, and no `<major>.<minor>` moving tag is published. PRs targeting `develop`, `release/*`, or `main`—and pushes to `develop`—trigger `.github/workflows/pr-checks.yml` to run checks without publishing images.
