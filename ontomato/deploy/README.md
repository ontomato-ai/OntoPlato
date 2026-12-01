# Ontomato deployment

Five final images run the gateway, workbench, data engine, ontology manager and agent runtime.
PostgreSQL is a sixth service. The site needs Docker Engine 26+, Compose v2 and Python 3.8+. The sandbox
preflight uses the agent-runtime image to install its host policy. When Docker
reports AppArmor or SELinux, the host needs the corresponding
`apparmor_parser` or `semodule` command and permission to load the policy.

## Online deployment

```bash
cp .env.example .env
# Set ARCH, POSTGRES_PASSWORD, ONTOMATO_MODEL_RUNTIME_TOKEN and PUBLIC_HOST in .env.
echo 'COMPOSE_FILE=docker-compose.yml:docker-compose.ghcr.yml' >> .env
echo 'ONTOMATO_VERSION=<version-and-build-tag>' >> .env
python3 prepare-env.py .env
docker compose pull
python3 prepare-env.py .env --sandbox-preflight
docker compose up -d --wait --wait-timeout 600
```

`ONTOMATO_MODEL_RUNTIME_TOKEN` is a random value per deployment (for example
`openssl rand -hex 24`) shared by the workbench and agent runtime. Saved model API keys are write-only;
runtime stores them encrypted and supplies sealed keys to remaining workbench model
callers. Both Node services refuse to start without it; Java no longer requires it. This value is never
sent in an HTTP header. A deployment created before this setting existed,
including one that follows a tag automatically, must add it to `.env` before taking a
release that requires it.

CI publishes a shared `<version>-ci<run>.<attempt>-g<commit>` tag for all four images,
as well as `edge`, `stable`, release and `latest` aliases. Use the full build tag above so
`docker ps` shows the deployed build. Update `ONTOMATO_VERSION`, then prepare the environment, pull the images, run the sandbox preflight and start the stack. Images come from GHCR. Build
and publication happen before deployment; Compose has no build step.

### Automatic updates (optional)

A development or test deployment that should always follow a tag, usually `edge` or `stable`, can add
`docker-compose.autoupdate.yml` to the end of `COMPOSE_FILE` and run `docker compose up -d`:

```bash
COMPOSE_FILE=docker-compose.yml:docker-compose.ghcr.yml:docker-compose.autoupdate.yml
ONTOMATO_VERSION=edge
```

This adds a Watchtower container (`nickfedor/watchtower`). Every 5 minutes it checks whether
the tags of the workbench, data engine, ontology manager, agent runtime and gateway containers point to new images on
GHCR; if so it pulls them, recreates those containers with their existing configuration and
removes the replaced images. PostgreSQL is not touched, and only this Compose project's
containers are watched. The four images update independently, and changes to the deployment
templates still need a manual update. Keep fixed versions without automatic updates for
production sites. The agent runtime runs its sandbox preflight before serving requests
on every container start. If the host sandbox policy changes, rerun the installer
(`python3 prepare-env.py .env --sandbox-preflight` for this deployment).

## Data and ports

PostgreSQL uses a named volume and is published on loopback port 5432 by default.
Only the gateway publishes a browser port: `PORT=3000` by default.
The workbench, manager, Java and runtime remain on the Compose network.
`frontend_data` maps to `/app/data`, `backend_data` to `/deploy`, and
`agent_runtime_data` to the independent runtime’s `/data`. The runtime uses the
`agent_runtime` schema in the `ontomato` database and has no published host port. Initial
`initdb.sql` creates the product databases. Services default to UTC; set `TZ` for
another timezone. This stack does not migrate a pre-existing database.

## Configuration

`prepare-env.py` generates `AGENT_RUNTIME_SERVICE_TOKEN` once (0600 `.env`) on
installation or upgrade. Both Node services reference that same value. Existing
credentials are preserved; retain `.env` and `agent_runtime_data` when updating.
Run this preparation after copying updated deployment templates and before Compose.
The runtime owns conversation models and the domain default; Java owns Embedding settings.
Both Node services use the same `ONTOMATO_MODEL_RUNTIME_TOKEN` for sealed model keys.

