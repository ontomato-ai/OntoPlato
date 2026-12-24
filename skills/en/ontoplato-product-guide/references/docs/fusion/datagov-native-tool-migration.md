# Legacy DataGov Python Harness → OntoPlato native Agent migration inventory

Date: 2026-12-23. Scope: the legacy `services/data-gov-api/backend` Harness Skills/Tool Registry, compared with the current OntoPlato native GeWu `skills/zh`, presets, Workbench `gewu` operations and DataGov REST APIs.

## Inventory

- **29** legacy Skills under `services/data-gov-api/backend/skills/`.
- **142** Tool definitions after merging `tools/_meta/tool_registry.json` with per-tool asset metadata; **132** have `enabled_for_harness=true`.
- Native surfaces: `applications/data-governance/component-package/modeling`, `packages/workbench-server/src/services/gewu`, `packages/builtin-panels/governance/datagov-workbench/projections.json`, `skills/zh/ontoplato-gewu-*`, and the general platform Skills.

The question is which capabilities must become **native Agent-callable tools**. The native Agent Runtime remains the only execution runtime; do not restore the legacy Python Harness Agent/LLM/scheduling chain. Deterministic DataGov business logic still used by pages or services remains behind DataGov REST APIs.

## Rules

1. **Must migrate**: DataGov-specific reads/writes needed by a business loop that have no controlled native Agent entry. The native wrapper must resolve project, permissions, credentials and confirmation on the Workbench server; never expose arbitrary URLs, SQL, environment variables or old session IDs to the model.
2. **Already native**: do not duplicate an existing native Skill, CLI, Workbench operation or page service. Fill only the gap, never copy the old Python implementation and old prompts.
3. **Do not migrate**: generic tools already supplied by the platform runtime (ask, jobs, memory, attachments, MCP, artifacts), and general tools superseded by native Skills/services.
4. **Low priority (P2)**: legacy batch generation, sample data, industry/model-library tools that are not needed by the current native GeWu core loop.

## Migrated so far

| Legacy capability | Native destination | Status |
| --- | --- | --- |
| `ontology-modeling`, `ontology-direct-mapping`, `ontology-incremental-modeling`, `ontology-modeling-report`, `mapping-rule-design` | `gewu-ontology-modeling`, `gewu-ontology-direct-mapping`, `gewu-ontology-incremental-modeling`, `gewu-ontology-modeling-report`, `gewu-mapping-rule-design`, plus `ontoplato-gewu-modeling` commands | Migrated in the earlier native fusion; old code was kept as backend reference and not deleted |
| Core `business-requirements-interview` loop | Native preset `gewu-knowledge`, Skill `ontoplato-gewu-knowledge`, CLI `knowledge`, `knowledge-save`, `profile`; DataGov `/v1/knowledge/interview-notes` | First native version: 8 phases, objects/relations/terms/rules/flows/minutes save and readback, controlled field profile |
| `business-question-generation` | Native Skill `ontoplato-gewu-questions`, commands `questions`, `question-save` | Migrated in this batch: the native Agent itself generates and saves business questions from business goals/knowledge; no legacy LLM-generation tool copy |
| `ontology-question-validation` | `ontoplato-gewu-questions` with `question-paths`, `question-validate`; read-only DataGov `/v1/ontology/questions/support-paths`, existing `/v1/ontology/questions/validate` | Migrated in this batch: deterministic directed path search and answerability validation persistence, both through governed Workbench operations |
| `analytics-semantic-extraction` | Native Skill `ontoplato-gewu-semantics`, commands `semantics`/`semantic-context`/`semantic-validate`/`semantic-save`/`semantic-delete`/`semantic-publish`; existing deterministic adapters exposed through new `/v1/analytics-semantics/context`, `/validate`, `/apply` | Migrated: term/rule maintenance, question coverage checks, reference/overlap reports and publishing to the OntoPlato query knowledge index; no legacy LLM generator copy |
| `data-quality-assessment` | Native Skill `ontoplato-gewu-quality`, commands `quality-report`/`quality-findings`/`quality-investigate`/`quality-start`/`quality-identity`/`quality-finding`; new `/v1/quality/investigate` reuses deterministic investigation adapter and other REST quality APIs | Migrated: report interpretation, bounded investigation, independent quality run, business keys and finding disposition; source-row/modeling-scope actions are not fabricated and remain on existing native entry points |
| `knowledge-extraction` | Native Skill `ontoplato-gewu-extraction`, commands `documents`/`document-chunks`/`extraction-input`/`document-structure`/`document-candidates`/`structured-facts`/`mining-ledger`/`mining-ledger-update`/`knowledge-save-candidates`/`knowledge-finalize`; new `/v1/knowledge/extraction/read\|write/{kind}` reuses deterministic extraction adapters | Migrated: documents/chunks/structure/candidates/structured facts, mining ledger, evidence-linked candidate save and finalization; `inspect_uploaded_file` and rich flow-canvas editing remain P2 |

