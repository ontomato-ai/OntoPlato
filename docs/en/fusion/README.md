# DataGov integration

DataGov provides a governance workbench and a data synchronization entry as a platform application. This page explains application visibility, data isolation, and deployment verification for operators.

## Application and permissions

- Open the Data Governance application from the workbench. Application entry and panel grants are configured per platform domain.
- Application visibility does not grant access to a governance project. The governance service isolates data through the platform-domain-to-project binding.
- The sync engine runs in host mode and reads the runtime context required for publishing from the governance backend.

## Deployment and verification

1. Follow [Install OntoPlato](../deployment/install.md) to deploy the platform, then use the [fusion deployment guide](../../../deploy/fusion/README.md) to configure governance operations and the sync engine.
2. Use the guide to provision application entries and panel grants for each new domain. Open the workbench as an actual member of the target domain and verify that it opens the corresponding governance project.
3. Check the sync engine health and host mode, and confirm that the release worker processes batches. For connectivity problems before rollout, see the [network checklist](../../architecture/fusion/2026-12-09-deployment-network-checklist.md) (Chinese).

Historical designs, integration notes, and unimplemented proposals are kept in the [fusion architecture records](../../architecture/fusion/README.md) (Chinese). Do not use them in place of the deployment procedure.