Models are normally configured in the UI. To seed new domains, optionally set
`LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL`, `EMBEDDING_BASE_URL`,
`EMBEDDING_API_KEY`, `EMBEDDING_MODEL` and `EMBEDDING_DIMENSIONS` (default 2048)
in `.env`. Runtime seeds conversation models only when all three LLM values are
nonempty. Java seeds Embedding. Unset means the product default; an explicit empty
value stays empty.
Existing domains keep their saved model settings.

For an existing installation, rename the old `BACKEND_` keys for LLM, embedding,
LDAP, company sync, SSO, service/node ID, card URL, data adapter and production
connection by removing that prefix in `.env` **and** its `${...}` placeholders in
`backend_data/conf/application.yml` (locally `apps/data-engine/.dev/conf/application.yml`).
`POSTGRE_USER_NAME` / `POSTGRE_PASSWORD` become `POSTGRES_USER` / `POSTGRES_PASSWORD`;
`POSTGRE_DRIVER_CLASS` becomes `DATA_ENGINE_JDBC_DRIVER`. In `application.yml`, replace
`url: ${POSTGRE_JDBC_URL:}` with the template line
`url: ${DATA_ENGINE_JDBC_URL:jdbc:postgresql://${POSTGRES_HOST:localhost}:${POSTGRES_PORT:5432}/datarag}`;
renaming the placeholder alone leaves the URL empty, because Compose no longer injects one.
Keep customized values and resolve duplicate keys before restarting.
The JDBC override is only needed for a nonstandard database connection; otherwise both
clients use `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_USER`, `POSTGRES_PASSWORD`.
The workbench retains its own database, and Java retains `datarag`.

To inspect the **running** build, including a deployment tracking `edge`:

```bash
docker inspect --format '{{.Name}} {{index .Config.Labels "org.opencontainers.image.version"}} {{index .Config.Labels "io.ontomato.build"}}' $(docker compose ps -q)
```


## Runtime Python and deployment network policy

Business Python execution runs in the public `ontomato-agent-runtime` image.
Keep the runtime volume and database together when backing up: the volume also
holds the monotonically allocated worker UID state. The production supervisor
must start as root so it can drop each worker to a distinct non-root UID/GID;
starting it as an unprivileged container user rejects isolated executions.
Do not set `NODE_ENV=development` in production. Workers have private workspaces,
read-only provider libraries, rlimits and wall/process-tree cancellation. These
are not filesystem namespaces or aggregate cgroup limits.

Code provides no network isolation. Python/skills can reach addresses reachable
from the runtime container. Allow the required PostgreSQL, workbench callback,
ontology, model-provider and configured external-MCP connections. Site egress
allowlists belong to deployment network policy; this release installs no egress
proxy or host firewall. Stronger process/network isolation is follow-up work.

`prepare-env.py` preserves existing values and generates missing
`AGENT_RUNTIME_SERVICE_TOKEN` (workbench host), `AGENT_RUNTIME_ONTOLOGY_TOKEN`
(ontology host), `ONTOMATO_QUERY_SERVICE_TOKEN` (exploration issuer caller) and
`ONTOMATO_QUERY_SIGNING_KEY` (ontology grant signing). Keep `.env` private.
The runtime image includes pinned Python computation packages and combined
Python/npm notices in `/app/licenses/THIRD_PARTY_NOTICES.txt`.

Saved Function/dashboard code using the retired protocol must be converted in
the pre-release data migration. New generators emit `ontomato-python:2`; there
is no compatibility proxy. The traditional MCP calculator and its startup
Python environment remain until traditional ABC cleanup. Public `ask` supports
explicit same-session replies; automatic next-chat-message routing is batch 3.

Compose sets a stable `NODE_ID` for ontology job recovery. If overridden or deployed
with multiple ontology nodes, use a stable unique ID for each node.

## Task trigger email

Set `SMTP_HOST` and the SMTP connection options in `.env` to enable completion and
failure emails. For status-only emails, set `SMTP_PUBLIC_ORIGIN` to the workbench
origin reachable by recipients, such as `https://workbench.example.com`. Use the
scheme, host and port if needed. The workbench path prefix comes from
`PUBLIC_BASE_PATH`. The email opens the specific run in Task triggers and access
follows the workbench's run permissions. Without a valid origin, status-only
emails cannot be sent. Full result or error emails to an address set by the
actual executor require only the SMTP connection settings.

