# Install OntoPlato

Follow this page when you need to deploy a new instance with Docker Compose, complete the first sign-in, and set up the first business domain.

## Before you install

Confirm that the target server meets the following requirements:

- **CPU architecture**: `amd64` (`x86_64`) or `arm64` (`aarch64`). Run `uname -m` to confirm.
- **Runtime environment**: **Docker Engine 26+**, the **Docker Compose v2** plugin, **Python 3.8+**, and `openssl` are installed.
- **Image source**: OntoPlato application images are pulled from GitHub Container Registry (`ghcr.io/ontomato-ai`) by default; PostgreSQL (`pgvector/pgvector:pg18`) and optional Watchtower (`nickfedor/watchtower:1.23.1`) use upstream official images directly. The default full stack includes five services: `gateway`, `workbench` (workbench application), `data-engine` (ontology service / data engine), `agent-runtime` (agent runtime), and `postgres` (database).
- **Host sandbox policy privileges (as needed)**: if the host has AppArmor or SELinux enabled, `prepare-env.py --sandbox-preflight` needs the corresponding tool (`apparmor_parser` or `semodule`) and administrator privileges to load the `agent-runtime` host policy.

<a name="deploy-with-docker-compose"></a>

## Deploy with Docker Compose

**1. Clone the repository and initialize `.env`** (automatically detects `ARCH` as `amd64` or `arm64` and generates random database and model runtime tokens):

```bash
git clone https://github.com/ontomato-ai/OntoPlato.git
cd OntoPlato/deploy
cp .env.example .env
cat >> .env <<EOF
ARCH=$(uname -m | sed 's/x86_64/amd64/;s/aarch64/arm64/')
ONTOMATO_VERSION=5.0.0
POSTGRES_PASSWORD=$(openssl rand -hex 16)
ONTOMATO_MODEL_RUNTIME_TOKEN=$(openssl rand -hex 24)
EOF
```

**2. Edit `.env` and append your access host and initial `superAdmin` password** (replace with your own server address and strong password):

```dotenv
PUBLIC_HOST=your-server-ip-or-domain
ONTOMATO_INITIAL_SUPER_ADMIN_PASSWORD=your-strong-password
```

**3. Generate runtime and authentication secrets, pull images, run sandbox preflight, and start the full stack:**

```bash
python3 prepare-env.py .env
docker compose pull
python3 prepare-env.py .env --sandbox-preflight
docker compose up -d --wait
```

Required entries and command notes (for more configuration, see [Configuration](configuration.md) and the [configuration example](../../../deploy/.env.example)):

| Variable | Description |
| --- | --- |
| `ARCH` | Server CPU architecture, `amd64` (`x86_64`) or `arm64` (`aarch64`), automatically detected in Step 1 |
| `ONTOMATO_VERSION` | Image tag to pull (pin an explicit release version such as `5.0.0`, or use `latest` to follow formal releases) |
| `POSTGRES_PASSWORD` | Random PostgreSQL password; use only the characters `A-Za-z0-9._-` (`openssl rand -hex 16` in Step 1 already satisfies this) |
| `ONTOMATO_MODEL_RUNTIME_TOKEN` | Encryption key for model API keys; generate a separate random value for each deployment (such as `openssl rand -hex 24`) |
| `ONTOMATO_INITIAL_SUPER_ADMIN_PASSWORD` | Plaintext initial password set for `superAdmin` on the first start of an empty database (takes effect only for the first initialization of an empty database) |
| `PUBLIC_HOST` | IP address or domain name that browsers use to reach this server |

- `python3 prepare-env.py .env` automatically generates missing internal service tokens, `SA_TOKEN_JWT_SECRET`, and `ONTOMATO_AUTH_SALT`, keeps existing non-empty secrets, and tightens the `.env` permissions to `0600`.
- `docker compose pull` pulls OntoPlato application images from `ghcr.io/ontomato-ai` by default (override `IMAGE_REGISTRY` in `.env` to point application images at a private registry). PostgreSQL (`pgvector/pgvector:pg18`) and Watchtower (`nickfedor/watchtower:1.23.1`) use upstream official images; if pulling them directly is slow or blocked on your network, configure a Docker registry mirror or override `POSTGRES_IMAGE` and `WATCHTOWER_IMAGE` in `.env`.
- `python3 prepare-env.py .env --sandbox-preflight` extracts the `./sandbox-policy/` policy files (including `seccomp.json`) from the `agent-runtime` image and validates the host sandbox policy. It must run after the images are pulled and before the first `up`.
- To deploy multiple independent instances on the same machine, use separate deployment directories and set a different `COMPOSE_PROJECT_NAME`, `PORT` (default `3000`), and `POSTGRES_PORT` (default `5432`, bound to `127.0.0.1` only) in each `.env`.
- If the services fail to start, run `docker compose ps` and `docker compose logs --tail 100` in the `deploy/` directory to inspect container status and logs. See [Operations](operations.md) for more troubleshooting and routine operations.

