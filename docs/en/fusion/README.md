# DataGov integration

DataGov provides a governance workbench and a data synchronization entry as a platform application. This page explains application visibility, data isolation, and deployment verification for operators.

- Opening data sync automatically ensures a database target from the current platform datasource, so no initial Add target click is required; when adding a PostgreSQL / MySQL target, the form also automatically reads the current platform datasource from `business_config` (single adapter or multi-source), prefilling host, port, database, schema and user and supplying the password server-side. There is no need to re-enter the database connection in the sync page; sync-engine reads the shared platform database via `PLATFORM_DATABASE_URL`.

## Application and permissions

- Open the Data Governance application from the workbench. Application entry and panel grants are configured per platform domain.
- Application visibility does not grant access to a governance project. The governance service isolates data through the platform-domain-to-project binding.
- The sync engine runs in host mode and reads the runtime context required for publishing from the governance backend.

## Per-domain platform model inference

- In fusion mode, model credentials and default model settings are managed exclusively per domain under **System settings → Model configuration**; Metron does not copy plaintext keys or maintain a separate global model list.
- `datagov-backend` and `datagov-worker` resolve the verified platform domain from project ownership and call `agent-runtime`'s inference-only per-domain endpoints (authenticated by `DATAGOV_MODEL_INFERENCE_TOKEN`) for the domain's default chat and embedding models. Changes or key rotations in platform settings take effect on the next request without restarting services, with strict domain isolation.
- When a domain has no platform default model configured, members who hold platform model-configuration management access see a link to **System settings → Model configuration**; members without that permission see a prompt to contact their domain administrator with no broken navigation button.

## Deployment and verification

1. Follow [Install OntoPlato](../deployment/install.md) to deploy the platform, then append `deploy/docker-compose.datagov.yml` to `COMPOSE_FILE` in `.env`. Run `python3 deploy/prepare-env.py .env`: missing `DATAGOV_ASSERTION_SECRET`, `DATAGOV_SECRET_KEY`, `DATAGOV_ENCRYPTION_KEY`, `DATAGOV_SYNC_INTERNAL_TOKEN` and `DATAGOV_MODEL_INFERENCE_TOKEN` are generated automatically while existing values are preserved. Internal DataGov/sync URLs and PostgreSQL connection URLs are derived by the overlay from existing settings and need no manual values. Start the governance backend, worker, Redis and sync engine (`ontoplato-data-gov-api` and `ontoplato-sync-engine` are built by the standard `Images` pipeline, with both governance and sync UI bundles packaged inside `ontoplato-data-gov-api`).
2. Metron (`app-datagov-workbench`) is a built-in platform application: its application declaration and built-in panel ship with the images, and Data Engine reconciles them into the application catalog and domain defaults at startup (no manual application registration or database grant patch is needed). Open Metron as a member of any domain, verify that it resolves to that domain's governance project, and send a test message after configuring the domain's default model.
3. Verify the sync engine health and host mode (`http://datagov-sync-api:19081/health` and `/runtime-mode` on the internal network), confirm that the sync UI loads and the release worker processes batches, and check `docker compose ps` to ensure `datagov-backend`, `datagov-worker`, `datagov-sync-api`, `datagov-sync-worker`, and `datagov-redis` are healthy.

## Upgrading existing 5.0 fusion deployments

- **Core deployments without `deploy/docker-compose.datagov.yml`**: unaffected; no `.env` or Compose changes are required.
- **Existing 5.0 deployments with `deploy/docker-compose.datagov.yml` enabled**: **updating images alone does not connect Metron to platform models** (Metron will display a runtime-unconfigured notice). Minimal upgrade steps:
  1. Update `deploy/docker-compose.datagov.yml`.
  2. Run `python3 deploy/prepare-env.py .env` to fill missing DataGov secrets (including `DATAGOV_MODEL_INFERENCE_TOKEN`) while preserving existing values.
  3. Recreate the affected services: `docker compose up -d --wait agent-runtime datagov-backend datagov-worker` (alongside updating `workbench` and `data-engine` images).
