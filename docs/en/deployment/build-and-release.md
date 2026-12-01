# Build and release

Read this page to build locally from source, confirm how the two repositories are paired, or find public container images.

## Pairing the source trees

OntoPlato depends on the source of the public Ontomato repository in an adjacent directory. When checking out the code, place the two repositories under the same parent directory so that OntoPlato can reach the public repository through `../ontomato`.

To keep frontend and backend contracts and skill versions consistent, switch `../ontomato` to the commit specified by the current branch's [public source pin](../../../scripts/ci-public-pin) before building. For the shared foundation's directory structure and local build tools, see the [Ontomato development documentation](https://github.com/ontomato-ai/Ontomato/blob/develop/docs/development.md).

If you do not need to compile the source yourself and only want to pull pre-built images to start the services, see [Install](install.md) instead.

## Public container images

OntoPlato's pre-built multi-architecture (`amd64`, `arm64`) container images are all published to GitHub Container Registry (`ghcr.io/ontomato-ai`):

| Service | Image | Description |
| --- | --- | --- |
| Workbench application (`data-agent`) | `ghcr.io/ontomato-ai/ontoplato-workbench` | Unified frontend and workbench Node service |
| Ontology service / data engine (`datarag`) | `ghcr.io/ontomato-ai/ontoplato-data-engine` | Semantic model, data query, identity, and permission services |
| Agent runtime (`agent-runtime`) | `ghcr.io/ontomato-ai/ontoplato-agent-runtime` | Runtime for model calls and sandboxed tool execution |
| Gateway (`gateway`) | `ghcr.io/ontomato-ai/ontoplato-gateway` | The single external HTTP entry point for the entire deployment |
| Workflow execution plane (`praxis`, optional) | `ghcr.io/ontomato-ai/ontoplato-praxis` | Used when `COMPOSE_PROFILES=praxis` is enabled |
| Standard LDAP plugin (`identity-plugin-ldap`, optional) | `ghcr.io/ontomato-ai/ontoplato-identity-plugin-ldap` | Used when `COMPOSE_PROFILES=identity-plugin-ldap` is enabled (no pre-built image is published in the preview release yet; build locally with `make identity-plugin-ldap`) |

`IMAGE_REGISTRY` (default `ghcr.io/ontomato-ai`) applies only to these six OntoPlato application images. PostgreSQL (`pgvector/pgvector:pg18`) and optional Watchtower (`nickfedor/watchtower:1.23.1`) use upstream official images by default; if pulling them directly is slow or blocked on your network, configure a Docker registry mirror or override `POSTGRES_IMAGE` and `WATCHTOWER_IMAGE` in `.env`.

To build a single image or the whole set from source locally, run the corresponding image build target from the `Makefile` in the OntoPlato root directory (for example `make build ARCH=amd64`, or a single-service target such as `workbench`, `data-engine`, `agent-runtime`, `gateway`, `praxis`, or `identity-plugin-ldap`).

<!-- Draft: add the workflow file links and release tag conventions once the public GitHub Actions build and release workflows land. -->