### Enable optional components as needed

To use the following extension capabilities, turn on the corresponding setting in `.env`, then rerun `docker compose pull` and `docker compose up -d`:

- **Workflow execution plane (`praxis`)**: set `COMPOSE_PROFILES=praxis` in `.env`, and fill in the corresponding environment variables per the [configuration example](../../../deploy/.env.example).
- **External identity plugins (password auth, redirect SSO, and directory sync)**: place each plugin subdirectory (containing the plugin JAR and any private dependency JARs) under `deploy/backend_data/identity-plugins/<plugin-id>/`, register it in `deploy/backend_data/identity-plugins.yaml` (see the [plugin registry example](../../../deploy/identity-plugins.example.yaml)), set `ONTOMATO_IDENTITY_PLUGINS_CONFIG=/deploy/identity-plugins.yaml` and any referenced credential variables in `.env`, and recreate `data-engine` (`docker compose up -d --force-recreate data-engine`). The official standard LDAP plugin lives in the public plugin repository [`ontomato-ai/ontoplato-plugins`](https://github.com/ontomato-ai/ontoplato-plugins); for installation, callback origin rules, and development details, see [Identity plugin development and installation](../identity-plugins/development-and-install.md).
- **Optional automatic updates (recommended for development and test environments only)**: see the [automatic update orchestration](../../../deploy/docker-compose.autoupdate.yml) and [Update deployment](operations.md#update-deployment).
- **External data adapter plugins**: to connect to a data source not built in, place each plugin subdirectory (containing the plugin JAR and any required vendor JDBC driver JAR) in `deploy/backend_data/adapters/` (inside the container, `/deploy/adapters/`) and run `docker compose restart data-engine`. For details, see [Data adapter plugins](../capabilities/data-adapter-plugins.md).

<a name="sign-in-as-the-initial-super-administrator"></a>

## First sign-in and the super administrator's permission boundary

After `docker compose up -d --wait` returns, the workbench application may still need another ten seconds or so to finish starting (the gateway may briefly return `502` in the meantime). **Wait about half a minute**, then open `http://<PUBLIC_HOST>:3000` in a browser (if you changed `PORT` or `PUBLIC_BASE_PATH`, use the actual port and path prefix), and sign in with the account `superAdmin` and the `ONTOMATO_INITIAL_SUPER_ADMIN_PASSWORD` set in `.env`.

- **The super administrator has no business domain**: after signing in, `superAdmin` enters only the **Super Admin Console**, where it can manage business domains, manage global accounts, manage identity plugins, set tab appearance, and check the running version under **System monitoring**. To configure models, connect data sources, build ontologies, or query business data, sign in with a domain administrator or domain member account that has the corresponding permissions.
- **Change the initial password promptly**: open **Change My Password** in the top-right corner of the page. After changing it, sign in with the new password. `ONTOMATO_INITIAL_SUPER_ADMIN_PASSWORD` in `.env` takes effect only when `superAdmin` is first created in an empty database; when you later restart or update an existing deployment, the instance keeps using the account and credentials already in the database. See [Configure the initial super administrator](configuration.md#configure-the-initial-super-administrator) for details.

<a name="create-a-domain"></a>

## Create the first business domain

1. As `superAdmin`, in **Super Admin Console → Domains**, click **Create Domain**.
2. Enter the domain name and domain administrator account. **The domain administrator login name must be unique across the entire platform**—if it duplicates any existing valid account in the platform, domain creation is rejected directly with the error `Admin account already exists!`.
3. Enter a non-empty password manually in the **Domain Admin Password** field and submit (the platform no longer sets a default password for domain administrators).
4. Sign out of the super administrator account, sign in with the domain administrator account and password you just created, and confirm that you can enter the new domain normally.

A newly deployed instance is empty by default and contains no model configuration or business data. Once inside the domain, first configure model providers and data source connections per [Configure a running domain](configuration.md#configure-a-running-domain), then run a read-only query verification with the [Quickstart](../quickstart.md).

To automate domain creation with an Agent, explicitly pass `adminPassword` following the `domain-create` command convention in this repository's [`ontoplato-workflow-admin` skill](../../../skills/en/ontoplato-workflow-admin/SKILL.md).
