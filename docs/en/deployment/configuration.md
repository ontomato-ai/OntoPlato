# Configure OntoPlato

Read this page to change the deployment's access address, manage the initial super administrator and authentication secrets, enable optional extension services, or configure model and data source connections for a business domain.

## Deployment configuration (`.env`)

All deployment parameters for the instance are stored in the `.env` file in the deployment directory. For the purpose and default of every setting, see the [configuration example](../../../deploy/.env.example).

- **Fresh deployment**: copy `.env.example` to a `.env` with `0600` permissions, fill in the architecture, version, database password, model runtime secret, and initial super administrator password, then run `python3 prepare-env.py .env` to automatically generate the internal service tokens, sign-in token signing key, and password salt. For details, see [Deploy with Docker Compose](install.md#deploy-with-docker-compose).
- **Enable advanced or optional features**: find the matching entry in `.env.example`, copy it into the actual `.env`, uncomment it and set a value, then recreate the affected containers as needed. Common optional settings include:
  - **Deployment identity and database names**: configured in `.env` only (`COMPOSE_PROJECT_NAME` default `ontoplato`, `POSTGRES_USER` default `ontoplato`, `POSTGRES_DB` default `ontoplato`, `DATA_ENGINE_DB` default `ontoplato_engine`, `AGENT_RUNTIME_DATABASE` defaulting to `POSTGRES_DB`). Compose derives container names from `COMPOSE_PROJECT_NAME` automatically.
  - **Access entry and reverse proxy**: `PORT` (default `3000`, the gateway's external port), `PUBLIC_BASE_PATH` (unified path prefix, empty by default), and `TRUSTED_PROXY_CIDR` (source CIDR of the outer reverse proxy).
  - **Image registry override**: `IMAGE_REGISTRY` (default `ghcr.io/ontomato-ai`) controls only OntoPlato's five application images (`workbench`, `data-engine`, `agent-runtime`, `gateway`, and `praxis`). PostgreSQL (`pgvector/pgvector:pg18`) and Watchtower (`nickfedor/watchtower:1.23.1`) use upstream official images; if pulling them directly is slow or blocked on your network, or if you need an internal private registry, configure a Docker registry mirror or override individual `*_IMAGE` variables such as `POSTGRES_IMAGE` and `WATCHTOWER_IMAGE` in `.env`.
  - **Optional profiles and plugins**: use `COMPOSE_PROFILES=praxis` to enable the workflow execution plane. For external password authentication (such as LDAP), redirect SSO, or directory sync, place identity plugin JARs under `backend_data/identity-plugins/<plugin-id>/`, register them in `backend_data/identity-plugins.yaml`, and set `ONTOMATO_IDENTITY_PLUGINS_CONFIG`, credential variables, and optional `ONTOMATO_PUBLIC_ORIGIN` / `ONTOMATO_TRUSTED_GATEWAY` in `.env` (recreate the `data-engine` container after changing `.env`). The official standard LDAP plugin lives in the public plugin repository [`ontomato-ai/ontoplato-plugins`](https://github.com/ontomato-ai/ontoplato-plugins); see the [plugin registry example](../../../deploy/identity-plugins.example.yaml) and [Identity plugin development and installation](../identity-plugins/development-and-install.md).
- **Updating an existing deployment**: **do not overwrite the site's `.env` with the new template**; add or change only the entries that changed for that version, and keep the existing configuration, secrets, and data directories. See [Update deployment](operations.md#update-deployment).

<a name="back-up-authentication-secrets"></a>

## Safeguard and back up authentication secrets

The following two settings directly affect account sign-in and API key validation. Always keep the distinction clear during routine operations and migration:

- **`ONTOMATO_AUTH_SALT` (shared salt for passwords and API keys)**: generated randomly by `python3 prepare-env.py .env` on a fresh deployment. Storage and verification of account passwords and issued API keys all depend on this salt. If you replace the salt, or lose the `.env` containing the original salt without a backup, all existing passwords and API keys stop working. Therefore **the database and `.env` must be backed up and restored together**; when restoring the database to another freshly installed instance, you must bring the original salt with it.
- **`SA_TOKEN_JWT_SECRET` (sign-in token signing key)**: generated randomly by `python3 prepare-env.py .env` on a fresh deployment and used to issue and verify sign-in tokens. If you change or rotate this key, previously issued sign-in tokens become invalid and users simply sign in again; existing passwords and API keys are unaffected.

In addition, `ONTOMATO_MODEL_RUNTIME_TOKEN` encrypts and decrypts stored model API keys. Confirm the impact before changing this value; after a change, you must restart the workbench (`workbench`), the ontology service (`data-engine`), and `agent-runtime` together.

<a name="configure-the-initial-super-administrator"></a>

## Configure the initial super administrator

- **Set it on the first deployment**: before the empty database starts for the first time, write `ONTOMATO_INITIAL_SUPER_ADMIN_PASSWORD` in plaintext to the `.env` file with `0600` permissions in the deployment directory (if it is empty or missing, the data engine's `superAdmin` initialization fails with an error and stops). Treat `.env` as a sensitive secret file: do not commit it to a code repository or forward it casually. For the exact startup steps, see [Deploy with Docker Compose](install.md#deploy-with-docker-compose).
- **When it takes effect**: this variable is used only when `superAdmin` is initialized for the first time in an empty database. Once a `superAdmin` exists in the database, the service starts with the credentials already in the database; restarting, updating the deployment, or editing this value in `.env` afterward does not reset the existing super administrator's password.

The domain administrator password is not configured in `.env`; the person creating the domain sets it separately when [creating the first business domain](install.md#create-a-domain).

<a name="configure-a-running-domain"></a>

## Configure a running domain

`superAdmin` does not enter business domains. Sign in with the target domain's domain administrator account to complete the following:

1. **Configure models**: open **System settings → Models → Providers & models**, add model providers and the required chat and embedding models, then set the default model for each scenario under **Model usage**. Note: **the domain default chat model and the domain embedding model must both be selected before you can save**; some model providers do not offer embedding models, so configure at least one provider that does.
2. **Check business data sources**: open **System settings → Connections → Data adapters** to configure or test business data source connectivity.
   - **External data adapter plugins**: to connect to a data source that is not built in, place each plugin subdirectory (containing the plugin JAR and its vendor JDBC driver JAR) under `backend_data/adapters/` in the deployment directory (that is, `deploy/backend_data/adapters/`, which maps to `/deploy/adapters/` inside the `data-engine` container through the existing `./backend_data:/deploy` mount; override the directory path with `ONTOMATO_ADAPTER_PLUGINS_DIR` if needed) and run `docker compose restart data-engine`. See [Data adapter plugins](../capabilities/data-adapter-plugins.md) for directory layout, SPI discovery, and API version compatibility rules.

Once models and data connections are ready, continue with modeling, mappings, and verification per [Model and data](../capabilities/model-and-data.md#connect-and-verify).
