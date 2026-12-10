# Conceptual Component Maintenance

Domain administrators maintain ontology conceptual assets—not application deliverables. Scope covers the fact layer, capability layer, and governance hooks; applications, panels, projections, and product-layer agent definitions are maintained elsewhere.

| Layer | Conceptual component | UI page | This client |
| --- | --- | --- | --- |
| Fact | Object types, attributes, relationships | `/ontology/objects`, `/ontology/attributes`, `/ontology/relations` | `object-type-*`, `attribute-*`, `relationship-*` |
| Fact | Business knowledge | `/ontology/knowledge` | `knowledge-search`; writes via `ontoplato-knowledge-governance` |
| Fact | Visual modeling | `/ontology/visual-modeling` | Same model commands; never create a parallel canvas model |
| Capability | MetricViews | `/ontology/assets/metrics` | `metric-*` |
| Capability | Functions | `/ontology/assets/functions` | `function-*` |
| Capability | Actions | `/ontology/assets/actions` | `action-*` |
| Capability | Workflows | `/ontology/assets/workflows` | `wf-*` |
| Capability | Task triggers | `/ontology/assets/triggers` | `trigger-*` |
| Capability | Skills | `/ontology/skills` | `skills`, `skill-files`, `skill-import`, `skill-export`, `skill-delete` |
| Cross-layer | Capability map | `/ontology/assets/capability-map` | `capability-map` (read-only check) |
| Governance | Roles, policies, org grants | `/permissions/*` | See `ontoplato-permission` |

## Read the overview first

```bash
node <this-skill>/scripts/client.mjs schema-overview
node <this-skill>/scripts/client.mjs capability-map
```

`schema-overview` verifies which object types and relationships the current principal can read; `capability-map` reads the platform conceptual graph to check cross-references among objects, metrics, functions, actions, workflows, triggers, and skills. Neither replaces post-save read-back.

## Object types, attributes, and relationships

Read:

```bash
node <this-skill>/scripts/client.mjs object-types
node <this-skill>/scripts/client.mjs object-type <className>
node <this-skill>/scripts/client.mjs attributes [className]
node <this-skill>/scripts/client.mjs relationships [className]
node <this-skill>/scripts/client.mjs relationship <relationship>
```

Object types:

```bash
node <this-skill>/scripts/client.mjs object-type-create '{
  "className":"leave_request",
  "primaryKeyName":"id",
  "showName":"Leave Request",
  "classDesc":"Employee leave request"
}'
node <this-skill>/scripts/client.mjs object-type-update '{
  "className":"leave_request",
  "showName":"Leave Request",
  "classDesc":"Employee leave and approval request"
}'
node <this-skill>/scripts/client.mjs object-type-delete leave_request
```

Attributes:

```bash
node <this-skill>/scripts/client.mjs attribute-create '{
  "className":"leave_request",
  "name":"status",
  "showName":"Status",
  "type":"varchar",
  "attrDesc":"Pending/Completed/Rejected",
  "enable":true,
  "businessKey":false,
  "primaryKey":false
}'
node <this-skill>/scripts/client.mjs attribute-update '{
  "className":"leave_request",
  "name":"status",
  "showName":"Request Status",
  "attrDesc":"Pending/Completed/Rejected",
  "enable":true,
  "businessKey":false
}'
node <this-skill>/scripts/client.mjs attribute-primary-key '{"className":"leave_request","name":"id"}'
node <this-skill>/scripts/client.mjs attribute-delete '{"className":"leave_request","name":"legacy_note"}'
```

`attribute-update` does not alter `type`. Use supported data-engine attribute types (such as `varchar`, `text`, `int`, `bigint`, `double`, `boolean`, `date`, `timestamp`—never `"string"`). Treat type changes as model migrations rather than disguising them as in-place attribute updates.

Relationships:

