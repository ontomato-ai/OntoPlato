# Install OntoPlato

Follow this page when you need to deploy a new instance with Docker Compose, complete the first sign-in, and set up the first business domain.

## Before you install

Confirm that the target server meets the following requirements:

- **CPU architecture**: `amd64` (`x86_64`) or `arm64` (`aarch64`). Run `uname -m` to confirm.
- **Runtime environment**: **Docker Engine 26+**, the **Docker Compose v2** plugin, **Python 3.8+**, and `openssl` are installed.
- **Image source**: OntoPlato application images are pulled from GitHub Container Registry (`ghcr.io/ontomato-ai`) by default; PostgreSQL (`pgvector/pgvector:pg18`) and optional Watchtower (`nickfedor/watchtower:1.23.1`) use upstream official images directly. The default orchestration includes five services: `gateway` (the single browser entry point), `workbench` (workbench application), `data-engine` (ontology service / data engine), `agent-runtime` (agent runtime), and `postgres` (database).
- **Host sandbox policy privileges (as needed)**: if the host has AppArmor or SELinux enabled, `prepare-env.py --sandbox-preflight` needs the corresponding tool (`apparmor_parser` or `semodule`) and administrator privileges to load the `agent-runtime` host policy.

<a name="deploy-with-docker-compose"></a>

## Deploy with Docker Compose

**1. Clone the repository at the target release tag and initialize `.env` with `0600` permissions** (so the Compose templates stay paired with the image version):

```bash
git clone --depth 1 --branch v5.0.0 https://github.com/ontomato-ai/OntoPlato.git
cd OntoPlato/deploy
install -m 600 .env.example .env
cat >> .env <<EOF
ARCH=$(uname -m | sed 's/x86_64/amd64/;s/aarch64/arm64/')
ONTOMATO_VERSION=5.0.0
POSTGRES_PASSWORD=$(openssl rand -hex 16)
ONTOMATO_MODEL_RUNTIME_TOKEN=$(openssl rand -hex 24)
EOF
```

**2. Edit `.env` and append the initial `superAdmin` password** (replace with your own strong password):

```dotenv
ONTOMATO_INITIAL_SUPER_ADMIN_PASSWORD=your-initial-super-admin-password
```

**3. Generate runtime and authentication secrets, pull images, run sandbox preflight, and start the full stack:**

```bash
python3 prepare-env.py .env
docker compose pull
python3 prepare-env.py .env --sandbox-preflight
docker compose up -d --wait
```

Required entries and command notes (for more configuration, see [Configure OntoPlato](configuration.md) and `deploy/.env.example` in this repository):

| Variable | Description |
| --- | --- |
| `ARCH` | Server CPU architecture, `amd64` (`x86_64`) or `arm64` (`aarch64`), automatically detected in Step 1 |
| `ONTOMATO_VERSION` | Image version to pull, which **must match the source tag checked out in Step 1** (for example `v5.0.0` with `5.0.0`). Do not set a moving channel (`dev`, `rc`, `latest`) inside a fixed source-tag directory; if you need to follow a moving channel, check out the branch or commit matching that channel's current build to get paired orchestration templates |
| `POSTGRES_PASSWORD` | Random PostgreSQL password; use only `A-Za-z0-9._-` characters (`openssl rand -hex 16` in Step 1 already satisfies this) |
| `ONTOMATO_MODEL_RUNTIME_TOKEN` | Encryption key for model API keys; generate an independent random value per deployment (such as `openssl rand -hex 24`) |
| `ONTOMATO_INITIAL_SUPER_ADMIN_PASSWORD` | Plaintext initial password set for `superAdmin` on the first start of an empty database (takes effect only during initial empty-database setup) |

- Step 1 creates `.env` with `install -m 600` before writing secrets so plaintext passwords are not exposed to other local users while being written. `python3 prepare-env.py .env` automatically generates missing internal service tokens, `PRAXIS_ADMIN_TOKEN`, `PRAXIS_SECRET_KEY`, `ONTOMATO_CASE_SIGNING_KEY`, `SA_TOKEN_JWT_SECRET`, and `ONTOMATO_AUTH_SALT`, preserves existing non-empty secrets, and keeps `.env` permissions at `0600`.
- `docker compose pull` pulls OntoPlato application images from `ghcr.io/ontomato-ai` by default (override `IMAGE_REGISTRY` in `.env` to use another registry for application images). PostgreSQL (`pgvector/pgvector:pg18`) and Watchtower (`nickfedor/watchtower:1.23.1`) are upstream official images; if direct pulls are slow or blocked on your network, configure a Docker registry mirror or override `POSTGRES_IMAGE` and `WATCHTOWER_IMAGE` in `.env`.
- `python3 prepare-env.py .env --sandbox-preflight` extracts `./sandbox-policy/` policy files (including `seccomp.json`) from the `agent-runtime` image and validates the host sandbox policy; it must run after pulling images and before the first `up`.
- To deploy multiple independent instances on the same machine, use separate deployment directories and set distinct `COMPOSE_PROJECT_NAME`, `PORT` (default `3000`), and `POSTGRES_PORT` (default `5432`, bound to `127.0.0.1` only) in each `.env`.
- If services fail to start, run `docker compose ps` and `docker compose logs --tail 100` in `deploy/` to inspect container status and logs; see [Operations](operations.md) for further troubleshooting and routine operations.

### Enable optional components as needed

When you need the following extension capabilities, enable the corresponding component or install external plugins through the market:

