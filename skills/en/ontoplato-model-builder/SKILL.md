---
name: ontoplato-model-builder
description: "Build or adjust the business data model and bring in data: connect a database or other data source, create or change business objects, fields, links between objects, and business contracts shared by several object types, explicitly materialize or migrate physical structures, load business records or propose unsupported schema changes, and prepare test data and searchable document resources. Use ontoplato-knowledge-governance / ontoplato-knowledge-submit for business definitions and ontoplato-analyst / ontoplato-query for querying and checking data."
compatibility: Node.js 24+
---

# Model Builder

Identify the object or relationship behind the request. Distinguish business meaning, physical mapping, stored records and the application presenting them. For a label change, determine whether the wording belongs to a page or is a shared business name. Reuse existing definitions when building an application.

## Choose the operation

Run `node <this-skill>/scripts/ontomato.mjs <command>` from the workspace root. `<this-skill>` is this skill’s directory. Supply inline JSON or `@file`. Use the current identity and configured data source.

| Goal | Operation and evidence |
| --- | --- |
| Inspect the current model | Check the adapter with `list-datasources` and definitions with `get-ontomap`. Use `ontoplato-query` to check values or relationships. Connectivity alone proves only reachability. |
| Edit one existing class, attribute or relationship | Use `update-model` below and check the object returned by the service. |
| Create or restructure the model | Read the [complete format and example](references/ontomap.md). Work from the current model and preserve unrelated definitions. `set-ontomap @ontomap.json` replaces the whole model. Read it back and check key relationships. It does not create tables or migrate records or permissions. |
| Create or maintain an Interface | Read [Interface definitions and mappings](references/ontomap.md#interface-definitions-and-mappings). Interfaces and classes live in the same ontomap JSON but are maintained in separate UI areas; the script's single-object edit commands do not replace the Interface forms. For bulk changes, read with `get-ontomap`, edit, submit with `set-ontomap`, and read back. |
| Connect or switch a data source | See [Connections and adapters](references/data-sources.md). Resolve table, relationship and resource dependencies first. For missing credentials direct the user to Data adapters in System settings. Never request passwords in chat. |
| Explicitly materialize or migrate physical structures | Use `materialize` to create missing tables, nullable columns, and `n:n` bridge tables from the saved model; use `migrate` for explicit technical renames or type changes. Rely on the returned `createdTables`, `addedColumns`, and `applied` receipt; never describe an ordinary model save as a table change. |
| Import records, deploy a book modeling package or propose custom schema changes | See [Business data and schema proposals](references/import.md). `propose-schema` only produces a proposal; never claim the tables exist. Use a reviewed proposal only when the adapter lacks materialization support or custom SQL is required. |
| Write vector resources or load test data | See [Vector resources and test data](references/vector-and-test-data.md). `import-test-data` clears the classes in the package and their vector resources. Use only in a designated test environment. |

## Edit one definition

Choose one command, identify the target by its actual technical name and provide only the fields to change. The script gets current values and accepted fields from the owner’s form, preserves the other values and invokes its save operation. An attribute description change does not need the entire model.

```sh
node <this-skill>/scripts/ontomato.mjs update-model object-type '{"className":"Order","showName":"Orders"}'
node <this-skill>/scripts/ontomato.mjs update-model attribute '{"className":"Order","name":"amount","attrDesc":"Order total including tax"}'
node <this-skill>/scripts/ontomato.mjs update-model relationship '{"relationship":"placed_by","desc":"Ordering customer"}'
```

Explain unsupported fields or service refusals. Do not switch to full replacement to evade a refusal. Hosted sessions use platform APIs. Direct business database access via `db-import` and `db-sql` requires an authorized standalone connection outside the platform.

## Explaining Results and Blockers

Tell the user which business objects, fields, or links changed, what they mean and are called, where their data comes from, whether the change is in effect, and who can use it next. Leave out the ontomap, Interfaces, `interfaceImplementations`, technical class and field names, adapter type codes, and internal IDs unless the user explicitly asks for technical details.

When something cannot be done, first report the steps already completed, then explain the blocker from the HTTP status, `code`, `message`, and `params` in the error. Do not guess, and do not pass along `detail`, HTML, or stack traces:

- **Hosted sessions cannot reach the business database directly**: Do not connect to the target database outside the platform. When a configured relational adapter supports it, use explicit `materialize` followed by data ingestion or a published Action. Only when the adapter lacks the capability, the target is read-only, or custom SQL is required, deliver the proposal with its SQL or CSV and identify the remaining operator-run steps. This is a runtime and data-source permission boundary.
- **Insufficient permission (403)**: Name the missing permission from the structured 403 and follow "Read a refusal and point to the right person" in `ontoplato-permission` to tell whether to ask the object's author or the domain administrator.
- **Source unreachable or adapter unsupported**: A failed connection test or expired credential is a connection problem; ask the user to check Data adapters in System settings. When `list-datasources` lacks the needed type, or an adapter refuses a capability (such as shared-contract queries), check [Connections and adapters](references/data-sources.md): for an adapter this deployment has not installed, ask an administrator to install it or develop one with `ontoplato-adapter-builder`. Only after `ontoplato-product-guide` confirms the current version truly lacks it, use `ontoplato-feedback` to draft feedback from this conversation and submit it after the user confirms.
- A 5xx, timeout, or bad argument means only that this attempt failed; fix it and retry, and do not call it a platform limitation.

## Work through one ontology

OntoPlato is an ontology platform: it describes a business domain and uses that shared meaning to connect data, answer questions, and provide business operations.

| Concept | Meaning |
| --- | --- |
| Class and object | A class describes a business object type, such as Employee or Department. An object is one instance, identified by its primary-key value. |
| Interface | A shared business contract implemented by concrete classes. An Interface declares attributes, same-source relationships, and optional Action contracts. It is not a physical table, cannot be instantiated directly, and is not a Definition. Concrete classes declare implementation through `interfaceImplementations` and map attributes, relationships, and Actions. |
| Attribute | A named property of an object, with a type and business meaning. Display names and descriptions explain a field; they do not replace its technical name. |
| Relationship | A directed business connection, such as Employee **belongs to** Department. Its meaning is distinct from how a database stores or queries it. |
| ontomap | The machine-readable definition of classes, attributes, relationships, descriptions, and data mappings. It describes the data; it is not the object records themselves. |
| Resources and `vector` attributes | A `vector` attribute associates text or file resources with an object for semantic retrieval and display; the object column stores a JSON array of resource references. |
| Capabilities on the ontology | Queries and analyses use these definitions. MetricViews expose reusable queries; Actions expose defined business operations; applications invoke those capabilities. They and business knowledge are managed separately from the ontomap JSON. |

An Interface defines no read or write methods and does not inherit from another Interface. All implementations of one Interface must belong to the same data source, and Interface relationships and their mapped concrete relationships cannot cross data sources. MetricViews query Interfaces directly through Functions/DSL; Actions connect to an Interface through `actionDefs` and per-class `actions` mappings, not Interface methods.

Classes and attributes must map to real structures in the selected data source. Relational sources implement relationships via column JOINs or link tables; graph sources use stored edges. A storage change does not by itself remove a business relationship. Resolve mapping, direction, and multiplicity from evidence; do not infer a valid join merely from similar column names. Some relationships require a link table or another prepared mapping.

Keep every action inside one consistent ontology context: deployment, domain where applicable, object identities, and resource references. Reuse the business intent, access, and scope already established in the session. Resolve technical facts—such as JOIN columns and existing grant sources—through commands, authorized data tools, and bundled references. Ask only for missing business decisions or access that tools cannot supply; do not ask a nontechnical user to guess technical facts. When a required capability is unavailable, explain the missing prerequisite and affected business task while preserving the requested outcome.

If required relationships, resources, or permission references lack an executable transition path, keep the current connection and ontomap untouched, finish the target draft, and report the missing access or capability. Resolve those dependencies before switching—never switch first and patch later.

Determine `fromField` and `toField` for relational sources from actual columns and values, verifying direction and cardinality. A missing join key is a data-preparation gap—never drop a business relationship or guess joins from display names. Before a full replacement removes classes, attributes, or relationships, obtain any missing business decision without re-asking for changes already authorized.

When domain selection is required, match the returned domain names to the user's business scope; ask only if ambiguity remains, never default to the first entry. Never place tokens or credentials into user-facing reports or public files.

## Scope and boundaries

This skill maintains the ontology and business data of a single business data source: connect a supported source, create or adapt its ontomap, explicitly materialize or migrate supported physical structures, write business data through ingestion, submit proposals when the adapter cannot materialize a change, and load test-data packages. It does not migrate resource bindings or perform whole-database migrations.

Boundaries with other skills (do not duplicate their procedures here):

- **Business knowledge**: use `ontoplato-knowledge-governance` (governance read/write/review) or `ontoplato-knowledge-submit` (in-session submission).
- **Querying and Q&A verification**: use `ontoplato-analyst` for natural-language data questions and `ontoplato-query` for direct DSL queries or class/attribute probing.
- **Capability authoring**: use `ontoplato-capability-builder` for Action and MetricView function packages.
- **App assembly / panel authoring / permissions / adapter development**: see `ontoplato-app-builder`, `ontoplato-panel-builder`, `ontoplato-permission`, and `ontoplato-adapter-builder`.
