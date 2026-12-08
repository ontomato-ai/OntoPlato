# Services

Services in this directory are **reused external runtimes**, not platform capabilities. They run out of process, are reached only through an explicit contract, and are never imported by `packages/`.

Admission rules: `docs/architecture/2026-12-08-repository-layout-and-admission-rules.md`.

| Service | Role | Boundary | Retirement |
| --- | --- | --- | --- |
| `sync-engine/` | Release execution: frozen plan in, batches/tasks/receipts out; leases, retries, resume, target adapters | Internal network only. No browser route, no user session. Calls arrive from the workbench server over loopback or a Unix socket | Stays as long as release execution is not a platform capability. If it ever becomes one, its source moves into `packages/` and this entry is removed |

## Adding a service

1. Create `services/<name>/README.md` stating why it cannot be a platform capability, its input/output contract, its network position, who owns it, and when it retires.
2. Add a row to the table above.
3. Keep its build unit self-contained (`backend/`, `frontend/`) and never import platform packages.
