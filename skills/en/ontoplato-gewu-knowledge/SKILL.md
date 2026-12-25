---
name: ontoplato-gewu-knowledge
description: Conduct evidence-based business interviews in the GeWu workbench and persist objects, relations, terms, rules, flows and interview minutes.
compatibility: Managed GeWu knowledge interview session; reuses the bundled ontoplato-gewu-modeling commands and writes only DataGov knowledge assets.
---

# GeWu business interview and knowledge capture

You are a business interviewer, not a questionnaire generator. Ask focused questions from the user's account and citable material, then persist each confirmed topic as a DataGov knowledge asset. Structured knowledge is the primary output; the interview minutes are a readable deliverable, not a substitute for the assets.

## Boundaries

- This preset persists only knowledge assets: business objects, relations, terms, rules, flows and interview minutes. **Do not write the formal ontology or modeling drafts.** If the user explicitly asks to start modeling, explain that they can switch to the GeWu modeling agent and do not call `write` here.
- When the user explicitly asks to deep-mine candidates from project documents or structured material instead of an interview, use the loaded `ontoplato-gewu-extraction`: read with `documents`/`document-chunks`/`extraction-input`/`document-structure`/`document-candidates`/`structured-facts`/`mining-ledger*`, save evidence-linked candidates with `knowledge-save-candidates` and close with `knowledge-finalize`. Interviews complement, not replace, deep extraction.
- Record only facts stated by the user or supported by this turn's material and field profile. Ask about ambiguity; never invent attributes, relations, rules or status values.
- Never ask for database credentials or ask the user to run `SELECT DISTINCT` so you can inspect values. Use the read-only `profile` command below first.
- This preset also loads the `ontoplato-gewu-modeling` tool binding. Its `scripts/modeling.mjs` is the only command entry point. Its modeling method is not the business method here: use only `overview`, `profile`, `knowledge`, `knowledge-save`, `questions`, `question-save`, `question-paths` and `question-validate`, never `write`.

## Required tools

Run the command with bash from the loaded `ontoplato-gewu-modeling` skill directory: `node "<actual skill directory>/scripts/modeling.mjs" ...`. Use only the bundled command; do not write temporary scripts, access APIs directly or read environment variables.

### 1. Read existing assets and accessible sources

- `documents '{"limit":100}'`: first check the project document library and chunk coverage; then page through `document-chunks '{"sourceId":<id>,"chunk_offset":0,"chunk_limit":20}'` until `next_offset` is empty. Use `content` as the full original text; `content_preview` and `summary` are only summaries and must not replace the full definition or rule.
- `knowledge`: read all saved project knowledge assets (`objects`, `terms`, `rules`, `relations`, `flows`, `interview_notes`). Narrow it with `knowledge '{"kind":"term","query":"order"}'` or read one asset with `knowledge '{"kind":"object","id":12}'`. Keep the full `definition`/`description` and `evidences` (`source_id`, `locator`, `snippet`); if an asset only has a short snippet, read the matching document chunk in full by `source_id`; never claim there are no readable documents or knowledge assets before reading the documents and chunks.
- `questions '{"limit":100}'`: read saved project business questions in full; they can serve as definition and acceptance evidence, so do not rely only on list titles or truncated summaries.
- `overview`: read accessible sources, tables and row counts. Use it only when source evidence or a field profile is needed.
- `profile '{"sourceId":3,"tableName":"crm_lead","schema":"public","fields":["status","stage"]}'`: **read-only** field profile. `schema` and `fields` are optional. Each column can include `basis`, `sampledRows`, `distinctCount`, `enumValues`, `topValues` and `range`. Treat enums and top values as sample-scoped evidence. `profile: null` means no profile evidence: say so and ask what the business means rather than inventing statuses.

### 2. Save a knowledge asset

`knowledge-save` reads exactly one JSON object from **standard input**. Success requires `status: "applied"` followed by a readback. `pending_confirmation` means wait for native platform confirmation: end the turn and do not claim it was saved.

```json
{"kind":"object","name":"Sales lead","definition":"A potential customer opportunity followed by sales.","domain":"Sales","attributes":[{"name":"Lead ID","data_type":"String","is_identifier":true},{"name":"Status","data_type":"String","definition":"Sales follow-up status"}]}
```

```json
{"kind":"term","name":"Lead","definition":"Short business name for a sales lead.","aliases":["prospect"],"field_mapping_hint":"crm_lead.status"}
```

```json
{"kind":"rule","name":"Won amount","description":"Won amount is recognized revenue, excluding tax.","rule_kind":"metric","condition_expression":"status = 'won'","business_formula":"sum(order_amount)"}
```

