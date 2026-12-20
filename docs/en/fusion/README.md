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

## Gewu built-in integration status

As of 2026-12-20, the Gewu built-in integration is still incomplete. Agent, Skill, session-draft, and panel-bridge code on the branch is a development candidate. Source code, successful candidate staging, or passing unit tests do not prove that the platform catalog has registered the resources or that a deployed environment has loaded them.

| Integration point | Open work | Completion evidence |
| --- | --- | --- |
| Built-in Gewu Agent and Skills | Verify that standard product initialization and upgrade register the Agent and load its built-in Skills, and that sessions use the platform-configured default model. Do not alter shared Agents. | Read back Agent type, visibility, model selection, and loaded Skills in clean-install and upgrade environments, then verify a real session. |
| Application, component, projection, and panel | Local candidate resources alone do not prove admission to the platform's standard built-in catalog; domain visibility does not mean built-in status or read-only permissions. | Register through the official platform resource catalog, read back type, sharing scope, and permissions, and verify loading from an authorized application entry. |
| AI modeling operations and session drafts | Confirm that controlled calls reuse the platform's existing Function, Action, and authorization path; verify that an AI-produced session draft is project-bound, readable by the right canvas, and isolated from the formal workspace and ontology writes. | Record the named operation, caller identity, project scope, draft revision, and refresh readback. Do not describe an operation as an existing platform Function/Action or a formal model save without evidence. |
| 155 runtime environment | Local code does not prove that the 155 application entry, governance API, Agent service, and Worker run the same version. Do not add a missing environment variable before confirming its purpose. | Through protected access, verify service versions, health, Worker heartbeat, actual entry permissions, and failure causes; after changes, restart affected services and verify with the current signed-in identity. |
| Publishing and synchronization | Formal publishing/rollback and end-to-end data synchronization still require separate verification of actual permissions, registered operations, execution identity, and an approved isolated target. | Keep read-only and isolated-contract evidence separate. Without authorization, do not write to the formal ontology or business target, and do not treat UI revisions as ontology business versions. |

Until this evidence is complete, report the integration as “in progress”; candidate code, simulated responses, or a single health check are not completion evidence.
