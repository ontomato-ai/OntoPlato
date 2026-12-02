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

`IMAGE_REGISTRY` (default `ghcr.io/ontomato-ai`) applies only to these five OntoPlato application images. PostgreSQL (`pgvector/pgvector:pg18`) and optional Watchtower (`nickfedor/watchtower:1.23.1`) use upstream official images by default; if pulling them directly is slow or blocked on your network, configure a Docker registry mirror or override `POSTGRES_IMAGE` and `WATCHTOWER_IMAGE` in `.env`. OntoPlato supports integrating external identity plugins over its HTTP contract (see [Identity plugin HTTP contract](../identity-plugins/contract-v1.md)); official identity plugins are not bundled with the open-source distribution at this time.

To build a single image or the whole set from source locally, run the corresponding image build target from the `Makefile` in the OntoPlato root directory (for example `make build ARCH=amd64`, or a single-service target such as `workbench`, `data-engine`, `agent-runtime`, `gateway`, or `praxis`).

<!-- Draft: add the workflow file links and release tag conventions once the public GitHub Actions build and release workflows land. -->
