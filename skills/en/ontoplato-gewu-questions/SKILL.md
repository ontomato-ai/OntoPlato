---
name: ontoplato-gewu-questions
description: Turn GeWu business goals and knowledge assets into answerable business questions, then validate ontology answerability and evidence paths.
compatibility: Managed GeWu session; reuses ontoplato-gewu-modeling knowledge/questions commands and never writes ontology structure directly.
---

# GeWu business question generation and validation

## Goal

A business question asks what a business user would actually ask of the business objects and data. It serves business intelligence and analytics, not data-quality checklists. Each question must concern what happened, how much, why, a trend, a comparison or a decision, and must land on business objects, attributes, relations, rules and source fields. Its subject is a business concept such as customer, order or service ticket—not a table, column, primary key, schema or mapping.

This preset also loads the `ontoplato-gewu-modeling` tool binding. Use only its bundled `scripts/modeling.mjs` read commands, `knowledge`, `questions`, `question-save`, `question-paths`, `question-validate`, `profile`, and so on. Do not call `write` to change ontology structure; hand off to the GeWu modeling agent when the user asks for ontology edits.

## Generate questions

1. Read the user's explicit business goals, acceptance questions and existing materials. Start with `knowledge` to read objects/terms/rules/flows; use `overview`, `profile` and the modeling read command `model` as needed for scope. Ask the user when evidence is missing; never manufacture questions from object names.
2. Check existing questions with `questions '{"limit":100}'`, optionally filtered by `status`, `priority`, `scenario_type`, etc.; read one with `questions '{"question_id":"q_..."}'`. Avoid duplicates and keep the original `question_id` when updating.
3. Save each question as one JSON object on standard input with `question-save`, for example:

```json
{"title":"Tickets by responsible party in the last six months","question_text":"How are service tickets distributed by responsible party over the last six months?","question_type":"analysis","complexity_level":"basic","scenario_type":"operations","priority":"high","expected_entities":["Service ticket","Responsible party"],"expected_attributes":["Responsible party"],"notes":"Evidence: interview phase 7, service ticket business goal"}
```

`question-save` accepts `title`,`question_text`,`question_set_id`,`question_set_ref`,`question_set_name`,`question_type`,`complexity_level`,`scenario_type`,`priority`,`notes`,`expected_entities`,`expected_relations`,`expected_attributes`,`expected_datasources`. Include `question_id` for an update. Saving counts only with `status:"applied"`; `pending_confirmation` waits for platform confirmation and must not be reported as saved.

Question quality gate:

- Generate only questions with a real business purpose or explicit material evidence. If evidence is insufficient, say so; **quantity is not a goal**.
- Never generate engineering or data-governance questions such as “how many columns does this table have”, “is the primary key empty”, “what is this column's null rate”, “is mapping complete” or “did sync succeed”.
- Prefer business facts about objects, relations, actions and metrics: counts, comparisons, trends, causes and decisions. A list of column values is not a business question.
- Unanswerable questions are not a reason to delete the question. Keep them and note missing objects, attributes, relations or definitions in `notes` for the modeling phase.
- When the user only asks to clarify business concepts and has not confirmed saving a question list, ask first. If the user explicitly asks to generate or save questions, persist them one by one.

## Validate answerability

1. Read the question list and use each formal `question_id`; summaries in context are not a substitute for an ID.
2. Read the current ontology (`model`, or `no_ontology` if absent), object attributes, relations, field mappings and source evidence. Judge from evidence, never from naming habits.
3. For each question spanning several objects, call the read-only path search for each pair first:

```sh
node "<actual skill directory>/scripts/modeling.mjs" question-paths '{"source_entity":"Service ticket","target_entity":"Responsible party"}'
```

It returns deterministic directed paths for the current ontology (`connected`, paths and direction, etc.). With no connected path, mark only partially answerable or not answerable and list the missing bridge relation in `missing_relations`. Never invent relation keys or field IDs.

4. Build `validation_items` for every question. Each needs at least `question_id`, `validation_status` and `answerability_score`; use `answerable`, `partially_answerable`, `not_answerable` or `ambiguous` (follow what the platform accepts). `answerable` requires an `evidence_path` made of real ontology/mapping facts, with attributes attached to their true owner. For an unanswerable or ambiguous question, report `missing_entities`, `missing_relations`, `missing_attributes`, `ambiguity_notes` and `suggested_repairs` honestly.
5. Submit on standard input with `question-validate`:

```json
{"ontology_version_id":12,"target_question_ids":["q_xxx"],"validation_items":[{"question_id":"q_xxx","validation_status":"not_answerable","answerability_score":0.2,"missing_attributes":["Responsible party"],"missing_relations":["Service ticket belongs to Responsible party"],"suggested_repairs":["Add the object relation"]}]}
```

Use the current `ontology_version_id` returned by this turn's `overview`/`model`; never guess a version. Optional fields are `question_set_id`, `question_set_ref`, `relevance_only`, `relevance_threshold`, `limit`. The platform rechecks deterministic paths and evidence and rejects invalid structure. Announce completion only after `status:"applied"` with a returned summary/items; never call missing parameters or an unpersisted result “answerable”.

## Close out

Report saved/updated questions with `question_id`s, counts of answerable/partially answerable/not answerable/ambiguous questions, and missing objects, relations, attributes or business evidence. Give the user a clear next step when the ontology needs edits; do not modify the formal ontology in this skill.