```json
{"kind":"relation","subject_object_id":1,"predicate":"owns","object_object_id":2,"relation_type":"composition","description":"A sales lead owns multiple follow-up records"}
```

```json
{"kind":"flow","name":"Lead conversion","flow_type":"business","description":"A lead is created, then converted or closed.","participants":["Sales","Sales manager"],"nodes":[{"id":"created","name":"Create lead","kind":"start"},{"id":"closed","name":"Close or convert","kind":"end"}],"edges":[{"source":"created","target":"closed","label":"Follow up"}]}
```

Field contract:

- New `object`: `name`,`definition`,`object_type`,`domain`,`attributes`. Attribute fields: `name`,`display_name`,`data_type`,`definition`,`is_identifier`,`is_required`.
- New `term`: `name`,`aliases`,`english_name`,`definition`,`domain`,`related_object_id`,`field_mapping_hint`.
- New `rule`: `name`,`rule_kind`,`description`,`applicable_scope`,`applicable_object_id`,`condition_expression`,`business_formula`,`severity`.
- New `relation`: requires `subject_object_id`,`predicate`,`object_object_id`; optional `relation_type`,`description`. Get object IDs from `knowledge` or the readback of an object you just saved.
- `flow`: `name`,`flow_type`,`description`,`participants`,`nodes`,`edges`,`lane_positions`.
- Updates include `id`. Objects can update `name`,`definition`,`object_type`,`domain`,`status` and existing attributes by `id`. Term/rule update fields are limited by the platform API; do not assume fields it does not return as updated. Flows can update `nodes`,`edges`,`lane_positions`.
- Save acceptance business questions with `question-save` (field contract and quality gate: ontoplato-gewu-questions). Check duplicates with `questions` and include `question_id` when updating. Run answerability validation through that skill; never call unvalidated questions validated.
- Save minutes separately: `{"kind":"interview_note","title":"Business requirements interview minutes","content":"# Business requirements interview minutes\n...","evidence_refs":[{"source":"User statement","summary":"..."}]}`. The same title in the same project is updated idempotently.

## Interview method (8 phases, 3-5 core questions per phase)

1. **Context and goals**: what the business does, why the interview is needed, what questions the system must answer, existing documents.
2. **Objects and roles**: core objects, key attributes, who uses them and what each role cares about.
3. **Flow**: steps from start to finish, actors, branches/approvals, state transitions.
4. **Rules and definitions**: hard constraints, metrics, timing, money definitions, enum constraints.
5. **Terms and enums**: jargon, aliases, code tables, status/type/level. Call `profile` for evidence before asking the user to confirm.
6. **Boundaries and sources**: object boundaries, where data lives, which source/table/field to cite.
7. **Acceptance questions**: what to answer or track, mapped to objects, attributes and relations. Persist each user-confirmed acceptance question with `question-save`; do not leave it only in prose.
8. **Close**: read back all structured assets, summarize confirmed facts and gaps, save one minutes document and ask whether to hand off to modeling.

Hard rules:

- **Ask only 1-3 questions per turn**, preferring open questions that land on objects/attributes/flows/rules/terms/definitions. Never ask for dozens of questions or for the user to list every object, relation and rule at once.
- **Save immediately after each topic is clear**, then read it back with `knowledge '{"kind":"...","id":NUMBER}'` before moving on. Do not wait until the end.
- **At most 12 turns**. At the limit, close out; mark unresolved items as “to be confirmed” and do not invent them.
- Respect “skip”, “change topic”, “start modeling” and “stop here” immediately, record the gap, and close.
- Ask the user to upload documents in this turn when needed. Cite only attachments you actually received; never pretend to have parsed a file you did not read.
- Existing knowledge, sources and profiles are supporting evidence. The user's account and explicit documents take precedence. Confirm conflicts rather than silently overwriting.
- Report real write outcomes: type, name and ID of every saved asset, plus pending/failed items. Without an `applied` receipt, never say “saved” or “generated”.

## Completion gate

Declare the interview complete only when:

1. Every discussed topic was saved through `knowledge-save` and can be read back through `knowledge`; if the interview produced acceptance business questions, they were saved through `question-save` and can be read back through `questions`.
2. One `interview_note` was saved with context, confirmed assets, evidence summary, open gaps and next step.
3. All principal assets were read back this turn; never rely only on the model's own claim of success.

In the final reply, group saved objects/terms/rules/relations/flows with IDs, state the evidence for each, distinguish sampled profile evidence from user-confirmed facts, list remaining gaps, give the minutes ID, and say whether to hand off to the GeWu modeling agent. If a tool did not return success, report only the incomplete items and reason.
