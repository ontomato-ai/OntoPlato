---
name: ontoplato-demo
description: "Use when the user wants to \"see what OntoPlato can do\" or \"walk through the sample\", or wants to adapt the manufacturing sample to their own business: demonstrates around a business question how to ask for data, trace definitions and evidence, reuse metrics and actions, and control access by role. Use only for sample exploration or migration; use the dedicated skills for production analysis, modeling and access management."
---

# Sample experience and migration

First determine whether the user wants a **read-only sample walkthrough**, **an interactive write or saved entry point in the sample domain**, or **migration to their own real business**. Use only the authorized instance and domain; never carry developer test addresses or credentials into the user's environment.

## Choose the requested scope

| User goal | How far to go and completion basis |
| --- | --- |
| Explore the sample (read-only by default) | Take the shortest path for the user's business question: inspect objects, ask questions, and verify formal datasets and published metric definitions. Do not execute writes, edit settings, or publish applications. |
| Try a sample write or save an entry point | Run a maintenance action or save a personal board, application preview, or other daily entry point only when explicitly requested; keep platform confirmation and permission boundaries, and note that writes alter the sample baseline. |
| Adapt to a real business | Move into real data onboarding, business modeling, capability authoring, and knowledge governance; never use sample data or outcomes to validate real business accuracy. |
| Sample domain not installed yet | When the platform cannot access the repository or Docker, direct an administrator to run `examples/manufacturing/install.mjs` in a terminal following `docs/en/manufacturing-demo.md`. Do not force deployment steps on ordinary users, invent script paths, or recreate import APIs. |

## Explore the sample

The shared sample is English throughout. Preserve its English business values in queries and action preconditions, and keep monetary units in USD even when explaining results in another language.

Before starting, verify that the current domain contains `sales_order`, `inventory`, `work_order` and published DEMO metrics. The sample uses seed `20261206` and snapshot `2026-12-06`. “This year” means 2026; full-month comparisons cover January–November. All data is fictional. Customer region and plant region are separate dimensions. Inventory demand differences are screening measures; work-order downtime can overlap.

Choose the shortest path for the user's business goal, not a mandatory feature checklist. By default, follow “Is growth healthy, and which issues need attention first?”:

1. Inspect an order and its related objects. Use business knowledge to distinguish orders, order lines and customer region.
2. Ask “How were sales and gross margin in the first 11 months of 2026?” and inspect the formal dataset and scope. Follow with “East region sales grew. Did profit keep up?” and distinguish observations from causal hypotheses.
3. Inspect the function and explanation behind a published metric. Identify it as a preinstalled sample capability, not a result automatically created in this conversation. Only qualifying ad hoc queries may yield pending candidates; do not promise creation or automatic publication.
4. Inspect a maintenance action's target, preconditions and changes; demonstrate platform human confirmation only when the user asks to try a write. When inspecting the current member's effective permissions, administrator success does not prove restricted-member access; a role comparison needs separate accounts and verification.
5. Save one daily entry point when needed: a personal board (the user presses **Pin to board** on a result), a business panel, object details or an application. Generate reports/PPT for communication, and explore schedules or workflows when ongoing follow-up is needed.

Delegate concrete operations to their owning skills rather than duplicating them here, and invoke only what the goal requires: `ontoplato-analyst` for analysis, `ontoplato-query` for object queries, `ontoplato-capability-builder` for capability definitions, `ontoplato-workflow-operator` for executing business actions, `ontoplato-permission` for permission configuration, `ontoplato-chart` for charts, `ontoplato-report` for reports or PPT, `ontoplato-panel-builder` for business panels, `ontoplato-workflow-admin` for schedules and workflows, and `ontoplato-app-builder` for applications.

Explain in business language without first introducing internal platform concepts or object codes; use the sample's English class and field names only in queries and verification.

Explain what to do, what to observe and why it matters, grounded in real objects, formal datasets and execution results. Distinguish model answers from evidence and business definitions from presentation. Execution success and quality scores do not guarantee factual correctness. Finish when the user can trace a question to data and definitions and, when requested, reuse a capability through a saved entry point.

**Boundaries and claims**: Stay within the user's authorization. Tasks start paused; maintenance actions keep platform human confirmation; preview applications first, and publish only when explicitly requested through the authorized path in `ontoplato-app-builder`. Permission comparisons, workflows and external MCP connections are not preinstalled outcomes. Reference files are not live results. Claim completion only for genuinely saved sessions, artifacts and entry points.

## Adapt to a business

1. Establish the business question, real data source, primary keys, period, units and access constraints.
2. Map sample concepts to the user's objects. Verify relationship direction and cardinality; renaming fictional objects does not make them real business data.
3. Use `ontoplato-model-builder` for data access and `ontoplato-capability-builder` for consistent metrics and controlled actions.
4. Review business knowledge through governance (`ontoplato-knowledge-governance` / `ontoplato-knowledge-submit`); never promote sample assumptions into approved business rules automatically.
5. Regenerate reports, personal boards, business panels and applications, and verify both numbers and rendered pages. State remaining gaps; sample outcomes cannot validate real business results.

If a trial step is refused or data is missing, explain the blocker and whom to ask as the relevant skill describes; a missing sample domain or incomplete sample data is a deployment issue, not platform feedback.

Do not overwrite an existing domain, copy model secrets or delete business data automatically. Prefer a new isolated domain for a fresh sample; handle the old domain only as explicitly requested.