New native operations in this batch: `readBusinessQuestions`, `saveBusinessQuestion`, `searchQuestionSupportPaths`, `saveQuestionValidation`, `readAnalyticsSemantics`, `loadAnalyticsSemanticContext`, `validateQuestionSemantics`, `applyAnalyticsSemantics`, `publishAnalyticsSemantics`, `readQualityReport`, `readQualityFindings`, `investigateDataQuality`, `startQualityRun`, `configureQualityIdentity`, `updateQualityFindingStatus`, `readKnowledgeDocuments`, `readKnowledgeDocumentChunks`, `readKnowledgeExtraction`, `applyKnowledgeExtraction`. All are project-scoped. Agent writes still require native platform confirmation and readback.

## Quick-import follow-up (first version, still in progress)

- Added native Skill `ontoplato-gewu-import` with `import-layout` (Excel header suggestion) and `import-file` (reads a readable workspace path; currently `.xlsx/.xls/.csv/.tsv/.sql`, 20 MB cap; native confirmation then upload, file-source creation, native file-onboarding pipeline and source readback).
- General strategy (corrected again by the user, based on the legacy prepared-table design): do not build one platform parser per unpredictable format, and do not force everything into Excel/CSV. The Agent parses with code and emits standard table files, preferring **Parquet** (stable types, columnar) with CSV/TSV fallback, plus a JSON manifest (`tables`/`manifest_path`) describing table names, sources and column metadata. The legacy `import_prepared_tables`/`prepared_table_import` then streams rows into the system in batches. Native now exposes the `import-tables` prepared-table bridge (`/v1/data-access/prepared-tables/import`): the Agent passes a JSON manifest (`manifest_path` or inline `tables`), and the platform reads local Parquet/CSV/TSV/XLSX through legacy `import_prepared_table`, streaming rows in batches, checking counts and returning source receipts. It is not a new format parser. Legacy `manage_source_data.import_rows` inline JSON rows was retired on 2026-10-15; only ≤500-row manual repairs remain.
- Still not migrated: the full legacy template-modal header-role UI, SQL-dump-specific `inspect_sql_dump/import_sql_dump` diagnostics (unsupported_constructs/missing primary keys), and the legacy Harness-workspace entry for `import_prepared_tables` / `import_normalized_workbook` (native now uses Agent-written code + one standard-XLSX entry instead of per-format bridges). **These are quick-import P0 work and are not complete; the first version must not be described as full parity.**

- API-source drafts can now be read/created/updated/probed/committed through native `api-drafts`, `api-draft`, `api-source-apply` over the existing REST; credentials still use the existing platform entry and are not exposed to CLI receipts.
- Existing native manual entry remains usable; the import Skill explicitly rejects JSON/Parquet rather than pretending support.

## Per-Skill disposition

