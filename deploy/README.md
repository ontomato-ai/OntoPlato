# OntoPlato Docker Compose Deployment Files

[English](README.md) | [简体中文](README.zh-CN.md)

This directory contains the Docker Compose orchestration files, environment template, PostgreSQL initialization script, secret-generation and sandbox-preflight scripts, and plugin configuration template for deploying OntoPlato.

## Files

| File | Purpose |
| --- | --- |
| `docker-compose.yml` | Main Compose stack (`postgres`, `data-engine`, `agent-runtime`, `workbench`, `gateway`, and the optional `praxis` profile). |
| `docker-compose.registry.yml` | Registry overlay that pulls all application images explicitly from a container registry (`IMAGE_REGISTRY`, defaulting to `ghcr.io/ontomato-ai`). |
| `docker-compose.autoupdate.yml` | Optional Watchtower overlay for automatic application image updates (recommended for dev/test only). |
| `.env.example` | Environment variable reference template; copy to `.env` before deployment. |
| `initdb.sh` | First-run PostgreSQL initialization script that creates `DATA_ENGINE_DB` (default `ontoplato_engine`). |
| `prepare-env.py` | Generates missing internal runtime, authentication and DataGov shared secrets in `.env` while preserving existing values, and invokes the `agent-runtime` sandbox preflight (`--sandbox-preflight`). |
| `runtime_policy.py` | Helper module used by `prepare-env.py` to load the `agent-runtime` host AppArmor/SELinux policy and verify Compose security settings. |
| `identity-plugins.example.yaml` | External identity plugin registry template (used with `backend_data/identity-plugins/<plugin-id>/`). |

## Documentation

All deployment, configuration, and operations procedures are maintained under `docs/en/`:

- [Install OntoPlato](../docs/en/deployment/install.md) — prerequisites, first-time Docker Compose deployment, and initial setup
- [Configure OntoPlato](../docs/en/deployment/configuration.md) — `.env` settings, secret custody, optional services, and domain configuration
- [Operations](../docs/en/deployment/operations.md) — version checks, logs, backups, and upgrades
- [Data adapter plugins](../docs/en/capabilities/data-adapter-plugins.md) — installing external data source adapters
- [Identity plugin development and installation](../docs/en/identity-plugins/development-and-install.md) — installing and configuring external identity plugins