## Gateway migration and reverse proxies

The workbench is at `<origin><PUBLIC_BASE_PATH>/`, and the Manager at
`<origin><PUBLIC_BASE_PATH>/#/ontology`. The default prefix is empty;
for example `/wenshu` has no trailing slash. Prefix segments accept letters,
digits, underscores and hyphens. Each deployment needs its own origin (scheme,
host and port): different path prefixes on one origin do not isolate browser credentials.
The public edition is anonymous. Enterprise login is at `#/login`.

For the first update to the gateway layout, stop this project's Watchtower if enabled,
back up `.env` and the Compose files, obtain the target release’s application images, then stop
only the workbench (`docker compose stop ontomato`) to release its published port.
Copy the new Compose templates into the existing deployment, keep the original `PORT`
and secrets, add `GATEWAY_IMAGE`, and remove `ONTOLOGY_MANAGER_URL`,
`ONTOLOGY_MANAGER_PORT` and `DATARAG_PORT`. Run `prepare-env.py`, pull and `up -d --wait`.
Preserve the existing automatic-update overlay; `up` starts Watchtower again.
Watchtower alone cannot install this new service or change published ports.
The initial migration has downtime and must use a complete application combination.
No database or business volume is replaced by this routing change.

External clients that used port 3005 or 18087 must use the gateway base URL.
The canonical ontology API is `<origin><prefix>/api/data-query`; the public
`<prefix>/ontomato/*` alias remains for older integrations. MCP remains at
`<prefix>/mcp/*` and report downloads at `<prefix>/api/analysis-tasks/*/report/pdf`.
A change of origin requires logging in again in the enterprise edition.
`CARD_BASE_URL` is the browser-reachable prefix the data engine puts in resource links;
if it pointed at `http://<host>:18087`, change it to `<origin><prefix>/api/data-query`.

An existing outer Nginx forwards the entire prefix (including pages, API and MCP)
to the gateway, preserving the prefix. Pass the original Host, X-Forwarded-Host and
X-Forwarded-Proto and configure `TRUSTED_PROXY_CIDR` for that proxy's source network.
Disable response/request buffering, preserve uploads, and use 900s read/send timeouts;
source SSE heartbeats keep otherwise idle business sessions open. The gateway adds no
total deadline; endpoints retain their existing completion/reconnection behavior.
Do not keep an outer Java-to-Node proxy or strip the prefix twice.

If the switch fails, stop the gateway and restore the backed-up templates and image
references before starting the old application combination; keep the database volumes.
Health checks prove HTTP readiness only. Login, permissions, both pages and a streamed
business request still require browser acceptance by the deployment owner.

## Configuration reference

Each installation and major-version deployment includes a complete, commented `.env.example` for the supported site configuration. Required values are marked; uncomment and fill them when starting Compose directly. Keep your existing `.env` when changing releases. New required values, renamed settings, and Compose topology changes are described in that release's notes rather than silently merged into site configuration.

## Upgrade to the unified frontend (5.0)

In the existing deployment directory, back up the active Compose files and `.env`. Keep the previous image digests with the backup for rollback. Pause the project's Watchtower if enabled. Before editing the templates record the retired service's container with `old_manager=$(docker compose ps -aq ontology-manager)`.

Apply the target release’s changes to the base, GHCR and automatic-update Compose files in use. Remove the `ontology-manager` service, its gateway dependency and its update labels. Remove `MANAGER_IMAGE` and Manager-specific container overrides from `.env`. The workbench now reads `ONTOLOGY_INITIAL_ROUTE`. Preserve the site’s port, deployment prefix, project name, image sources, database settings and volumes.

With the new images available, run `docker compose pull --policy always && docker compose up -d --wait`. Open a bookmarked Manager detail and confirm it reaches the same record at its new address. Remove only the recorded container with `[ -z "$old_manager" ] || docker rm -f "$old_manager"`. Keep the previous images until acceptance. To revert this frontend switch, restore the saved configuration and previous image digests and run `docker compose up -d --wait`.

The star chart is retired: the object browser keeps its instance graph and table modes, and old star-chart addresses open the browser. The data engine no longer reads or writes `backend_data/conf/starChart`; the files left there are no longer used and can be deleted.
