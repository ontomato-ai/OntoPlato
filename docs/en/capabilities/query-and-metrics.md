# Query and metrics

Read this page to choose the right entry point for inspecting ontology structure, asking data questions in natural language, calling published metrics, or delivering a traceable dataset to others.

## Choose a query entry point by task

| What you want to do | Which entry point to use, and what you get |
| --- | --- |
| Inspect classes, attributes, relationships, or sample field values | Use `skills/en/ontoplato-query/SKILL.md` in this repository; it returns the structures and sample values the current identity is allowed to see |
| Ask a data question in natural language | Open **Agent platform** inside the platform and ask the corresponding agent directly; to delegate from an external Agent, see `skills/en/ontoplato-analyst/SKILL.md` |
| Reuse a published metric | First search published metrics with `ontoplato-query`, then execute with the revision number returned by the search; for parameters and preset parameter groups (bindings), see `skills/en/ontoplato-query/SKILL.md` |
| Deliver a reproducible, traceable dataset | Use `skills/en/ontoplato-data-retrieval/SKILL.md`; it reruns the query under the caller's own permissions and returns the dataset with a formal execution receipt |

## Natural-language data Q&A, clarification, and result quality check

When asking questions in **Agent platform** with default presets (such as Assistant or Analyst) or an agent allowed to delegate, the main assistant can delegate the full data-retrieval question to the ontology service's **Data retrieval** agent, or proactively reuse a published metric when the business definition matches (custom agents can restrict their delegation targets or adjust mounted skills):

- **Multi-turn follow-ups and non-blocking clarification**: follow-up questions in the same session can reuse already retrieved datasets. When a retrieval encounters a material definition ambiguity, the Data retrieval agent states its chosen default and finishes the calculation while surfacing a clarification panel above the input box so the user can refine or correct it at any time without blocking the current turn.
- **Asynchronous result quality check**: once a dataset is formally delivered and adopted by the reply, the system asynchronously reviews whether the **query logic (recipe) that produced the data** matches the frozen user question and confirmed business definitions, attaching a collapsible score and business summary below the reply without slowing down data display. Note: the quality score reflects how well the logic aligns with the original question and does not replace human review before formal reporting; unadopted, canceled, or interrupted outputs do not trigger quality checks.
- **Automatic candidate metric promotion**: when the quality check scores 60 or above and the adopted recipe **does not include any published metric** (including any published metric suppresses promotion, even if custom logic is also present), a background candidate job attempts to rewrite it into a read-only Function, a pending-review MetricView, and a binding preset (the candidate job may fail independently without affecting the finalized quality-check result). Once an administrator reviews and publishes it, future data Q&A runs can reuse it. Unadopted, non-system pending-review MetricViews are cleaned up by a periodic background job **12 hours** after their last modification (adopted candidates are excluded from this cleanup even while still pending review; associated Functions are cleaned up together if no other references remain).
- **Cancellation boundary**: canceling a session or retrieval stops only subsequent steps; model requests already dispatched or code already executed cannot be rolled back.

## Inspect structure and write queries as the current identity

Before writing a query, do not guess table or field names: first pull the structure with target-domain credentials as described in [Quickstart](../quickstart.md#discover-a-class-and-read-sample-values), take the exact class names, attribute names, field types, and direct relationships from the response, then assemble the query following the DSL specification in `skills/en/ontoplato-query/SKILL.md`. Any class scope passed by the caller can only narrow access further and can never bypass the current user's data permissions.

A one-to-many foreign-key join repeats fields from the unique end across matching detail rows. When relationship and primary-key metadata prove this cardinality, the server rejects directly summing, averaging, or counting a unique-end field from the joined temporary table. Calculate at the source grain or group by the unique-end key first. Measures from the many end can still be aggregated at their detail grain.

The query catalog lists classes visible to the current identity and session. An expense claim class can appear in the management catalog yet be missing from the current query scope. To check whether the class is registered, consult the model definitions you are authorized to read.

Before summarizing results, always check two things:

- **Confirm the query succeeded and was not truncated**: when a result hits a limit, it explicitly carries a truncation flag, the hit limit, and a notice; do not compute full totals from truncated data, and a zero-row partial result does not prove there are no matches in the full dataset—state truncation clearly on delivery.
- **Distinguish "no data" from "an error"**: a successful call returning an empty array means no matching records exist within the data the caller is permitted to access—it does not mean the underlying database is empty and is not an interface failure. Syntax errors, authentication failures, or underlying database errors return explicitly as failures.

## Reuse existing business definitions first

The platform captures calculation definitions in two layers: a **Function** stores a unified multi-file code package (with a fixed `main.py` entry point plus optional helper `.py` and `.json` query files; a single parameterless pure-DSL query can also be submitted as a single `.json` file and the platform adds the standard entry automatically), input parameters, and code interpretation; a **MetricView** references a read Function (without copying it) and adds business meaning, matching phrasings, review/publish status, and optional preset parameter groups (bindings).

Before writing a new metric calculation, check whether one already exists:

1. Check existing definitions under **Ontology manager → Capabilities → Metric Views** and **Ontology manager → Facts → Business knowledge**, or search published metrics directly with `ontoplato-query`.
2. If an existing metric already has a preset parameter group (binding) matching the input conditions for this run, select that binding directly instead of passing another set of parameter values (the two are mutually exclusive).
3. **Distinguish draft trial runs from formal execution**: a draft trial run uses the Function's current parameter values and does not issue a formal execution receipt; formal execution requires a **published** metric and the revision number returned by search.
4. **Watch the blast radius of shared Functions**: multiple MetricViews can share one Function; saving changes to a shared Function through a MetricView affects every metric referencing it, so verify the sharing scope before editing.

When you do need a new metric, organize the query logic and register the MetricView per `skills/en/ontoplato-capability-builder/SKILL.md`; then inspect, refine, and run business tests in **Ontology manager → Capabilities → Metric Views**, verifying the definition and results against known data before publishing.

## Maintain business knowledge

Statistical definitions, exception rules, and terminology that cannot be expressed by object and field names alone are captured under **Ontology manager → Facts → Business knowledge** (external Agents can maintain them via `skills/en/ontoplato-knowledge-governance/SKILL.md`):

- **Terminology is merged into business knowledge**: terms are no longer a separate object type; write term definitions, aliases, and usage boundaries directly into business knowledge entries.
- **Only approved entries participate in recall**: only entries with **Approved** status participate in vector-similarity recall for data Q&A and prompt generation; general business definitions confirmed by users during conversations can be submitted as pending-review entries by the main assistant via `ontoplato-knowledge-submit` and take effect after administrator approval.
- **Vector index prerequisite**: semantic recall for business knowledge, metrics, and actions depends on the domain's current-generation vector index being ready; after changing the embedding model or dimensions, complete vector rebuilding under **System settings → Models → Model usage**—see [Configure OntoPlato](../deployment/configuration.md).
