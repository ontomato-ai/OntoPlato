# Configure OntoPlato

Read this page to change the deployment's access address, manage the initial super administrator and authentication secrets, enable optional extension services, or configure model and data source connections for a business domain.

## Deployment configuration (`.env`)

All deployment parameters for the instance are stored in the `.env` file in the deployment directory. For the purpose and default of every setting, see the [configuration example](../../../deploy/.env.example).

- **Fresh deployment**: copy `.env.example` to a `.env` with `0600` permissions, fill in the architecture, version, database password, model runtime secret, and initial super administrator password, then run `python3 prepare-env.py .env` to automatically generate the internal service tokens, sign-in token signing key, and password salt. For details, see [Deploy with Docker Compose](install.md#deploy-with-docker-compose).
- **Enable advanced or optional features**: find the matching entry in `.env.example`, copy it into the actual `.env`, uncomment it and set a value, then recreate the affected containers as needed. Common optional settings include:
  - **Access entry and reverse proxy**: `PORT` (default `3000`, the gateway's external port), `PUBLIC_BASE_PATH` (unified path prefix, empty by default), and `TRUSTED_PROXY_CIDR` (source CIDR of the outer reverse proxy).
  - **Image registry override**: `IMAGE_REGISTRY` (default `ghcr.io/ontomato-ai`) controls only OntoPlato's own application images (`workbench`, `data-engine`, `agent-runtime`, `gateway`, `praxis`, and optional `identity-plugin-ldap`). PostgreSQL (`pgvector/pgvector:pg18`) and Watchtower (`nickfedor/watchtower:1.23.1`) use upstream official images; if pulling them directly is slow or blocked on your network, or if you need an internal private registry, configure a Docker registry mirror or override individual `*_IMAGE` variables such as `POSTGRES_IMAGE` and `WATCHTOWER_IMAGE` in `.env`.
  - **Optional profiles and plugins**: use `COMPOSE_PROFILES` to enable the workflow execution plane (`praxis`) or the standard LDAP plugin (`identity-plugin-ldap`; the preview release does not publish a pre-built image yet, so build it from source per [Build and release](build-and-release.md)); to integrate custom unified authentication or roster sync plugins, see the [plugin orchestration example](../../../deploy/docker-compose.plugins.example.yml), the [plugin registry manifest example](../../../deploy/identity-plugins.example.yaml), and the [unified authentication plugin development and deployment guide](../identity-plugins/fde-guide.md).
- **Updating an existing deployment**: **do not overwrite the site's `.env` with the new template**; add or change only the entries that changed for that version, and keep the existing configuration, secrets, and data directories. See [Update deployment](operations.md#update-deployment).

<a name="back-up-authentication-secrets"></a>

## Safeguard and back up authentication secrets

The following two settings directly affect account sign-in and API key validation. Always keep the distinction clear during routine operations and migration:

- **`ONTOMATO_AUTH_SALT` (shared salt for passwords and API keys)**: generated randomly by `python3 prepare-env.py .env` on a fresh deployment. Storage and verification of account passwords and issued API keys all depend on this salt. If you replace the salt, or lose the `.env` containing the original salt without a backup, all existing passwords and API keys stop working. Therefore **the database and `.env` must be backed up and restored together**; when restoring the database to another freshly installed instance, you must bring the original salt with it.
- **`SA_TOKEN_JWT_SECRET` (sign-in token signing key)**: generated randomly by `python3 prepare-env.py .env` on a fresh deployment and used to issue and verify sign-in tokens. If you change or rotate this key, previously issued sign-in tokens become invalid and users simply sign in again; existing passwords and API keys are unaffected.

In addition, `ONTOMATO_MODEL_RUNTIME_TOKEN` encrypts and decrypts stored model API keys. Confirm the impact before changing this value; after a change, you must restart the workbench (`data-agent`), the ontology service (`datarag`), and `agent-runtime` together.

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
   - **Dameng, IBM DB2, and Oracle require you to place the JDBC drivers yourself**: OntoPlato keeps all three data adapters but does not distribute their proprietary JDBC drivers with the source or the public images. To connect, obtain the official driver JAR yourself (Dameng `DmJdbcDriver18.jar`, IBM DB2 `jcc.jar` or `db2jcc4.jar`, Oracle `ojdbc8.jar` or `ojdbc11.jar`) and place it in `backend_data/drivers/` under the deployment directory (that is, `deploy/backend_data/drivers/`, which maps to `/deploy/drivers/` inside the `datarag` container through the existing `./backend_data:/deploy` mount; images built from source additionally support overriding the directory with `ONTOMATO_JDBC_DRIVERS_DIR`). Run `docker compose restart datarag` after placing the files to apply them; if they are missing, the connection returns a message that includes that directory path.

Once models and data connections are ready, continue with modeling, mappings, and verification per [Model and data](../capabilities/model-and-data.md#connect-and-verify).
