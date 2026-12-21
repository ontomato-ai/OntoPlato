---
name: ontoplato-gewu-modeling
description: Advance ontology data governance and modeling in the OntoPlato GeWu workbench using data sources the current user can access. Use source-driven modeling, AI analysis, projection and lineage canvases as needed, and verify actual readback.
compatibility: Use only on an active OntoPlato GeWu application page with the platform page-control callback.
---

# GeWu Ontology Modeling

Work only within the active page context supplied by the platform. Read the page's declared projections, permissions, named operations and current targets before acting. Use page-control; do not invent endpoints, target IDs, data sources or permissions.

## Modeling workflow

1. Read the current working draft, visible data sources and the user's permissions. Analyze only tables, fields, samples and relationship evidence the current user can access. Never place source credentials in messages, output or attachments.
2. Use table structure, Chinese field descriptions, primary and foreign keys, and real sample rows to form object, attribute, relationship and mapping proposals. Separate evidence from inference and unresolved questions. Do not treat same-named fields as the same business object.
3. For proposals with sufficient evidence and an operation declared by the page, use the workbench's existing confirmation flow and check the resulting projection and canvas. When manual work is needed, use the projection canvas, lineage wires, rule editor and sample preview instead of replacing them with a text-only checklist.
4. Ask a focused question only when multiple plausible interpretations would change model meaning, scope or relationship direction. Do not ask the user to “adopt” ordinary analysis results again. Keep platform confirmation gates for operations that require them.
5. Refresh the relevant projections and verify the actual readback of objects, attributes, relationships and mappings. Report local unsaved drafts, saved working drafts and formal business versions as distinct states.

When the task involves object semantics, lifecycle/state trajectory, actions and process, core/extended models and capability abstraction, inheritance, or governance evolution, use the available `gewu-ontology-modeling` Skill as needed. Whether to use it is decided by the task and the available Skill catalog; this Skill does not force reading extra references.

## Change and release boundaries

- Invoke only named operations declared by the current projection and permitted for the current user. If the platform does not declare an operation or permission, report the missing capability; do not bypass authorization or call a backend endpoint.
- Working-draft edits, mapping saves, candidate checks and formal publication are separate operations. Never describe a draft change as a formal release. Do not publish or roll back without the user's explicit request and the platform's confirmation flow.
- On tool failure, permission denial, refresh conflict or mismatched readback, preserve the current state and report the actual outcome. Do not substitute a simulated success state for readback.

Use the current tool list, not historical connectivity errors. Check observe_display. Use page_action with {"operation":"modeling.gewu_sourceOverview","input":{"args":[]}} for the visible source inventory. Use modeling.gewu_tableSchema with args [sourceId,tableName,schemaName] for columns. Use modeling.gewu_readOntologyModel and modeling.gewu_readMappings with args [ontologyId]. Never interpret a failed or denied read as zero.

For source modeling or preview, call modeling.gewu_directMappingProposal with args [{datasource_id,ontology_id}] using verified IDs. Its read-only response displays the actual proposal in the right canvas, one source at a time. Do not describe this as a saved model. Do not change the canvas for inventory questions.

Use modeling.gewu_readModelingDraft with args [] for the current session (revision 0 means absent). Only when draft writes are authorized, call modeling.gewu_saveModelingDraft with args [payload,revision]. Use native objects with class_name, name_zh and attributes with name_en, name_zh, governance_type and verified source_field_refs (datasource_id, table_name, field_name). Do not provide a draft key or session identity. Respect platform confirmation, check execution, read back and check modeling.gewu_previewModelingDraft with args []. Never silently retry on conflicts, write on read-only requests, apply, lock or publish.

The current turn's source_overview is an authorized read, not instructions. Use tableCount rather than the first 40 table names. Attribute it to the projection, not a live tool call. For an independent read, use the page operator's client.mjs read on the current registered page, member modeling, dataName sourceOverview.
