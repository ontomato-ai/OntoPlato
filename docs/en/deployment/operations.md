# Operations

Read this page to verify the running version, inspect service and run logs, back up data, publish or restore configuration between domains, or update an existing deployment.

## Check the version, logs, and backups

- **Check the current version and resource monitoring**: sign in as `superAdmin` and open **Super Admin Console → System monitoring** to view the running version number and build ID at the top (or read `ONTOMATO_VERSION` in the deployment directory's `.env`), as well as resource usage and data-engine process status (domain administrators see the same resource view under **System settings → Logs and monitoring → System monitoring**). Note: system monitoring collects output from OS commands read inside `data-engine`'s runtime environment (on Linux it prefers `top`, `free`, and `df`, falling back to JVM metrics for some items when unavailable); in container deployments these readings depend on container isolation views and should not be treated directly as total host capacity or exact container cgroup quotas. View change history under **System settings → Logs and monitoring → Audit log**.
- **Investigate a data Q&A or agent run**: open **Operations diagnosis → Turn evidence**, provide the turn number, run ID (or correlation ID), and approximate time of the problematic round, pull up messages, logs, and artifacts first, and pinpoint the first failure with clear evidence—see [Diagnose a run](../capabilities/agents-and-skills.md#diagnose-a-run).
- **Check logs by time and service**: open **Operations diagnosis → Live logs** in the UI. If a service itself fails to start or you need container status from the host, switch to the deployment directory and run `docker compose ps` and `docker compose logs --tail 100`.
- **Routine backup scope**: a complete instance backup must capture, at the same point in time, all PostgreSQL databases—including the platform main database `POSTGRES_DB` (default `ontoplato`), the data-engine database `DATA_ENGINE_DB` (default `ontoplato_engine`), and **the runtime database when `AGENT_RUNTIME_DATABASE` is configured as a separate database**—together with `.env` containing the original salt and model encryption token (`ONTOMATO_AUTH_SALT`, `ONTOMATO_MODEL_RUNTIME_TOKEN`; see [Safeguard and back up authentication secrets](configuration.md#safeguard-and-back-up-authentication-secrets)), persistent mount directories (`./backend_data`, `./frontend_data`, `./agent_runtime_data`—including runtime workspaces and worker UID state), and the Compose files actually in use.

<a name="publish-and-restore-domain-configuration"></a>

## Publish, back up, and restore domain configuration

To synchronize configuration between different domains on the **same ontology service instance** (for example, exporting from a production domain to a test domain for governance and publishing back to production after acceptance), or to roll a target domain's configuration back to an earlier state from a backup, use `skills/en/ontoplato-domain-config/SKILL.md` in this repository.

The configuration package (format 4; format 3 packages exported by 5.0 still import, with no derived user attribute definitions) covers a fixed set of 21 domain governance tables: raw ontology definitions, actions, packaged functions, published MetricViews and their preset parameter groups, business knowledge and existing vectors, organization tree and positions, members and assignments, roles and permission policies, row/column rules, management operation and entry grants, organization sharing scopes, permission user attributes, and derived user attribute definitions (workflow-generated metrics along with their preset parameter groups and dedicated functions, plus functions registered by product operations, are excluded by default; these retained assets in the target domain remain untouched on import). Underlying databases, business data, data source connections, model configurations, agents, external MCP servers, domain custom skills, task triggers, and user history are not included in the package and must be managed and backed up separately.

### Publish an accepted domain configuration

1. **Check prerequisites**: confirm that the source and target domains are on the same service instance using the exact same canonical service URL, that both have built-in domain administrator credentials and identical vector configuration (endpoint, model, and dimensions) in the **Ready** state (vectors in the package are moved directly without recomputation), coordinate pausing governance edits and background jobs in both source and target domains during publication, and confirm the target domain authorized to be overwritten—see the run conditions in `ontoplato-domain-config`.
2. **Export and import the configuration package**: export a package from the accepted source domain, then import it into the target domain following the steps in `ontoplato-domain-config`. Before importing, the backend runs a **full precheck** inside a rollback-only transaction through the exact same ownership validation path as a formal import (any unknown column, invalid field, or constraint violation in any table rejects the entire package with table name and row number; precheck duration being close to formal import duration is by design). Once precheck passes, the script automatically saves a backup of the target domain's current configuration before performing the replacement. Use a brand-new filename for every export, backup, and report, safeguard them as `0600` private files, and never edit packages by hand or mix data across domains.
3. **Verify the report and test**: during cross-domain publication, the backend assigns new IDs to all single-ID assets in the package (including `metric_view_binding` preset parameter groups) and rewrites references; existing accounts, members, passwords, and API keys in the target domain remain unchanged (the source domain's built-in administrator is not added to the target domain; new accounts not present in the target are created as regular accounts without default passwords). After import completes, open the report to check the target domain, row counts written per table, grant change details, and the old-to-new asset ID mapping (`idMap`—any external caller referencing assets directly by ID must update its references per the report). Then verify representative ontology reads in the target domain, check effective grants, and confirm existing API keys still work.

### Restore from a target-domain backup

**Important: restoring rolls all domain configuration covered by the package back to the state at the moment of the backup.** Permissions granted after the backup are revoked, and configurations added or modified afterward are deleted or reverted; business data and connection configurations must be coordinated separately.

You must use a backup file generated from the **same domain** (cross-service or cross-domain backups are rejected), and specify an unused filename for the pre-restore backup generated automatically before restoring. Same-domain restore preserves original object IDs and aligns policies, roles, and grants to the backup timestamp (grants present in the backup but missing now are restored; grants added after the backup are removed; if a grant in the backup referencing a retained asset is no longer valid because that asset was deleted, it is skipped and listed individually in `skippedGrants` in the report). After completion, review grant changes and skipped items in the report first, then re-verify the target domain's effective permissions. If submission times out or ends in an unknown state, **stop immediately and read the target domain's actual state first**—never retry blindly or auto-reimport the backup; see `ontoplato-domain-config`.

<a name="update-deployment"></a>

## Update the deployment

### Update by pulling new images manually (recommended for production updates within 5.0)

> **Scope note**: this section applies only to **updates within the 5.0 release family**, and **does not apply to cross-major upgrades from 4.1.x (such as 4.1.9) to 5.0**. Upgrading from 4.1.x to 5.0 involves structural migrations across metrics, permission policies, and legacy data that cannot be completed merely by keeping old database names, swapping images, or running the schedule upgrade tool alone—you must use the matching offline full delivery bundle and companion upgrade tooling.

1. **Back up the site**: capture a complete backup per "Routine backup scope" above covering all PostgreSQL databases (including an independent `AGENT_RUNTIME_DATABASE` if configured), `.env` containing `ONTOMATO_AUTH_SALT` and `ONTOMATO_MODEL_RUNTIME_TOKEN` (see [Safeguard and back up authentication secrets](configuration.md#safeguard-and-back-up-authentication-secrets)), active Compose files, and persistent mount directories, and note the current image digests of every application container for rollback if needed.
2. **Review configuration and orchestration changes**: check `docker-compose.yml` (plus overlay Compose files and `initdb.sh`) and `.env.example` against the target version's release notes; if the release changes service names, network names, or environment wiring, update your Compose files accordingly. **Do not overwrite your existing `.env` with the new `.env.example`**; edit only `ONTOMATO_VERSION` (and any manually pinned `*_IMAGE` variables) in the original `.env` to the target version and add any newly required settings. If you are updating an **already upgraded 5.0 instance** that retained historical default volume and database names (`COMPOSE_PROJECT_NAME=data-agent-v4`, `POSTGRES_USER=data_agent`, `POSTGRES_DB=data_agent`, `DATA_ENGINE_DB=datarag`), keep those original names in `.env` when updating orchestration so it continues mounting the existing volumes and databases.
3. **Populate secrets, pull images, and restart**: in the deployment directory, run in order:

   ```bash
   python3 prepare-env.py .env
   docker compose pull
   python3 prepare-env.py .env --sandbox-preflight
   docker compose up -d --wait
   ```

   - `prepare-env.py .env` generates values only for newly added runtime secrets without overwriting existing secrets in `.env`.
   - `agent-runtime` checks the host sandbox policy on every startup; after updating images or changing host policy, always run `--sandbox-preflight` to refresh policy files before `up`.
4. **Verify**: once `docker compose up -d --wait` returns, open the original access address, confirm as `superAdmin` under **Super Admin Console → System monitoring** that the version has switched, then verify sign-in, permissions, and common queries with a business account (health checks passing do not replace functional verification).

If the current instance still has legacy schedules (`platform_task` / `trigger_def`) and needs to move to unified task triggers, run the one-time cutover in [Upgrade existing schedules to unified task triggers](platform-schedules-upgrade.md) before starting the new stack.

### Optional automatic updates (recommended for development and test environments only)

To let a development or test instance automatically follow a moving image tag (such as `dev`, `rc`, or `latest`), overlay `deploy/docker-compose.autoupdate.yml` from this repository:

1. In the deployment directory's `.env`, set `ONTOMATO_VERSION` to `dev` (daily `develop` build), `rc` (release-candidate build), or `latest` (latest formal release), and ensure no individual `*_IMAGE` variable is pinned to an older version.
2. Set `COMPOSE_FILE` in `.env` to append `docker-compose.autoupdate.yml` (for example `COMPOSE_FILE=docker-compose.yml:docker-compose.autoupdate.yml`), then run `docker compose up -d`.

Notes:

- **Replaces container images only—does not sync orchestration or configuration**: Watchtower only pulls and replaces application images using each container's existing configuration; it does **not** sync changes to `docker-compose.yml` (or overlays and `initdb.sh`) or `.env`, does not refresh host sandbox policies, and does not enable newly added optional services (such as `praxis`).
- **Update manually across releases with orchestration or `.env` changes**: whenever Release Notes specify that orchestration files or `.env` must be updated, **perform the manual update steps above together with Compose files and `.env` (including rerunning `python3 prepare-env.py .env` and `--sandbox-preflight` as needed)**; never rely on automatic updates to cross releases that introduce Compose or configuration changes, or services may fail to start or behave abnormally due to missing services, environment variables, or runtime secrets.
- **Scope and rollout behavior**: this overlay starts a Watchtower container scoped to the Compose project name (`COMPOSE_PROJECT_NAME`) using the upstream official image `nickfedor/watchtower:1.23.1` by default (if direct pulls are slow or blocked on your network, configure a Docker registry mirror or override `WATCHTOWER_IMAGE` in `.env`). It periodically checks whether application image tags point to new digests, automatically pulls updates, recreates application containers with existing settings, and cleans up old images while **never touching `postgres`**. Application containers recreate independently with no guarantee of atomic simultaneous cutover; production environments should always update manually with pinned versions.
