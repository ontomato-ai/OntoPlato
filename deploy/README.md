# OntoPlato Docker Compose Deployment Reference

[English](README.md) | [简体中文](README.zh-CN.md)

This directory contains the Docker Compose definitions, environment template, PostgreSQL initialization script, secret-generation and sandbox-preflight scripts, and optional extensions for deploying OntoPlato. Application images default to `ghcr.io/ontomato-ai` (overridable via `IMAGE_REGISTRY` in `.env`); PostgreSQL and optional Watchtower default to official upstream Docker Hub images.

## Files

- `docker-compose.yml`: main Compose stack (`postgres`, `data-engine`, `agent-runtime`, `workbench`, `gateway`, and optional `praxis` profile)
- `docker-compose.registry.yml`: registry overlay for pulling application images explicitly from a container registry
- `docker-compose.autoupdate.yml`: optional automatic-update overlay (Watchtower)
- `docker-compose.plugins.example.yml` and `identity-plugins.example.yaml`: external identity plugin examples
- `.env.example`: environment variable reference template (also the single place to configure deployment project and database names)
- `initdb.sh`: first-run PostgreSQL initialization script that creates `DATA_ENGINE_DB` (default `ontoplato_engine`)
- `prepare-env.py` and `runtime_policy.py`: scripts that generate internal runtime secrets in `.env` (including `ONTOMATO_CASE_SIGNING_KEY` shared by `data-engine` and `praxis`) and run the `agent-runtime` sandbox preflight

## Quick Start

The host requires **Docker 26+** (with Docker Compose v2), **Python 3.8+**, and `openssl`.

**1. Clone the repository and initialize `.env`** (auto-detects `ARCH` as `amd64` or `arm64`, and generates random database and runtime tokens):

```bash
git clone https://github.com/ontomato-ai/OntoPlato.git
cd OntoPlato/deploy
cp .env.example .env
cat >> .env <<EOF
ARCH=$(uname -m | sed 's/x86_64/amd64/;s/aarch64/arm64/')
ONTOMATO_VERSION=5.0.0-preview
POSTGRES_PASSWORD=$(openssl rand -hex 16)
ONTOMATO_MODEL_RUNTIME_TOKEN=$(openssl rand -hex 24)
EOF
```

**2. Add your access host and initial `superAdmin` password** to `.env`:

```dotenv
PUBLIC_HOST=your-server-ip-or-domain
ONTOMATO_INITIAL_SUPER_ADMIN_PASSWORD=your-strong-password
```

**3. Generate internal secrets, pull images, run sandbox preflight, and start:**

```bash
python3 prepare-env.py .env
docker compose pull
python3 prepare-env.py .env --sandbox-preflight
docker compose up -d --wait
```

- `ARCH` must match your host architecture (`amd64` or `arm64`, detected automatically in Step 1).
- PostgreSQL (`pgvector/pgvector:pg18`) and optional Watchtower (`nickfedor/watchtower:1.23.1`) default to official upstream Docker Hub images. If Docker Hub is slow or unreachable in your network, configure a Docker registry mirror or override `POSTGRES_IMAGE` / `WATCHTOWER_IMAGE` in `.env`.
- Wait about **30 seconds** after `docker compose up -d --wait` returns before opening the browser (the gateway may briefly return `502` for ~10 seconds while `workbench` finishes starting).
- Open `http://<PUBLIC_HOST>:3000` and sign in as `superAdmin` with the password configured in Step 2.
- A fresh installation starts empty: sign in as `superAdmin` to create your first domain and domain administrator, then sign in as the domain administrator to add model providers and models under **System Settings -> Models -> Providers and Models** and select **both** the domain default chat model and embedding model under **Model Usage** before connecting data sources and building an ontology.

## Optional External Data Adapter Plugins

To connect a data source that is not built in, place each adapter plugin subdirectory (containing the plugin JAR and its vendor JDBC driver JAR) under `deploy/backend_data/adapters/` (mounted at `/deploy/adapters/` inside `data-engine`), then restart the data engine:

```bash
docker compose restart data-engine
```

See [Data adapter plugins](../docs/en/capabilities/data-adapter-plugins.md) for directory layout, classloader isolation, and API version rules.

## Updating Within the Same Release Line

Back up PostgreSQL and your `.env` (which contains the authentication salt) first, update the Compose files and `initdb.sh` together with `ONTOMATO_VERSION` in `.env`, then run:

```bash
docker compose pull
python3 prepare-env.py .env --sandbox-preflight
docker compose up -d --wait
```

If you are updating an existing deployment whose PostgreSQL volume was initialized with older default names (for example `COMPOSE_PROJECT_NAME=data-agent-v4`, `POSTGRES_USER=data_agent`, `POSTGRES_DB=data_agent`, `DATA_ENGINE_DB=datarag`), pin those values explicitly in `.env` before running `docker compose up -d --wait` so the updated stack continues using the existing volume and databases.

## Full Documentation

- Installation and first-time setup: [Install](../docs/en/deployment/install.md)
- Environment variables and secret custody: [Configuration](../docs/en/deployment/configuration.md)
- Operations, backups, and upgrades: [Operations](../docs/en/deployment/operations.md)
- External identity plugin contract: [Identity plugin contract v1](../docs/en/identity-plugins/contract-v1.md) (official identity plugins are not bundled with the open-source distribution at this time)
