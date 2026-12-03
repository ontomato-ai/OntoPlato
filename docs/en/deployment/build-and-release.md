# Build and release

Read this page to understand the monorepo source layout, build locally from source, or find public container images.

## Repository source layout

OntoPlato is organized by function at the repository root: final applications ([`apps/`](../../../apps/)), shared TypeScript/Vue/Java packages ([`packages/`](../../../packages/)), built-in application sources ([`applications/`](../../../applications/)), all 20 bilingual built-in Agent Skills ([`skills/`](../../../skills/README.md)), and public Docker Compose orchestration ([`deploy/`](../../../deploy/)). Cloning this single repository provides the complete pnpm workspace and Maven reactor with no separate checkout or pin file required.

For local development tooling and full-stack setup, see [Local development](development.md).

If you do not need to compile the source yourself and only want to pull pre-built images to start the services, see [Install](install.md) instead.

## Public container images

OntoPlato's pre-built multi-architecture (`amd64`, `arm64`) container images are all published to GitHub Container Registry (`ghcr.io/ontomato-ai`):

| Service | Image | Description |
| --- | --- | --- |
| Workbench application (`workbench`) | `ghcr.io/ontomato-ai/ontoplato-workbench` | Unified frontend and workbench Node service |
| Ontology service / data engine (`data-engine`) | `ghcr.io/ontomato-ai/ontoplato-data-engine` | Semantic model, data query, identity, and permission services |
| Agent runtime (`agent-runtime`) | `ghcr.io/ontomato-ai/ontoplato-agent-runtime` | Runtime for model calls and sandboxed tool execution |
| Gateway (`gateway`) | `ghcr.io/ontomato-ai/ontoplato-gateway` | The single external HTTP entry point for the entire deployment |
| Workflow execution plane (`praxis`, optional) | `ghcr.io/ontomato-ai/ontoplato-praxis` | Used when `COMPOSE_PROFILES=praxis` is enabled |

`IMAGE_REGISTRY` (default `ghcr.io/ontomato-ai`) applies only to these five OntoPlato application images. PostgreSQL (`pgvector/pgvector:pg18`) and optional Watchtower (`nickfedor/watchtower:1.23.1`) use upstream official images by default; if pulling them directly is slow or blocked on your network, configure a Docker registry mirror or override `POSTGRES_IMAGE` and `WATCHTOWER_IMAGE` in `.env`. Both external identity plugins and external data adapter plugins are installed as Java SPI JARs in the deployment directory rather than shipped as separate containers: `ontoplato-data-engine` declares its expected plugin API versions in the `io.ontomato.identity-api-version` and `io.ontomato.adapter-api-version` image labels. Official external plugins such as standard LDAP are maintained in [`ontomato-ai/ontoplato-plugins`](https://github.com/ontomato-ai/ontoplato-plugins); see [Identity plugin development and installation](../identity-plugins/development-and-install.md) and [Data adapter plugins](../capabilities/data-adapter-plugins.md).

To build a single image or the whole set from source locally, run the corresponding image build target from the `Makefile` in the OntoPlato root directory (for example `make build ARCH=amd64`, or a single-service target such as `workbench`, `data-engine`, `agent-runtime`, `gateway`, or `praxis`).

## Release branches and image tags

Public CI workflows live in [`.github/workflows/pr-checks.yml`](../../../.github/workflows/pr-checks.yml) and [`.github/workflows/images.yml`](../../../.github/workflows/images.yml) (with image build, smoke-test, and publish steps in [`scripts/registry.sh`](../../../scripts/registry.sh)):

- **Formal releases (`main` + `v<major>.<minor>.<patch>` tags)**: `main` fast-forwards from `develop` only for formal releases. Pushing a stable semver tag (such as `v5.0.0`) publishes both `<version>` (`5.0.0`) and `latest`.
- **Prereleases (`v*` tags with a suffix)**: pushing a prerelease tag (such as `v5.1.0-rc.1`) publishes `<version>` (and an unnumbered alias such as `5.1.0-rc` for numbered prereleases) without advancing `main` or updating `latest`.
- **Daily development (`develop`)**: pushes to `develop` publish the moving `edge` tag once checks and full-stack smoke tests pass.