| Legacy Skill | Decision | Native destination / remaining work |
| --- | --- | --- |
| `business-requirements-interview` | **Migrated** | `gewu-knowledge` + `ontoplato-gewu-knowledge`; industry-pack browsing remains P2 |
| `business-question-generation` | **Migrated in this batch** | `ontoplato-gewu-questions` + `questions`/`question-save` |
| `ontology-question-validation` | **Migrated in this batch** | `ontoplato-gewu-questions` + `question-paths`/`question-validate` |
| `ontology-modeling` | **Already native** | `gewu-ontology-modeling` + `ontoplato-gewu-modeling` CLI (`write`, `model`, `mappings`, …) |
| `ontology-direct-mapping` | **Already native** | `gewu-ontology-direct-mapping` + native direct-mapping operations |
| `ontology-incremental-modeling` | **Already native** | `gewu-ontology-incremental-modeling` + incremental workbench |
| `mapping-rule-design` | **Already native** | `gewu-mapping-rule-design` + mapping canvas/trial/compile operations |
| `ontology-modeling-report` | **Already native** | `gewu-ontology-modeling-report` + report projection |
| `knowledge-extraction` | **Migrated** | `ontoplato-gewu-extraction` + native `documents`/`document-chunks`/`extraction-*`/`mining-ledger*`/`knowledge-save-candidates`/`knowledge-finalize`; reuses deterministic adapters, keeping evidence rejection and ledger validation |
| `analytics-semantic-extraction` | **Migrated** | `ontoplato-gewu-semantics` + native `semantic-*` commands; new `/v1/analytics-semantics/context\|validate\|apply` reuse deterministic adapters; `publish-native` publishes confirmed terms/rules |
| `data-quality-assessment` | **Migrated** | `ontoplato-gewu-quality` + native `quality-*` commands; report/finding reads, targeted investigation, independent run, business keys and finding disposition; source-row/modeling-scope edits remain on existing native entry points |
| `api-source-onboarding` | **Partially replaced, P2** | Native already has `saveDatasource`, `testApiSource`, `discoverApiSourceResources`, `fetchApiSourceSchema`, `previewApiSource`; legacy API draft/credential request/contract material tools are not migrated yet |
| `ai-schema-recognition` | **Partly replaced; do not port whole** | Native source reads, structure recognition, prescan, table/profile and source monitoring exist. Legacy upload/SQL dump/batch-import adapters should not be duplicated; add only entry points with a real gap |
| `structure-normalization` | **P2** | Native source onboarding/file upload covers part; legacy prepared-table import not migrated to avoid a second import chain |
| `data-sync-flow-orchestration` | **Do not migrate (replaced)** | Native data-sync panel/service owns this; do not restore old Python sync-flow Agent scripts |
| `data-sync-script-development` | **Do not migrate (replaced)** | Same as above |
| `industry-knowledge-generation` | **P2** | Not required by the current native GeWu modeling loop |
| `model-library-generation` | **P2** | Legacy industry template generator, not on the core loop |
| `ontology-capability-design` | **P2** | Legacy DataGov ontology capability drafts are unmigrated; platform `ontoplato-capability-builder` is related but not the same draft model |
| `ontology-knowledge-qa` | **Needs product decision / P2** | Native `ontoplato-query`/`ontoplato-data-retrieval` target the platform ontology; legacy DataGov knowledge QA is not directly equivalent and must not be presented as migrated |
| `ontology-synthetic-data-generation` | **P2** | Sample data/contract validation, not core to the current loop |
| `platform-ontology-sync` | **P2** | Legacy pull/align tool unmigrated; if needed, bridge through the platform ontology API instead of copying Python internals |
| `project-fact-query` | **P2** | Legacy DataGov project-fact query; native query Skills are not yet the same domain bridge |
| `harness-runtime-utilities` | **Do not migrate** | Native Agent Runtime provides file/artifact/run capabilities |
| `mcp-connector-offline` | **Do not migrate** | Native MCP connection, discovery and call capability exists |
| `platform-handbook` | **Do not migrate (replaced)** | Native `ontoplato-product-guide` and `ontoplato-page-operator` replace legacy UI navigation handbook |
| `skill-creator` | **Do not migrate (replaced)** | Native `ontoplato-agent-builder`, `ontoplato-capability-builder` and Skill authoring replace legacy `create_skill`/`import_skill` |
| `tool-creator` | **Do not migrate (replaced)** | Native capability/adapter builder Skills replace the legacy creator |
| `system-log-triage` | **Do not migrate (replaced)** | Native `ontoplato-ops-diagnosis` replaces `inspect_runtime_logs` |

## P2 and migration boundaries

### P2 (tracked, not blocking current chat)

> The knowledge-extraction core is migrated; items below are the remaining tail.

- Industry material/templates: `list_industry_knowledge_packs`, `read_industry_knowledge_context`, `apply_industry_knowledge_operations`, `generate_industry_knowledge_pack`, model library generation;
- Sample data/capability design: `generate_sample_data`, `validate_synthetic_data`, `validate_ontology_generation_contract`, `draft_ontology_capability`, `read_ontology_capability_draft`, `save_ontology_capability_draft`, `validate_ontology_capability`;
- Platform sync/project-fact QA: `pull_platform_ontology`, `project-fact-query` related;
- API source drafts: `create_api_source_draft`, `update_api_source_draft`, `validate_api_source_draft`, `commit_api_source_draft`, `read_api_source_draft`, `probe_api_source`, `read_api_contract_material`, `request_api_credentials` (keep native `saveDatasource`/`sourceAction` first; add on real API-source demand).

