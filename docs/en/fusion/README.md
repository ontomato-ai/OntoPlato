# DataGov integration

DataGov provides a governance workbench and a data synchronization entry as a platform application. This page explains application visibility, data isolation, and deployment verification for operators.

- In the Gewu project configured with `GEWU_NATIVE_PROJECT_ID`, publishing and sync use only the OntoPlato native instance target. The sync page no longer auto-creates PostgreSQL / MySQL database targets from platform datasources or copies target database passwords into the sync engine; legacy direct targets are disabled for that project. Projects without a native instance keep the existing platform-datasource target discovery.

## Application and permissions

- Open the Data Governance application from the workbench. Application entry and panel grants are configured per platform domain.
- Application visibility does not grant access to a governance project. The governance service isolates data through the platform-domain-to-project binding.
- The sync engine runs in host mode and reads the runtime context required for publishing from the governance backend.

## Per-domain platform model inference

- In fusion mode, model credentials and default model settings are managed exclusively per domain under **System settings → Model configuration**; Metron does not copy plaintext keys or maintain a separate global model list.
- `datagov-backend` and `datagov-worker` resolve the verified platform domain from project ownership and call `agent-runtime`'s inference-only per-domain endpoints (authenticated by `DATAGOV_MODEL_INFERENCE_TOKEN`) for the domain's default chat and embedding models. Changes or key rotations in platform settings take effect on the next request without restarting services, with strict domain isolation.
- When a domain has no platform default model configured, members who hold platform model-configuration management access see a link to **System settings → Model configuration**; members without that permission see a prompt to contact their domain administrator with no broken navigation button.

## Modeling, publishing and syncing instances

In GeWu chat, ask the modeling assistant to check object identity, field mappings and relationships in the current draft. For a new object with one unambiguous table and a declared physical primary key, all key fields in their declared order can form a stable identifier. Identifiers from different channels are not automatically interchangeable. Confirm the cross-source matching rule first. Semantic-only and deferred relationships remain in the definition and do not write instance foreign keys.

**Publish ontology to OntoPlato** updates JSONRule from the saved draft. It does not require a formal GeWu version or dispatch instance data. **Data publishing** is separate. For the OntoPlato native instance target, select an explicitly published version that passed validation. Only manual full sync is supported. When the run starts, the native target applies approved explicit migrations (for rename/type changes) and materialization (missing tables, nullable columns and n:n bridge tables), then calls the internal batch endpoints for object/relation upsert and exact delete. Do not substitute an ordinary database target for an unbound, unverified or unapproved native target.

Native writes are disabled by default. Administrators must configure the same project in DataGov and the sync service, pin the isolated PostgreSQL destination actually used by the project domain in the sync service, and approve the specific plan in DataGov. Besides object fields, relationships and primary keys, `GEWU_NATIVE_APPROVAL.migrations` must list each explicit object/attribute rename or column type change; each migration request carries one explicit operation. For n:n relationships whose join fields are not object primary keys, `GEWU_NATIVE_APPROVAL.edge_keys` must declare the source/target join fields and types. A successful read-only connection check is not permission to write a batch. Recheck after changes to domain configuration, version or mappings.

## Deployment and verification

1. Follow [Install OntoPlato](../deployment/install.md) to deploy the platform, append `deploy/docker-compose.datagov.yml` to `COMPOSE_FILE` in `.env`, and run `python3 deploy/prepare-env.py .env`. Missing DataGov and platform shared secrets, including `ONTOMATO_QUERY_SERVICE_TOKEN`, are generated while existing values are preserved. Internal DataGov/sync URLs and PostgreSQL connection URLs are derived by the overlay. Start the governance backend, workers, Redis, and sync engine. The standard `Images` pipeline builds `ontoplato-data-gov-api`, `ontoplato-sync-engine`, and `ontoplato-data-gov-dag`. The DAG worker uses the sync-engine source with Node 24 and JDK 21. Governance and sync UI bundles are packaged inside `ontoplato-data-gov-api`.
2. Metron (`app-datagov-workbench`) is a built-in platform application: its application declaration and built-in panel ship with the images, and Data Engine reconciles them into the application catalog and domain defaults at startup (no manual application registration or database grant patch is needed). Open Metron as a member of any domain, verify that it resolves to that domain's governance project, and send a test message after configuring the domain's default model.
3. Verify the sync engine health and host mode (`http://datagov-sync-api:19081/health` and `/runtime-mode` on the internal network), confirm that the sync UI loads and the release worker processes batches, and check `docker compose ps` to ensure `datagov-backend`, `datagov-worker`, `datagov-sync-api`, `datagov-sync-worker`, `datagov-sync-dag`, and `datagov-redis` are healthy.

## Upgrading existing 5.0 fusion deployments

- **Core deployments without `deploy/docker-compose.datagov.yml`**: unaffected; no `.env` or Compose changes are required.
- **Existing 5.0 deployments with `deploy/docker-compose.datagov.yml` enabled**: **updating images alone does not connect Metron to platform models** (Metron will display a runtime-unconfigured notice). Minimal upgrade steps:
  1. Update `deploy/docker-compose.datagov.yml`.
  2. Run `python3 deploy/prepare-env.py .env` to fill missing DataGov secrets (including `DATAGOV_MODEL_INFERENCE_TOKEN`) while preserving existing values.
  3. Recreate the affected services: `docker compose up -d --wait agent-runtime datagov-backend datagov-worker` (alongside updating `workbench` and `data-engine` images).
  4. When upgrading from `v5.0.0-rc.43` to `v5.0.0-rc.44`, apply the new `deploy/docker-compose.datagov.yml` and recreate `datagov-sync-dag`: it now pulls the published `ontoplato-data-gov-dag` image and carries the Watchtower scope label, so sites no longer build it locally and later `rc` updates replace it together with the other governance containers.
