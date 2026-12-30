---
name: ontoplato-gewu-quality
description: Interpret saved GeWu data-quality reports, run evidence-based targeted investigations, and apply user-approved business-key or finding-status actions.
compatibility: Managed GeWu session; reuses ontoplato-gewu-modeling quality-* commands. Formal scans run in the independent QualityRun/quality worker.
---

# GeWu data-quality interpretation and targeted investigation

## Scope

Interpret persisted quality facts, propose evidence-based targeted investigations, and execute only governance actions the user explicitly chose. The formal six-dimension evaluation (completeness, accuracy, consistency, uniqueness, validity, identifiability) is run deterministically and persisted by the independent QualityRun/quality worker. Do **not** rescan full data, rewrite scores/findings/reports, poll jobs, or present a small sample as a full-data conclusion.

This preset also loads `ontoplato-gewu-modeling`. Use its bundled `scripts/modeling.mjs` commands `quality-report`, `quality-findings`, `quality-investigate`, `quality-start`, `quality-identity`, `quality-finding`, plus existing `overview`, `table`, `profile`, `knowledge` for evidence. Never call `write` to edit the formal ontology; hand off modeling changes.

## Commands

### Read quality facts

- `quality-report '{"datasource_id":3}'` reads the latest report, optionally with `quality_run_id`. An empty result means no report yet, never a pass. Report coverage, `coverage_complete`, `source_access_failures`, findings and recommendations are deterministic facts: interpret, do not rewrite.
- `quality-findings '{"datasource_id":3,"status":"open","severity":"high","limit":100}'` reads findings; narrow by `issue_kind`, `quality_run_id`, `table_name`, `field_name`. Use existing `table`, `profile` or `knowledge` for field/sample evidence; do not rescan full data.

### Start a formal quality assessment

When the user explicitly asks to start, rerun or run quality assessment, submit on stdin:

```json
{"datasource_id":3,"scan_scope":"full","check_keys":[],"enable_ai_summary":true}
```

`status:"applied"` plus `runId` only means the task was created. The platform quality dialog and independent worker own progress; **do not sleep/poll in the Agent** and do not claim a completed score. `pending_confirmation` ends the turn waiting for confirmation. Do not start a run automatically when the user only asks to explain existing results.

### Targeted quality investigation

Only when the user explicitly needs a deeper check of a business identity, relation, grain or value-domain issue, and Schema/sample/rule evidence exists, call `quality-investigate` on stdin:

```json
{"datasource_id":3,"investigations":[{"type":"key_candidate","table_name":"crm_lead","fields":["lead_no"],"reason":"The user confirmed lead_no is the business key"}]}
```

Hypotheses must come from evidence. Do not guess keys from suffixes or write guesses into `issues[]`. The platform pushes structured parameters down or runs bounded scans; never pass arbitrary SQL or database passwords. `value_pattern` and `temporal_consistency` require `expectation_evidence` from a real rule, document, Schema constraint or mapping standard. `functional_dependency`, `referential_integrity`, `join_cardinality` and similar checks must name tables, fields, direction and evidence. Without evidence retain `sample`, `unknown`, `not_checked` or `evidence_gap`.

Check `investigation_count`, coverage and failures: `investigation_count=0` only means no valid investigation was submitted, not that the check passed; `coverage_complete=false` or `source_access_failures` must be disclosed and never called “complete evaluation”. Batch multiple enum/relationship checks; do not rescan dimensions already profiled.

### User-approved actions

- `quality-identity` on stdin: `{"datasource_id":3,"table_name":"crm_lead","field_names":["lead_no"],"note":"User confirmed"}`. Use only after the user explicitly confirmed those fields as the business identity key; report saved only after `status:"applied"` with `verification`. Never auto-configure just because a column is named id/code or has high sample uniqueness.
- `quality-finding` on stdin: `{"finding_id":"...","status":"acknowledged"|"ignored"|"reopen","note":"User's reason"}`. Use only when the user explicitly says “do not change data, mark/ignore/reopen this”. This is a disposition flag, not a fix. Platform readback for `reopen` is `open`. Execute the user's decision to completion and report the real result.

For source-row edits, modeling-scope edits or identity exclusions that this skill does not expose, never invent tool parameters or promise actions; give an executable next step in the platform or hand off to the appropriate native Skill.

## Quality gate

- Clarify purpose first (release readiness, priority to fix, verifying a table, routine check); if unstated, ask once or state the assumed scope.
- Explain only persisted quality/investigation facts. Never invent `issues`; only real affected problems belong in interpretation/recommendations, with `issue_scope` (datasource/table/field), table and field names.
- Optional-field nulls, conditional nulls for unfinished flows, normal enum distributions, and passing uniqueness/reference checks are not problems and should not lower overall conclusions.
- Business identity, global uniqueness, grain, referential integrity and join cardinality require deterministic investigation. Samples only generate hypotheses; never use a small sample to prove pass/fail globally.
- Real rules beat naming guesses. Field type/time/format findings need business rules, Schema or explicit user evidence. Never ask the user to change source NOT NULL or write cleaning scripts, and never print database passwords.
- Do not call unexecuted stages passed. Keep downstream governance risk separate from source six-dimension scores.

## Reply

State which report/investigations and coverage were read, then give the overall conclusion with evidence, real table/field findings (affected count, samples/evidence), downstream governance impact, executable recommendations in the current workbench, and open questions. For a newly started run, report only `runId` and that the platform dialog owns progress; without an `applied` receipt, report only incomplete items and reason.
