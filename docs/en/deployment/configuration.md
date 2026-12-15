# Configure OntoPlato

Read this page to adjust the deployment's access address, manage the initial super administrator and authentication secrets, enable optional extension services, or configure model and data source connections for a business domain.

## Deployment configuration (`.env`)

All deployment parameters for an instance are stored in `.env` in the deployment directory. For the purpose and default of every setting, see `deploy/.env.example` in this repository.

- **Fresh deployment**: copy `.env.example` to a `.env` file with `0600` permissions, fill in the architecture, version, database password, model runtime secret, and initial super administrator password, then run `python3 prepare-env.py .env` to automatically populate internal service tokens, the sign-in token signing key, and the password salt; see [Deploy with Docker Compose](install.md#deploy-with-docker-compose).
- **Enable advanced or optional features**: locate the matching entry in `.env.example`, copy it into `.env`, uncomment it and set a value, then recreate affected containers as needed. Common optional settings include:
  - **Deployment identity and database names**: configured exclusively in `.env` (`COMPOSE_PROJECT_NAME` default `ontoplato`, `POSTGRES_USER` default `ontoplato`, `POSTGRES_DB` default `ontoplato`, `DATA_ENGINE_DB` default `ontoplato_engine`, `AGENT_RUNTIME_DATABASE` defaulting to `POSTGRES_DB`). Docker Compose derives container names automatically from `COMPOSE_PROJECT_NAME`. Note: the PostgreSQL image entrypoint creates `POSTGRES_DB`, and `deploy/initdb.sh` creates only `DATA_ENGINE_DB`; if you configure `AGENT_RUNTIME_DATABASE` as a separate database, you must manually create that database in PostgreSQL before starting or recreating `agent-runtime` and grant `POSTGRES_USER` privileges to create the `agent_runtime` schema, run table migrations, and read/write objects in that database.
  - **Access entry and reverse proxy**: `PORT` (default `3000`, the gateway's external port), `PUBLIC_BASE_PATH` (unified path prefix, empty by default), and `TRUSTED_PROXY_CIDR` (source CIDR of the outer reverse proxy).
  - **Image registry override**: `IMAGE_REGISTRY` (default `ghcr.io/ontomato-ai`) controls only OntoPlato's five application images (`workbench`, `data-engine`, `agent-runtime`, `gateway`, `praxis`). PostgreSQL (`pgvector/pgvector:pg18`) and Watchtower (`nickfedor/watchtower:1.23.1`) are upstream official images; if direct pulls are slow or blocked on your network, or if you need a private registry, configure a Docker registry mirror or override individual `*_IMAGE` variables such as `POSTGRES_IMAGE` and `WATCHTOWER_IMAGE` in `.env`.
  - **Optional profiles and plugins**: set `COMPOSE_PROFILES=praxis` to enable the workflow execution plane. To supply site-provided execution engine binaries to `agent-runtime`, see [Mount site-provided execution engines](#site-provided-execution-engines) below. For external password authentication (such as LDAP), redirect SSO, or directory sync, place identity plugin JARs under `backend_data/identity-plugins/<plugin-id>/`, register them in `backend_data/identity-plugins.yaml`, and configure `ONTOMATO_IDENTITY_PLUGINS_CONFIG`, credential variables, and optional `ONTOMATO_PUBLIC_ORIGIN` / `ONTOMATO_TRUSTED_GATEWAY` in `.env` (recreate `data-engine` after editing `.env`). The official standard LDAP (`standard-ldap`) and WeCom self-built app (`wecom`) plugins are hosted in [`ontomato-ai/ontoplato-plugins`](https://github.com/ontomato-ai/ontoplato-plugins); see `deploy/identity-plugins.example.yaml` and [Identity plugin development and installation](../identity-plugins/development-and-install.md).
  - **Sandbox egress policy (`SANDBOX_EGRESS_POLICY`)**: uniformly governs all outbound HTTP/HTTPS requests from both agent sandboxes and Action/Function Python code executions inside `agent-runtime` (when omitted, defaults apply: `enabled: true`, `locked: false`, `defaultAction: "ask"`, `allowPrivateNetworks: false`, `retentionDays: 30`, `approvalTimeoutSeconds: 180`, `rules: []`). Setting `locked: true` locks the deployment boundary so unlisted domains follow the deployment `defaultAction`; domain policies can always tighten rules further but can never relax deployment rules. When Actions or agents need to call enterprise private-network APIs, set `allowPrivateNetworks: true` at deployment level and explicitly allow the target domain (loopback addresses, cloud metadata endpoints, and single-label internal hostnames remain blocked). After editing `.env`, run `docker compose up -d --force-recreate --no-deps agent-runtime` to apply changes; invalid JSON causes `agent-runtime` to fail fast on startup.
- **Updating an existing deployment**: **do not overwrite the site's `.env` with the new template**; add or update only the entries that changed for that version, preserving existing configuration, secrets, and data directories—see [Update deployment](operations.md#update-the-deployment).

<a name="site-provided-execution-engines"></a>

## Mount site-provided execution engines

The default `docker-compose.yml` does not bind a host engine directory. For proprietary execution engine binaries not bundled in the image, mount them via a site-maintained Compose overlay file at the fixed `/usr/local/lib/ontoplato-engines` mount point inside `agent-runtime` (exposed read-only inside every session sandbox through `/usr`, so adapter probing and execution share the same path):

1. Create the host directory on the server (for example `./agent_runtime_engines` or an absolute path) and place the engine binaries inside it.
2. Create a site-maintained overlay file in the deployment directory (for example `docker-compose.site-engines.yml`):

   ```yaml
   services:
     agent-runtime:
       volumes:
         - <host-dir>:/usr/local/lib/ontoplato-engines:ro,z
   ```

3. Append that file to `COMPOSE_FILE` in `.env` (for example `COMPOSE_FILE=docker-compose.yml:docker-compose.site-engines.yml`, or append with `:` after existing overlay files), then run `docker compose up -d --force-recreate --no-deps agent-runtime`. During upgrades and updates, the file is preserved alongside other site-maintained Compose overlays.

See the [adapter’s site installation instructions](../../../packages/agent-runtime/src/adapters/claude-code/CAPABILITIES.md#site-installation) for the Claude Code version and directory layout.

<a name="back-up-authentication-secrets"></a>

## Safeguard and back up authentication secrets

The following two settings directly govern account sign-in and API key validation. Keep their roles distinct during routine operations and migration:

- **`ONTOMATO_AUTH_SALT` (shared salt for passwords and API keys)**: randomly generated by `python3 prepare-env.py .env` on a fresh deployment (on migration/restore, import the original salt via `prepare-env.py --auth-salt-file`). Storage and verification of account passwords and issued API keys all depend on this salt. If you replace the salt, or lose the `.env` containing the original salt without a backup, all existing passwords and API keys become invalid. Therefore **the database and `.env` must be backed up and restored together**; when restoring the database to a freshly installed instance, always bring the original salt along.
- **`SA_TOKEN_JWT_SECRET` (sign-in token signing key)**: randomly generated by `python3 prepare-env.py .env` on a fresh deployment to issue and verify sign-in tokens. Changing or rotating this key invalidates previously issued sign-in tokens so users simply sign in again, without affecting existing passwords or API keys.

In addition, `ONTOMATO_MODEL_RUNTIME_TOKEN` encrypts and decrypts model API keys (and provider connection secrets) stored in the database:

- **Bring the original token on backup and migration**: when restoring or migrating the database, you must restore the original `ONTOMATO_MODEL_RUNTIME_TOKEN` along with `.env`, or existing stored model keys cannot be decrypted.
- **Do not rotate directly while existing ciphertexts remain**: `agent-runtime` reads and decrypts stored model configurations on startup, and configuration saves read the old configuration first; changing `ONTOMATO_MODEL_RUNTIME_TOKEN` directly while ciphertexts encrypted with the old token exist may cause startup failure and prevent recovery by re-entering or overwriting values in the UI. Keep the original token during routine operations; if rotation is truly required, complete ciphertext migration before switching, and after editing `.env` recreate only these three services to inject the new variable: `docker compose up -d --force-recreate --no-deps workbench data-engine agent-runtime` (omitting service names would also recreate PostgreSQL and the gateway).

<a name="configure-the-initial-super-administrator"></a>

## Configure the initial super administrator

- **First-deployment setup**: before starting an empty database for the first time, write `ONTOMATO_INITIAL_SUPER_ADMIN_PASSWORD` in plaintext to the `0600`-permission `.env` file in the deployment directory (if empty or unset, `data-engine` fails and aborts `superAdmin` initialization). Treat `.env` as a sensitive secret file—never commit it to source control or forward it casually. See [Deploy with Docker Compose](install.md#deploy-with-docker-compose) for startup steps.
- **Effective scope**: this variable is used only when `superAdmin` is initialized for the first time in an empty database. Once `superAdmin` exists in the database, startup continues using the stored credentials; restarting, updating the deployment, or changing this value in `.env` afterward will not reset the existing super administrator's password.

Domain administrator passwords are not configured in `.env`; the person creating the domain specifies them separately when [creating the first business domain](install.md#create-the-first-business-domain).

<a name="configure-a-running-domain"></a>

## Configure a running domain

`superAdmin` does not enter business domains. Sign in with the target domain's domain administrator account to complete the following:

1. **Configure models and vector rebuilding**:
   - Open **System settings → Models → Providers & models**, add model providers, and register chat and embedding models (embedding models require a positive integer dimension; the `anthropic` provider does not support embedding models, so to enable semantic recall for business knowledge, metrics, and actions, configure at least one provider that offers an embedding model). Click **Test** on a model row to verify connectivity directly.
   - Dedicated reranking: in **Providers & models**, select **Rerank**, enter an OpenAI-compatible provider and model that support `/v1/rerank`, and test the connection. Each domain supports one reranker. Knowledge retrieval enables reranking by default and uses its scores directly instead of asking a chat model to produce ranking JSON. Without a configured reranker, retrieval returns the base results after permission revalidation. You can disable reranking in retrieval settings. Set the timeout and retries for the service latency, for example 12 seconds and 0 retries.
   - Then open **System settings → Models → Model usage** to select the domain's default chat model (and optional reasoning effort), embedding model, and per-task model choices for background jobs and ontology-service agents (leave blank to follow the domain default). The default chat model and embedding model can be saved or cleared independently (clearing the embedding model does not trigger a rebuild, though vector recall reports unconfigured). Changing the embedding model or its dimensions enters a pending-rebuild state; trigger and complete vector rebuilding on this page—vector search in the domain is paused until rebuilding completes.
2. **Tune general data Q&A parameters**: open **System settings → System → General** to adjust knowledge recall count (default `10`), DSL timeout (entered in seconds in the UI, default `300` seconds), and backend language as needed. The entire page validates and saves atomically; changes apply to subsequent reads and runs without altering in-flight tasks.
3. **Check business data sources**: open **System settings → Connections → Data adapters** to configure single- or multi-data-source connections, inspect action trial-run sandbox permission checks, and test connectivity with the current draft (testing neither saves nor switches the active configuration).
   - **External data adapter plugins**: to connect to a data source not built in, place each plugin subdirectory (containing the plugin JAR and matching vendor JDBC driver JAR) under `backend_data/adapters/` in the deployment directory (i.e., `deploy/backend_data/adapters/`, mapped to `/deploy/adapters/` inside the `data-engine` container via the existing `./backend_data:/deploy` mount), then run `docker compose restart data-engine`. If overriding the plugin directory via `ONTOMATO_ADAPTER_PLUGINS_DIR` in `.env`, ensure the target path is mounted and visible inside `data-engine` and run `docker compose up -d --force-recreate data-engine` to apply the new environment variable. See [Data adapter plugins](../capabilities/data-adapter-plugins.md) for directory layout, SPI discovery, and plugin API version rules.
4. **Configure sandbox egress**: open **System settings → Connections → Sandbox egress** to review the read-only deployment policy summary and maintain the domain's default policy and domain rules on the **Egress policy** tab (specifying a domain such as `example.com` covers both the domain itself and all its subdomains with no `*.` wildcard syntax, with optional HTTP method filters, while rejecting wildcards `*`, paths, and IP literals). Requests that evaluate to `ask` during an interactive conversation prompt the initiator with three options (**Deny (default)** / **Allow once** / **Allow this domain for this session**); Actions, Functions, and background tasks fail closed whenever hitting `ask` or an unlisted domain and require a domain administrator to allow the domain here. Switch to the **Egress records** tab to filter and inspect audit records by decision, source, method, and domain (recording metadata only—no headers, query strings, or request/response bodies—with rolling cleanup per deployment `retentionDays`); domain egress policies are included in v5 domain configuration package export and import.

Once models and data connections are ready, continue modeling, mapping, and verification per [Model and data](../capabilities/model-and-data.md#connect-a-data-source-import-and-verify).