- **Workflow execution plane (`praxis`)**: set `COMPOSE_PROFILES=praxis` in `.env`, run `python3 prepare-env.py .env` to automatically populate required tokens (`PRAXIS_ADMIN_TOKEN`, `PRAXIS_SECRET_KEY`, `ONTOMATO_CASE_SIGNING_KEY`), review optional settings in `deploy/.env.example`, then rerun `docker compose pull` and `docker compose up -d`. A single table-driven instance serves all provisioned domains on the site.
- **External plugins (data adapters, identity plugins, and execution engine adapters)**:
  - **Running 5.0 instances (recommended formal pickup and install entry)**: sign in as `superAdmin` and open **Super Admin Console → Market** to browse the public market source (official publisher `ontoplato`, which publishes the Dameng `dm`, DB2 `db2`, and Oracle `oracle` data adapters with bundled vendor JDBC drivers; the standard LDAP `standard-ldap` and WeCom self-built app `wecom` identity plugins with bundled `identity-plugins.example.yaml` placeholder templates; and the dual-architecture `amd64`/`arm64` `opencode` execution engine adapter) and any site-configured private sources. Install online directly, or download an offline package / offline bundle ZIP for the target platform version first and upload it on an offline site via **Install from file**. After files are written to disk, restart the affected service as prompted: restart `data-engine` for data adapters; register identity plugins in `backend_data/identity-plugins.yaml` using the template, set credential variables in `.env`, and recreate `data-engine` (`docker compose up -d --force-recreate data-engine`); restart `agent-runtime` for execution engine adapters (managed in `agent-runtime`'s persistent volume). See [Apps and workbench](../capabilities/apps-and-workbench.md), [Data adapter plugins](../capabilities/data-adapter-plugins.md), and [Identity plugin development and installation](../identity-plugins/development-and-install.md).
  - **Pre-startup offline directory placement (for fresh offline deployments or cross-major offline migrations before startup)**: for Java plugins that must be ready before first startup, extract the corresponding original artifact ZIP downloaded from the market directly into `<deploy-dir>/backend_data/adapters/<plugin-name>/` (data adapters) or `<deploy-dir>/backend_data/identity-plugins/<plugin-id>/` (identity plugins), **preserving `ontoplato-market.json` and all JAR/driver files inside the package**; for identity plugins, configure `backend_data/identity-plugins.yaml` and `.env` as usual before starting or recreating `data-engine`. On startup, the service loads them automatically, and **Super Admin Console → Market** automatically recognizes them from `ontoplato-market.json` on disk without any extra adoption step. The public plugin repository [`ontomato-ai/ontoplato-plugins`](https://github.com/ontomato-ai/ontoplato-plugins) remains the official plugin source repository and reference for developing/building custom plugins; ordinary installations do not need to compile official plugins from source.
  - **Site-provided proprietary execution engines**: proprietary execution engines not bundled in images or distributed through the market (such as Claude Code) continue to be mounted at `/usr/local/lib/ontoplato-engines` via a Compose overlay as described in [Mount site-provided execution engines](configuration.md#site-provided-execution-engines).
- **Optional automatic updates (recommended for development/test environments only)**: see `deploy/docker-compose.autoupdate.yml` and [Update deployment](operations.md#update-the-deployment).

<a name="sign-in-as-the-initial-super-administrator"></a>

## First sign-in and the super administrator's permission boundary

When `docker compose up -d --wait` returns, the workbench and core services have passed readiness health checks and the gateway is up. Open `http://<your-server-ip-or-domain>:3000` in a browser (use the actual port and path prefix if you changed `PORT` or `PUBLIC_BASE_PATH`), and sign in with username `superAdmin` and the `ONTOMATO_INITIAL_SUPER_ADMIN_PASSWORD` set in `.env`.

- **The super administrator has no business domain**: after signing in, `superAdmin` enters only **Super Admin Console** (`#/super-admin`), which contains six entries: Domains, Accounts, Tab Appearance, Identity Plugins, Market, and System Monitoring. To configure models, connect data sources, build ontologies, or query business data, sign in with a domain administrator or domain member account with the appropriate permissions.
- **Change the initial password promptly**: open **Change My Password** in the top-right corner of the page. After changing it, sign in with the new password. `ONTOMATO_INITIAL_SUPER_ADMIN_PASSWORD` in `.env` takes effect only when `superAdmin` is created for the first time in an empty database; later restarts or updates continue using the existing account and credentials in the database. See [Configure the initial super administrator](configuration.md#configure-the-initial-super-administrator).

<a name="create-a-domain"></a>

## Create the first business domain

1. As `superAdmin`, open **Super Admin Console → Domains** and click **Create Domain**.
2. Enter the domain name and domain administrator account. **The domain administrator login name must be unique across the entire platform**—if it matches any existing valid account anywhere on the platform, domain creation is rejected immediately with `Admin account already exists!`.
3. Manually enter a non-empty password in **Domain Admin Password** and submit (the platform no longer assigns a default password to domain administrators).
4. Sign out of `superAdmin`, sign in with the newly created domain administrator account and password, and confirm that you can enter the new domain normally.

A newly deployed instance is empty by default and contains no model configuration or business data. Once inside the domain, first configure model providers and data source connections per [Configure a running domain](configuration.md#configure-a-running-domain), then run the first read-only query using [Quickstart](../quickstart.md). If the workflow execution plane (`praxis`) is enabled, also verify workflow domain provisioning per `skills/en/ontoplato-workflow-admin/SKILL.md` in this repository.
