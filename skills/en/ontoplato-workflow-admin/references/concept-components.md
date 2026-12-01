# Conceptual Component Maintenance

Domain administrators maintain ontology conceptual assets—not application deliverables. Scope covers the fact layer, capability layer, and governance layer; applications, panels, projections, and product-layer agent definitions are maintained elsewhere.

| Layer | Component | Page | CLI Commands |
| --- | --- | --- | --- |
| Fact | Object types, attributes, relationships | `/ontology/objects`, `/ontology/attributes`, `/ontology/relations` | `object-type-*`, `attribute-*`, `relationship-*` |
| Fact | Business knowledge | `/ontology/knowledge` | `knowledge-search`; writes via `ontoplato-knowledge-governance` |
| Fact | Visual modeling | `/ontology/visual-modeling` | Same model commands; no separate canvas model |
| Capability | MetricViews | `/ontology/assets/metrics` | `metric-*` |
| Capability | Functions | `/ontology/assets/functions` | `function-*` |
| Capability | Actions | `/ontology/assets/actions` | `action-*` |
| Capability | Workflows | `/ontology/assets/workflows` | `wf-*` |
| Capability | Task triggers | `/ontology/assets/triggers` | `trigger-*` |
| Capability | Skills | `/ontology/skills` | `skills`, `skill-files`, `skill-import`, `skill-export`, `skill-delete` |
| Cross-layer | Capability map | `/ontology/assets/capability-map` | `capability-map` (read-only check) |
| Governance | Roles, policies, org grants | `/permissions/*` | Section 3 of this skill |

## Read the overview first

```bash
node <this-skill>/scripts/client.mjs schema-overview
node <this-skill>/scripts/client.mjs capability-map
```

## Object types, attributes, and relationships

```bash
node <this-skill>/scripts/client.mjs object-types
node <this-skill>/scripts/client.mjs object-type <className>
node <this-skill>/scripts/client.mjs attributes [className]
node <this-skill>/scripts/client.mjs relationships [className]
node <this-skill>/scripts/client.mjs relationship <relationship>
node <this-skill>/scripts/client.mjs object-type-create '<json>'
node <this-skill>/scripts/client.mjs object-type-update '<json>'
node <this-skill>/scripts/client.mjs object-type-delete <className>
node <this-skill>/scripts/client.mjs attribute-create '<json>'
node <this-skill>/scripts/client.mjs attribute-update '<json>'
node <this-skill>/scripts/client.mjs attribute-primary-key '{"className":"<cls>","name":"id"}'
node <this-skill>/scripts/client.mjs attribute-delete '{"className":"<cls>","name":"<attr>"}'
node <this-skill>/scripts/client.mjs relationship-create '<json>'
node <this-skill>/scripts/client.mjs relationship-update '<json>'
node <this-skill>/scripts/client.mjs relationship-delete <relationship>
```

`attribute-update` does not change `type`. Check references with `object-type` and `relationship` before deleting an object type.

## Business knowledge

```bash
node <this-skill>/scripts/client.mjs knowledge-search '{"query":"approval scope"}'
```

Create, revise, and review business knowledge through `ontoplato-knowledge-governance`.

## MetricViews and Functions

```bash
node <this-skill>/scripts/client.mjs metric-list [status] [className]
node <this-skill>/scripts/client.mjs metric-get <metricId>
node <this-skill>/scripts/client.mjs metric-save @metric.json
node <this-skill>/scripts/client.mjs metric-set-status <metricId> PUBLISHED
node <this-skill>/scripts/client.mjs metric-delete <metricId>

node <this-skill>/scripts/client.mjs function-list [OPERATION_READ|OPERATION_WRITE] [className]
node <this-skill>/scripts/client.mjs function-get <functionId>
node <this-skill>/scripts/client.mjs function-save @function.json
node <this-skill>/scripts/client.mjs function-delete <functionId>
```

Prefer `ontoplato-capability-builder` for authoring and sandbox-testing Metrics and Functions before publishing.

## Skills

```bash
node <this-skill>/scripts/client.mjs skills
node <this-skill>/scripts/client.mjs skill-files <skillId>
node <this-skill>/scripts/client.mjs skill-import ./agent-skill.zip [--overwrite]
node <this-skill>/scripts/client.mjs skill-export <skillId> ./agent-skill.zip
node <this-skill>/scripts/client.mjs skill-delete <skillId>
```

Built-in and provider-supplied skills are read-only. Re-importing an existing domain skill requires `--overwrite`; check `capability-map` before deleting.

## Post-save verification

1. Read back the saved resource with `*-get` or list commands.
2. Check `capability-map` for updated cross-references.
3. For Actions and Workflows, run trial, activation, and `verify`.
4. For Skills, inspect `skill-files` and verify entrypoints per that skill's `SKILL.md`.