```bash
node <this-skill>/scripts/client.mjs relationship-create '{
  "relationship":"leave_request_belongs_to_employee",
  "fromclass":"leave_request",
  "toclass":"employee",
  "desc":"belongs to",
  "fromField":"applicant_id",
  "toField":"id"
}'
node <this-skill>/scripts/client.mjs relationship-update '{
  "relationship":"leave_request_belongs_to_employee",
  "desc":"belongs to",
  "fromField":"applicant_id",
  "toField":"id"
}'
node <this-skill>/scripts/client.mjs relationship-delete leave_request_belongs_to_employee
```

`relationship-create/update` only write the description and endpoint join fields, and the typed `relationship` read does not return the physical realization. They neither accept nor return `type`, `linkTable`, `linkTableFromField`, or `linkTableToField`; when join fields are omitted, a graph source may infer `graph`. Create, change, or verify `n:n` relationships through `ontoplato-model-builder` `get-ontomap` / `set-ontomap`; do not invent bridge fields through the typed relationship API. The `relationships` array in `datasource-multi` / `praxis-multisource-save` is physical edge-name routing, not an ontomap relationship definition.

Before deleting an object type, inspect references with `object-type` and `relationship`. Existing relationships, action targets, metrics, and workflows may reference it; the backend rejects referenced deletions and the client surfaces the exact rejection reason.

Visual modeling is simply another UI view over these same model operations—never treat canvas state as a separate definition or build a parallel graph model outside it.

## Business knowledge

Search existing semantics first:

```bash
node <this-skill>/scripts/client.mjs knowledge-search '{"query":"department approval scope"}'
```

Create, revise, and verify business knowledge through `ontoplato-knowledge-governance`, which handles live forms, source citations, pending items, and governance records. Never fabricate knowledge rows via generic object writes or raw SQL.

## MetricViews and Functions

MetricViews:

```bash
node <this-skill>/scripts/client.mjs metric-list [status] [className]
node <this-skill>/scripts/client.mjs metric-get <metricId>
node <this-skill>/scripts/client.mjs metric-save @metric.json
node <this-skill>/scripts/client.mjs metric-set-status <metricId> PUBLISHED
node <this-skill>/scripts/client.mjs metric-delete <metricId>
```

Functions:

```bash
node <this-skill>/scripts/client.mjs function-list [OPERATION_READ|OPERATION_WRITE] [className]
node <this-skill>/scripts/client.mjs function-get <functionId>
node <this-skill>/scripts/client.mjs function-save @function.json
node <this-skill>/scripts/client.mjs function-delete <functionId>
```

Before saving, trialing, and publishing MetricViews or Functions, follow the complete authoring and verification workflow in `ontoplato-capability-builder`. This client provides domain-administrator read, save, delete, and reference-checked maintenance entrypoints. Always read back live bindings and status after saving a MetricView.

## Skills

```bash
node <this-skill>/scripts/client.mjs skills
node <this-skill>/scripts/client.mjs skill-files <skillId>
node <this-skill>/scripts/client.mjs skill-import ./agent-skill.zip
node <this-skill>/scripts/client.mjs skill-import ./agent-skill.zip --overwrite
node <this-skill>/scripts/client.mjs skill-export <skillId> ./agent-skill.zip
node <this-skill>/scripts/client.mjs skill-delete <skillId>
```

Built-in and provider-supplied skills are read-only. Re-importing an existing domain skill requires `--overwrite`. Inspect `skill-files` and check `capability-map` for agent references before deleting.

## Task Triggers

A Trigger v2 request uses `title / description / executorId / content.source / content.activation / frequency / timeZone / notifyEmail`; `targetKind/targetId` are legacy control-plane fields, not part of the v2 body. Use `source.kind=schedule`, `manual`, or `event`; event sources also require `frequency.kind=event`.

See [Trigger ingress recipes](examples/trigger-ingress.md) for complete HTTP, CloudEvent, Kafka, RabbitMQ, ActiveMQ, Workflow, and AgentMailbox examples.

## Post-save verification

1. Read back the saved definition with the matching `*-get` or list command.
2. Check `capability-map` to confirm updated cross-references.
3. For Actions and Workflows, proceed with trial, activation, and `verify`.
4. For Skills, re-read `skill-files` and verify entrypoints according to that skill's `SKILL.md`.
