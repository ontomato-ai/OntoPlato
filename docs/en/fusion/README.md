# DataGov integration

DataGov provides a governance workbench and a data synchronization entry as a platform application. This page explains application visibility, data isolation, and deployment verification for operators.

## Application and permissions

- Open the Data Governance application from the workbench. Application entry and panel grants are configured per platform domain.
- Application visibility does not grant access to a governance project. The governance service isolates data through the platform-domain-to-project binding.
- The sync engine runs in host mode and reads the runtime context required for publishing from the governance backend.

## Deployment and verification

1. Follow [Install OntoPlato](../deployment/install.md) to deploy the platform, then append `deploy/docker-compose.datagov.yml` to `COMPOSE_FILE` in `.env` with the required shared secrets and databases to start the governance backend, worker, Redis, and sync engine (`ontoplato-data-gov-api` and `ontoplato-sync-engine` are built by the standard `Images` pipeline, with both governance and sync UI bundles packaged inside `ontoplato-data-gov-api`).
2. Register the governance panel and application from `applications/data-governance/` through the platform application APIs and grant domain access via platform permissions (do not patch database authorization tables manually). Open the workbench as a member of the target domain and verify that it resolves to the associated governance project.
3. Verify the sync engine health and host mode (`http://datagov-sync-api:19081/health` and `/runtime-mode` on the internal network), confirm that the sync UI loads and the release worker processes batches, and check `docker compose ps` to ensure `datagov-backend`, `datagov-worker`, `datagov-sync-api`, `datagov-sync-worker`, and `datagov-redis` are healthy.

## Default application and model configuration

- Metron (`app-datagov-workbench`) is a default platform rail application: new platforms get it from `RailDefaults.FACTORY_APPLICATIONS`, while domains with a customised default list receive it through `deploy/fusion/ensure_datagov_app.sql` without losing the administrator's order. Older platforms also use `rail=top` and `sort=46` on the application row.
- Governance model entries are projected from `agent_runtime.model_settings`: default, lightweight (falling back to the default) and embedding models are synchronised into governance `llm_configs` by `scripts/fusion/project_platform_model.py`. The cron env file must use `export KEY=value` and export a PATH containing node/docker (cron starts with a minimal PATH); install it with `scripts/fusion/install_model_sync.sh`.
