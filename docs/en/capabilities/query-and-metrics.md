# Query and metrics

Read this page to choose the right entry point for inspecting ontology structure, asking data questions in natural language, calling published metrics, or delivering a traceable dataset to others.

## Choose a query entry point by task

| What you want to do | Which entry point to use, and what you get |
| --- | --- |
| Inspect classes, attributes, relationships, or sample field values | Use [Ontology Query](https://github.com/ontomato-ai/Ontomato/blob/develop/agent-skills/ontology-query/SKILL.md); it returns the structures and sample values the current identity is allowed to see |
| Ask a data question in natural language | Open **Agent platform** and ask the corresponding agent directly. To delegate from an external Agent, see [Ontomato Analyst delegation and results](https://github.com/ontomato-ai/Ontomato/blob/develop/agent-skills/ontomato-analyst/SKILL.md#standalone-delegation-and-results) |
| Reuse a published metric | First search published metrics with Ontology Query, then run with the revision number returned by the search. For parameters and preset parameter groups, see the [command reference](https://github.com/ontomato-ai/Ontomato/blob/develop/agent-skills/ontology-query/SKILL.md#commands) |
| Deliver a reproducible, traceable dataset | Use [Data Retrieval](https://github.com/ontomato-ai/Ontomato/blob/develop/agent-skills/data-retrieval/SKILL.md); it re-runs the query under the caller's own permissions and returns the dataset with a receipt |

## Inspect structure and write queries as the current identity

Before writing a query, do not guess table or field names. First pull the structure with the target domain credentials as described in the [Quickstart](../quickstart.md#discover-a-class-and-read-a-value), take the exact class names, attribute names, field types, and direct relationships from the response, then build the query with the [DSL reference](https://github.com/ontomato-ai/Ontomato/blob/develop/agent-skills/ontology-query/SKILL.md#dsl).

Before summarizing results, always check two things:

- **Confirm the query succeeded and was not truncated**: if the result was truncated, do not compute a full aggregate from the truncated data, and say so when delivering it.
- **Distinguish "no data" from "an error"**: a successful call that returns an empty array means no matching records exist within the data the caller can access. It does not mean the underlying database is empty, and it is not an interface failure.

## Reuse existing business definitions first

The platform captures calculation definitions at two levels: a **Function** stores the concrete calculation logic and inputs/outputs, and a **MetricView** adds business meaning on top and manages published revisions that can be executed.

Before writing a new metric calculation, check whether one already exists:

1. Check existing definitions under **Ontology manager → Capabilities → Metric Views** and **Ontology manager → Facts → Business knowledge**, or search published metrics directly with Ontology Query.
2. If an existing metric has a preset parameter group that matches the input conditions for this task, use it directly instead of writing the query again.

When you do need a new metric, start from **Ontology manager → Capabilities → Metric Views**. If an Agent helps generate the query, organize the logic and trial-run it per [MetricView Generation](https://github.com/ontomato-ai/Ontomato/blob/develop/agent-skills/metricview-generation/SKILL.md), and verify the definition and results against known data before publishing.
