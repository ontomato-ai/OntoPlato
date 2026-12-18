# DataGov integration

DataGov provides a governance workbench and a data synchronization entry as a platform application. This page explains application visibility, data isolation, and deployment verification for operators.

## Application and permissions

- Open the Data Governance application from the workbench. Application entry and panel grants are configured per platform domain.
- Application visibility does not grant access to a governance project. The governance service isolates data through the platform-domain-to-project binding.
- The sync engine runs in host mode and reads the runtime context required for publishing from the governance backend.

## Deployment and verification

1. Follow [Install OntoPlato](../deployment/install.md) to deploy the platform, then append `deploy/docker-compose.datagov.yml` to `COMPOSE_FILE` in `.env` with the required shared secrets and databases to start the governance backend, worker, Redis, and sync engine (`ontoplato-data-gov-api` and `ontoplato-sync-engine` are built by the standard `Images` pipeline, with both governance and sync UI bundles packaged inside `ontoplato-data-gov-api`).
2. Metron (`app-datagov-workbench`) is a built-in platform application: its application declaration and built-in panel ship with the images, and Data Engine reconciles them into the application catalog and domain defaults at startup (no manual application registration or database grant patch is needed). Open Metron as a member of any domain and verify that it resolves to that domain's governance project.
3. Verify the sync engine health and host mode (`http://datagov-sync-api:19081/health` and `/runtime-mode` on the internal network), confirm that the sync UI loads and the release worker processes batches, and check `docker compose ps` to ensure `datagov-backend`, `datagov-worker`, `datagov-sync-api`, `datagov-sync-worker`, and `datagov-redis` are healthy.
