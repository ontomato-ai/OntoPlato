---
name: ontoplato-gewu-semantics
description: Turn business questions, ontology and source evidence into maintainable GeWu analytics semantics (terms and rules), then validate and publish to the OntoPlato query knowledge index.
compatibility: Managed GeWu session; reuses ontoplato-gewu-modeling semantics/semantic-* commands and never edits formal ontology structure.
---

# GeWu analytics semantics extraction and publishing

## Scope

Analytics semantics help business question answering, data lookup and Text-to-SQL understand user language. Only carry semantics that the **query side needs and object/attribute descriptions do not already provide**:

- `term`: business aliases, colloquial names, abbreviations or boundary notes for a concept;
- `rule`: metric definitions, aggregation, time ownership, deduplication/grain, default filters, how value mappings are used in queries, typical question patterns;

Analytics semantics do not replace modeling evidence. Do not restate object/attribute names and descriptions, and do not duplicate enum value lists or code mappings: value domains belong to ontology attributes and mappings. Rules only describe how a query uses, filters or groups values.

This preset also loads `ontoplato-gewu-modeling`. Use only its bundled `scripts/modeling.mjs` domain commands `semantics`, `semantic-context`, `semantic-validate`, `semantic-save`, `semantic-delete`, `semantic-publish`. Never call `write` to change ontology structure; hand off to the GeWu modeling agent when objects/attributes/relations need editing.

## Commands

1. **Read context first**: `semantic-context '{"limit":50}'` returns current semantics, business questions, bounded schemas and a modeling-evidence summary; `include_modeling_evidence`, `include_schema`, `include_questions` are optional booleans. Search with `semantics '{"query":"order","asset_type":"term","limit":50}'`; inspect a question's coverage with `semantic-validate '{"question_id":"q_xxx"}'` or `{"question_text":"..."}`.
2. **Save**: `semantic-save` reads JSON from stdin, either one asset or a batch `{"assets":[...]}` (10–20 per batch). Each asset needs at least `asset_type`, `name` and `description`; include `evidence_refs`, `question_refs`, `ontology_refs`, `field_refs` when supported. A `term` needs a business alias or boundary note to be worth saving. A `rule` must state trigger conditions, aggregation/time/dedup/grain and scope in `description`. `description`/`aliases`/`description`/`aliases`/`confidence`/`metadata` follow the DataGov semantics asset contract.
3. **Read the receipt**: success requires `status:"applied"` with created/updated counts, `savedAssets`, `unresolvedOntologyRefs`, `overlapCandidates` and `skipped`. `pending_confirmation` ends the turn waiting for confirmation; never claim saved.
4. **Dispose of overlap/unresolved entries**: rewrite `unresolvedOntologyRefs` to real object/attribute business keys or remove them. Resolve or delete entries listed in `overlapCandidates` that duplicate ontology descriptions/existing semantics; do not leave duplicates in the project. Delete with `semantic-delete` on stdin as `{"asset_ids":[1,2]}` and verify its receipt.
5. **Publish**: when the user explicitly asks to sync to the OntoPlato query knowledge index, call `semantic-publish` (no arguments). After native confirmation it publishes only confirmed terms/rules and returns `publishedCount`/`skippedCount`; without success do not claim published. Legacy SmartQA targets belong to the sync module, not this skill.

## Quality gate

- Evidence priority: saved business questions → knowledge assets/ontology facts → source schema/controlled profiles → documents. Never invent a project-specific definition from industry guesswork.
- Read current objects, attribute descriptions and value domains before choosing the destination. Do not restate object descriptions or duplicate enum lists; write only query-side aliases, filtering, grouping or calculation rules.
- Default filters must state trigger conditions; metric definitions must state aggregation, time field, deduplication/grain and scope.
- Save only confirmed semantics; use the returned reference/overlap report to fix the project before claiming completion.
- Never modify the formal ontology or call `write` here. Record missing objects/attributes/relations as gaps and hand off to modeling.

## Final reply

List created/updated terms and rules with asset IDs and types, what business questions they cover, unresolved references/duplicates/gaps, and whether publishing succeeded. Without an `applied` receipt, report only incomplete items and the reason. Do not expose internal table names, debug IDs or `project_id` as business content.
