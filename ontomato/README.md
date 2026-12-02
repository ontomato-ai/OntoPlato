# Ontomato Core (`ontomato/`)

This directory contains the Ontomato core engine inside the unified **OntoPlato** repository (`workbench-server`, `agent-runtime`, `data-engine-core`, `gateway`, open data adapters, Apps SDK, and core UI packages).

- **Installation & Usage**: see the repository root [`README.md`](../README.md) ([简体中文](../README.zh-CN.md)) and [`docs/`](../docs/README.md).
- **Agent Skills**: all 20 built-in `ontoplato-*` skills live in the repository root [`skills/`](../skills/README.md) (`skills/zh/` and `skills/en/`, Node.js 24+): install with `npx skills add https://github.com/ontomato-ai/OntoPlato/tree/main/skills/en --skill <ontoplato-*>` (English) or `npx skills add https://github.com/ontomato-ai/OntoPlato/tree/main/skills/zh --skill <ontoplato-*>` (Chinese), or browse all 20 built-in skills and export complete skill ZIPs (including offline PPT rendering dependencies) in **Ontology manager → Capabilities → Skill**.
- **License**: this entire repository—including `ontomato/`—is licensed under the modified Apache License 2.0 in the repository root [`LICENSE`](../LICENSE) and [`NOTICE`](../NOTICE).
- **Contributing & Security**: see the repository root [`CONTRIBUTING.md`](../CONTRIBUTING.md) and [`SECURITY.md`](../SECURITY.md).
- **Developer Notes**: see [`docs/en/deployment/development.md`](../docs/en/deployment/development.md).
