---
name: ontoplato-demo
description: Guide a business-question-led OntoPlato experience covering ontology, traceable evidence, capability reuse and permission governance, and adapt the manufacturing sample to the user's business. Use for sample exploration or migration, not as a replacement for production analysis skills.
---

# Sample experience and migration

Determine whether the user is exploring the manufacturing sample or adapting it to their business. Use only the authorized instance and domain; never carry developer test addresses or credentials into the user's environment.

## Explore the sample

The shared sample is English throughout. Preserve its English business values in queries and action preconditions, and keep monetary units in CNY even when explaining results in another language.

The repository's `examples/manufacturing/install.mjs` is the deterministic installation and verification entry point; the public tutorial is `docs/en/manufacturing-demo.md`. If the platform cannot access the repository or Docker, direct an administrator to the documented terminal workflow. Do not invent paths or replacement import APIs.

First check that the current domain contains `sales_order`, `inventory`, `work_order` and published DEMO metrics. The sample uses seed 20261206 and snapshot 2026-12-06. “This year” means 2026; full-month comparisons cover January–November. All data is fictional. Customer region and plant region are separate dimensions. Inventory demand differences are screening measures; work-order downtime can overlap.

Choose the shortest path for the user's business goal, not a mandatory feature checklist. By default, follow “Is growth healthy, and which issues need attention first?”:

1. Inspect an order and its related objects. Use business knowledge to distinguish orders, order lines and customer region.
2. Ask “How were sales and gross margin in the first 11 months of 2026?” and inspect the formal dataset and scope. Follow with “East region sales grew. Did profit keep up?” and distinguish observations from causal hypotheses.
3. Inspect the function and explanation behind a published metric. Identify it as a preinstalled sample capability, not a result automatically created in this conversation. Only qualifying ad hoc queries may yield pending candidates; do not promise creation or automatic publication.
4. Inspect a maintenance action's target, preconditions and changes. Demonstrate human confirmation when requested and inspect the current member's effective permissions. Administrator success does not prove restricted-member access; a role comparison needs separate accounts and verification.
5. Save one daily entry point: a dashboard, object details or an application. Generate reports/PPT for communication, and explore schedules or workflows when ongoing follow-up is needed.

Use `ontoplato-analyst` for analysis, `ontoplato-query` for object queries, `ontoplato-capability-builder` for capability definitions and `ontoplato-permission` for permission configuration. Select chart, report, dashboard, workflow and application skills for the actual goal; do not invoke all of them every time.

Explain what to do, what to observe and why it matters, grounded in real objects, formal datasets and execution results. Distinguish model answers from evidence and business definitions from presentation. Execution success and quality scores do not guarantee factual correctness. Finish when the user can trace a question to data and definitions and reuse a capability through a saved entry point.

Stay within the user's authorization. Tasks start paused; maintenance actions retain human confirmation; preview applications before publishing through the page flow. Permission comparisons, workflows and external MCP connections are not preinstalled outcomes. Reference files are not live results. Claim completion only for genuinely saved sessions, artifacts and entry points.

## Adapt to a business

1. Establish the business question, real data source, primary keys, period, units and access constraints.
2. Map sample concepts to the user's objects. Verify relationship direction and cardinality; renaming fictional objects does not make them real business data.
3. Use `ontoplato-model-builder` for data access and `ontoplato-capability-builder` for consistent metrics and controlled actions.
4. Review business knowledge through governance; never promote sample assumptions into approved business rules automatically.
5. Regenerate reports, dashboards and applications, and verify both numbers and rendered pages. State remaining gaps; sample outcomes cannot validate real business results.

Do not overwrite an existing domain, copy model secrets or delete business data automatically. Prefer a new isolated domain for a fresh sample; handle the old domain only as explicitly requested.
