# AGENTS

This repository owns the OntoPlato platform distribution: multi-domain identity and governance, identity plugin SDK and standard LDAP plugin, application assembly, additional data adapters, Praxis workflow runtime, and Docker Compose deployment definitions. Core ontology capabilities live in the sibling `../ontomato` repository (`ontomato-ai/Ontomato`); do not duplicate core source code or add reverse dependencies into `../ontomato`.

## Repository & Workspace Conventions

- Place this repository alongside `../ontomato` in the same parent directory. The paired core commit is recorded in `scripts/ci-public-pin`.
- Combined builds consume the selected local checkouts of both repositories without implicitly pulling or switching branches.
- Never commit real credentials, `.env` files (other than `.env.example`), `.secrets/`, or runtime data.
- Keep `main` and `develop` clean; run relevant typechecks and unit tests before submitting changes.

## Deployment & Documentation Layout

- `deploy/` — Docker Compose definitions (`docker-compose.yml`, `docker-compose.registry.yml`, `docker-compose.autoupdate.yml`, `docker-compose.plugins.example.yml`), environment template (`.env.example`), initialization SQL (`initdb.sql`), secret preparation script (`prepare-env.py`), and quick-start (`README.md`).
- `docs/` — Authoritative bilingual documentation for operators and AI agents (`docs/README.md`).
