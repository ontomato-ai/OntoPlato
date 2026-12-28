# Services

Services in this directory are **reused external runtimes**, not platform capabilities. They run out of process, are reached only through an explicit contract, and are never imported by `packages/`.

Admission rules: `docs/architecture/2026-12-08-repository-layout-and-admission-rules.md`.

| Service | Role | Boundary | Retirement |
| --- | --- | --- | --- |
| `data-gov-api/` | Governance business backend: projects, ontology, knowledge, mapping, quality and its AI runtime | Internal network only; the platform exposes authorized proxy reads and keeps the domain/application gate | Retires once those capabilities are platform objects and reads |
| `sync-engine/` | Release execution: frozen plan in, batches/tasks/receipts out; leases, retries, resume, target adapters | Internal network only. No browser route, no user session. Calls arrive from the workbench server over loopback or a Unix socket | Stays as long as release execution is not a platform capability. If it ever becomes one, its source moves into `packages/` and this entry is removed |
| `taxis/` | Taxis team: goal-driven planning, delegation and evidence-based acceptance | Private command and receipt API, independent PostgreSQL ledger and read-only views | Retire after migrating active commitments and decision history to a successor |

## Adding a service

1. Create `services/<name>/README.md` stating why it cannot be a platform capability, its input/output contract, its network position, who owns it, and when it retires.
2. Add a row to the table above.
3. Keep its build unit self-contained (`backend/`, `frontend/`) and never import platform packages.
