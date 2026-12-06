---
name: ontoplato-demo
description: Guide the OntoPlato manufacturing sample experience, explain its data, ontology, metrics, reports, dashboards and application, and adapt the sample to the user's business. Use for sample exploration or migration, not as a replacement for production analysis skills.
---

# Sample experience and migration

Determine whether the user is exploring the manufacturing sample or adapting it to their business. Use only the authorized instance and domain; never carry developer test addresses or credentials into the user's environment.

## Explore the sample

The repository's `examples/manufacturing/install.mjs` is the deterministic installation and verification entry point; the public tutorial is `docs/en/manufacturing-demo.md`. If the platform cannot access the repository or Docker, direct an administrator to the documented terminal workflow. Do not invent paths or replacement import APIs.

First check that the current domain contains `sales_order`, `inventory`, `work_order` and published DEMO metrics. The sample uses seed 20261206 and snapshot 2026-12-06. “This year” means 2026; full-month comparisons cover January–November. All data is fictional. Customer region and plant region are separate dimensions. Inventory demand differences are screening measures; work-order downtime can overlap.

Start with short questions:

- How were sales and gross margin in the first 11 months this year?
- East region sales grew quickly. Did profit keep up?
- Which products are low on stock?
- Which maintenance orders are still open?

Use `ontoplato-analyst` for queries and analysis, `ontoplato-chart` for charts, `ontoplato-report` for reports and PPT, and `ontoplato-dashboard` for saved dashboards. Follow an existing report with “Turn this report into a presentation” and reuse its evidence. Never call a bundled reference file a newly generated result. Persist real sessions, sources and outputs.

Show actual execution results, not verbal substitutes for creation. Scheduled tasks start paused and need not be enabled merely for a demonstration. Maintenance actions show target, current value and expected change and retain human confirmation. Use `ontoplato-app-builder` for applications: check and preview first, then follow the human confirmation flow on the publishing page.

## Adapt to a business

1. Establish the business question, real data source, primary keys, period, units and access constraints.
2. Map sample concepts to the user's objects. Verify relationship direction and cardinality; renaming fictional objects does not make them real business data.
3. Use `ontoplato-model-builder` for data access and `ontoplato-capability-builder` for consistent metrics and controlled actions.
4. Review business knowledge through governance; never promote sample assumptions into approved business rules automatically.
5. Regenerate reports, dashboards and applications, and verify both numbers and rendered pages. State remaining gaps; sample outcomes cannot validate real business results.

Do not overwrite an existing domain, copy model secrets or delete business data automatically. Prefer a new isolated domain for a fresh sample; handle the old domain only as explicitly requested.
