# DataGov fusion deployment

Use these scripts to configure model projection, the sync release worker, and the DataGov application entry. Keep deployment-specific values in an environment file rather than in the scripts.

| Component | Purpose |
| --- | --- |
| `sync_platform_models.sh` and cron | Project `agent_runtime.model_settings` into the governance model configuration. |
| `ensure_sync_worker.sh` | Ensure the worker that processes release batches is running. |
| `ensure_datagov_app.sql` | Provision domain-scoped application entry and panel grants. |

## Install runtime operations

From the repository root, copy the example and set the platform and governance URLs, Docker socket and network, PostgreSQL container, and operations directory for your deployment:

```bash
cp deploy/fusion/fusion.env.example deploy/fusion/fusion.env
sudo bash deploy/fusion/install_fusion_ops.sh --env deploy/fusion/fusion.env --dry-run
```

After reviewing the dry run, repeat the command without `--dry-run`. The installer copies operations scripts into `OPS_DIR`, ensures the release worker is running if `ENSURE_WORKER=true`, and installs `/etc/cron.d/ontoplato-model-sync` if `MODEL_SYNC_CRON` is nonempty. It stores cron credentials separately in a root-only environment file. The execution worker image must match the governance backend version and use the same `PLATFORM_MEMBERS_URL`, `PLATFORM_ASSERTION_SECRET`, and `REDIS_URL`.

When the platform database and governance stack run on different Docker daemons, set `DOCKER_HOST_VALUE` for the governance stack and supply a `DOCKER_CLI` wrapper that can reach platform PostgreSQL.

## Provision the application entry

Run `ensure_datagov_app.sql` against platform PostgreSQL to register the Data Governance product application and provision its entry and panel grants. Run it again after creating a domain. The governance service still isolates data using the `config.platform_domain_id` project binding.

## Install the sync engine

The sync engine supports host mode only. Set the image, networks, shared internal token, and sync database URL in a copy of the environment template:

```bash
cp deploy/fusion/sync-engine.env.example deploy/fusion/sync-engine.env
bash deploy/fusion/install_sync_engine.sh --env-file deploy/fusion/sync-engine.env
```

- `MAIN_BACKEND_API_BASE` points to the governance backend that provides runtime lineage and semantics.
- The installer reads the source database URL from the governance backend container. It recreates the API and worker containers without removing databases or volumes. Do not set `DATA_SYNC_CONTEXT_MODE=offline`.
- Configure data sources per platform domain and add synchronization targets in the DataGov UI. The installer does not create either.

## Verify

Confirm that the sync engine installer reports a healthy API running in host mode and that the release worker is running. If model projection is configured, inspect `model-sync.log` in `OPS_DIR/logs`. Open Data Governance as a member of the target domain and verify that the application resolves to the associated project.
