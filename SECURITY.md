# Security Policy

## Reporting a vulnerability

Please do **not** report security vulnerabilities in public GitHub issues, discussions, or pull requests.

Report them privately through GitHub: open this repository's **Security** tab and choose **Report a vulnerability**. Please include:

- the OntoPlato version or commit you tested,
- the affected component (Workbench, Data Engine, Agent Runtime, Gateway, Praxis, agent skills, or deployment files),
- steps to reproduce, and the security impact observed.

We will acknowledge your report, keep you updated while we investigate, and credit you in the advisory unless you prefer to remain anonymous.

## Supported versions

OntoPlato is in active preview. Security fixes for the latest release are published on `main`; ongoing development and security fixes in progress happen on `develop`.

## Deployment security boundaries

In a standard Docker Compose deployment ([`deploy/docker-compose.yml`](deploy/docker-compose.yml)):

- Only the **Gateway** exposes an external HTTP port (`PORT`, default `3000`); PostgreSQL binds to `127.0.0.1` by default, and internal services (`datarag`, `data-agent`, `agent-runtime`, `praxis`) communicate over the private Docker network only.
- Internal endpoints such as `/internal/*` (including identity plugin assertion callbacks) must never be exposed through the public gateway.
- `.env` contains sensitive runtime secrets, database credentials, and authentication salts (`ONTOMATO_AUTH_SALT`, `SA_TOKEN_JWT_SECRET`, `ONTOMATO_MODEL_RUNTIME_TOKEN`); keep it at `0600` permissions and never commit or share it.
- Reports demonstrating authentication bypass, cross-domain privilege escalation, sandbox escape, secret leakage, or unauthorized access to internal endpoints are in scope.