### Do not migrate (native runtime/service replaces them)

Generic runtime keys: `ask`, `job`, `job_kill`, `job_list`, `job_output`, `skill`, `list_available_tools`, `invoke_tool`, `conversation_goal`, `manage_memory`, `recall`, `search_memory`, `retain`, `search_conversations`, `reflect`, `render_mermaid`, `resolve`, `refresh_workbench_view`, `read_execution_context`, `read_artifact`, `write_artifact`, `publish_workspace_artifact`, `resolve_ui_navigation`, `inspect_runtime_logs`, `create_skill`, `import_skill`, `call_mcp_tool`, `discover_mcp_server`. Native equivalents are the platform runtime, artifacts/files, MCP, product guide/page operator, agent/capability builders and ops diagnosis.

Legacy sync orchestration keys (`run_sync_flow`, `dry_run_sync_flow`, `publish_sync_flow`, `publish_sync_script`, `schedule_sync_flow`, `set_sync_schedule_enabled`, `list_sync_schedules`, `read_sync_*`, `cancel_sync_run`, `retry_sync_run`, `run_sync_schedule_now`) are owned by the native sync service/panel and are not recreated as Python Harness Agent tools.

## Order

1. Done: core modeling/mapping, interview and knowledge extraction (documents/chunks/evidence/candidates/ledger), field profiles, business question save/validate, analytics semantics maintenance/publish, and data-quality interpretation/targeted investigation.
2. P2 by real user entry points. Do not pour all 142 legacy tools into the Agent tool pool just to match a count.

## Draft structure changes and explicit field mappings

Native GeWu now supports `structure-preview`, `write action=apply_operations`, versioned `mapping-diagnose`, and `write action=field_mappings`. Both writers follow the native Skill, named platform operation and deterministic DataGov transaction. They do not revive the legacy Harness or call source services directly.

- Stable-key plans support local object, attribute, relationship and domain additions, deletions and renames, domain moves, relationship rewiring, and same-source equivalent-identity attribute/direct-mapping migration. Previews separate explicit deletions, included cascades, additions, rewiring, migrations and net changes. The original five additive actions remain available.
- Choosing a plan does not approve deletion. Trusted platform confirmation binds the complete plan, current draft, domain, project, ontology, session, run and current user. Execution rechecks permissions, versions and dependencies under the write lock. Changed plans require a new preview. Automatic mode, cancellation, model-supplied consent, cross-domain requests and replay cannot execute. Changes, identity retirement, mappings and audit commit atomically. Failures roll back, and unknown outcomes require readback without retry.
- Distinct source identities, multiple writers, complex conversions, physical bindings, bridges and validation jobs remain blocked until a verifiable migration exists. This operation cannot force such a migration or rebuild the entire model. Only proven equivalent duplicate system identities can retire with audit history. Business mappings cannot silently disappear.
- Diagnosis reads cached metadata and separately counts source references, definitions and executable rules. Subsequent pages require the first page's `expected_revision`. Explicit additions can fill attributes without automatic mapping rows while protecting manual mappings, identities, locks and existing dispositions. Missing lineage never permits forced mapping.
- The mapping batch and its targeted compilation/sample validation share the same versioned parameter-bound human confirmation. Saved definitions, compiler output, rejections and validation are reported separately. Definition coverage does not establish synchronization readiness. Existing save, compile and validation services are reused without introducing a business stage.
- After confirmation, the existing `writeOntology` receipt refreshes the DataGov model and mappings. Synthetic callbacks and SQLite transactions do not establish live conversation, browser refresh or PostgreSQL concurrency acceptance.
- Structure refusals carry fixed categories and authorized stable keys. The CLI authors the next-step text and reports whole-batch zero writes without forwarding error bodies. Identity conflicts, physical relationships and mapping migration identify the required evidence. An invalid preview creates no confirmation or trial write.
- Mapping reads and saves reuse the DataGov source list's project-access boundary and recheck the current user server-side. Unproven sources never enter diagnostic rows, counts, type evidence, proposals or trials. Missing access does not establish source nonexistence. Business modeling exclusions remain separate, and pages share one snapshot revision.
- Mapping confirmation lists the entire batch with every source, target, conversion mode, safe option and complete parameter/evidence digest. Native questions and human dialogs share the same details while keeping sample values and conversion literals private. Any row or parameter change invalidates the old confirmation with zero writes and requires renewed diagnosis and confirmation.
