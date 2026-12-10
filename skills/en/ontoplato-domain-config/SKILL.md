---
name: ontoplato-domain-config
description: "Export, copy, overwrite-publish, and restore ontology, capability assets, business knowledge, and organization/permission configurations across domains within the same OntoPlato deployment (format 3). Business data and A/B databases remain managed by the caller."
compatibility: Node.js 24+
---

# Domain Config

This skill delivers one configuration package format (`formatVersion: 4`) and two operations: export and import. Format 3 packages exported by 5.0 still import, with no derived user attribute definitions. The standard flow exports a production domain into a test domain; after governance testing and acceptance, export the test domain and publish it back to production. Every import saves a target backup snapshot first so rolling back is simply importing that backup.

Run the bundled script `node <this-skill>/scripts/domain-config.mjs` (where `<this-skill>` is the directory containing this `SKILL.md`), with no platform callback dependency, product checkout, or npm packages required. Business fields and format version come from the backend read-only snapshot, while the script attaches the canonical service URL, running product version, and export timestamp. See the [Domain Migration Verification Checklist](references/acceptance.md) for post-migration checks.

## Migration scope

Fixed to the 21 domain configuration tables:

- Complete raw ontology definition (`json_rule`): dataset description, classes, attributes, relationships, and field mappings.
- All Actions and in-scope Functions. Release packages (`kind: "release"`) include only `PUBLISHED` MetricViews and their parameter presets (`metric_view_binding`), while automatic backups (`kind: "backup"`) include all MetricView states and presets so same-domain restore reproduces original states.
- Business knowledge (statuses and tags) plus existing retrieval vectors for knowledge, assets, and metric presets.
- Organization tree, positions, member memberships and protection locks, and position assignments.
- Roles, management operation policies, entry/object policies, row/column policies, role-policy bindings, direct user roles, organization/position grants and shared scopes, permission user attributes, and derived user attribute definitions.

**Retained and excluded boundaries:**

- Both release packages and backups exclude workflow-generated metrics (along with their parameter presets and dedicated functions) and product-registered action functions; import retains those assets in the target domain.
- Release packages (`kind: "release"`) also exclude direct object grants pointing to retained assets as well as `AGENT`/`TRIGGER` grants keyed to source-domain private instance IDs (reported under `excludedGrants` in the export summary); any `AGENT`/`TRIGGER` grants still present in the package are type-level `CREATE` grants (empty object key) or cross-domain shared built-in object grants, which are intentionally preserved. When policies are replaced, grants on the target's previous policies pointing to retained assets are removed and reported so they can be re-granted.
- Automatic backups (`kind: "backup"`) preserve direct grants pointing to retained assets in `object_policy_grant` with the transient boolean marker `retained_asset_target: true` (never persisted to DB, allowed only for same-domain backup restore, rejected in release packages).
- Business A/B databases, business records, attachments, model/embedding settings, data source connections, agents, MCP services, custom domain skills, scheduled triggers, and conversation history stay in their respective environments. Target A/B databases must provide the same classes/tables, fields, and relationship keys expected by the ontology; connection cutover is coordinated by the caller.

**Identity and ID mapping rules:**

- Domain ID, domain name, existing global accounts, passwords, target domain members, and API keys are preserved. Users match by exact `loginCode` against global accounts: existing accounts join the target domain, absent ones are created as ordinary accounts with no default password. Source built-in administrators map to the target built-in administrator without adding the source admin to the target domain or copying admin keys.
- The script uploads the package verbatim; the backend determines mapping mode from package origin domain, `kind`, and authenticated target domain:
  - **Cross-domain release (`kind: "release"`)**: single-ID objects (including `metric_view_binding`) receive fresh IDs with cross-references rewritten; user account IDs stay unchanged. External callers referencing fixed Action/Function/MetricView/preset IDs must update them from `idMap` in the import report.
  - **Same-domain restore (`kind: "backup"`)**: restricted to restoring into the original domain (`domain.id` must match target), preserving original IDs. Matching-ID policies update in place, missing backup grants restore, post-backup grants are removed; `retained_asset_target: true` grants whose target asset no longer exists are skipped and reported individually; missing in-package references reject the entire package. Pending grants outside the package stay on retained policies and cascade-delete on removed policies with counts reported.
- Out-of-package grants require owner confirmation of kind and key, and import halts before modifying data if any replaced target Action or Function is referenced by a scheduled trigger. Integrations querying via a domain API key keep using the original key.

## Connection and prerequisites

1. Node.js 24+, runnable standalone outside the platform (authenticates via `GET /api/data-query/sso/publicKey` RSA PKCS#1 v1.5 encryption and `POST /api/data-query/sso/doLogin`).
2. Built-in domain administrator credentials for source and target domains (domains pre-created by super admin).
3. Single data-engine instance (permission cache invalidation runs server-side upon transaction commit; multi-instance coordination is out of scope).
4. Matching Embedding endpoint, model, and vector dimensions across both domains, with source vectors ready (release export checks vector readiness; import reuses stored vectors without re-embedding).

## Configuration

Store passwords exclusively in a private local env file (`chmod 600`, e.g., `ONTOMATO_DOMAIN_PASSWORD=...`)—never inside this skill, config JSON, or transcripts.

Prepare one non-secret JSON config per domain:

```json
{
  "url": "https://ontoplato.example.com",
  "domainId": "target-domain-id",
  "loginCode": "domain-admin-login",
  "passwordEnv": "ONTOMATO_DOMAIN_PASSWORD"
}
```

- Domains on the same deployment must share the exact same canonical `url` (packages record this URL to prevent accidental cross-deployment imports).
- Output language follows this skill's language directory by default (falling back to English when unrecognized); set `"locale": "en"` or `"locale": "zh-CN"` in the config JSON to override notices and reports explicitly.
- To list domains accessible to an account, omit `domainId` and run:

```bash
node <this-skill>/scripts/domain-config.mjs domains source.json
```

## Execution

Export is read-only. Before running import, confirm explicit authorization to overwrite the target domain, pause governance edits and relevant background tasks on both domains, and verify A/B database readiness:

```bash
# 1. Export production and copy into test (saves test-before-import.json first)
node <this-skill>/scripts/domain-config.mjs export production.json production-package.json
node <this-skill>/scripts/domain-config.mjs import test.json production-package.json test-before-import.json

# 2. After testing and acceptance, export test and publish back to production
node <this-skill>/scripts/domain-config.mjs export test.json tested-package.json
node <this-skill>/scripts/domain-config.mjs import production.json tested-package.json production-before-publish.json

# 3. Roll back production from backup (still saves a pre-restore snapshot first)
node <this-skill>/scripts/domain-config.mjs import production.json production-before-publish.json production-before-restore.json
```

- Always pass fresh output paths: the script refuses to overwrite existing packages, backups, or `.result.json` reports and creates files with mode `0600`. Never hand-delete tables or mix data across domains.
- Import sequence: version/format preflight (`/domain-config/preflight/version`) → same-service URL check → fetch target backup snapshot → full preflight (`/domain-config/preflight`) → write local backup → single PostgreSQL transaction validating expected snapshot, resolving members/IDs, running owner validation across all 21 tables, and replacing data → server-side permission cache invalidation upon commit. If target state changes after backup, import aborts cleanly.

## Results and rollback

- On success, prints target domain, per-table `counts`, excluded asset/grant counts, `authorizationChanges` (`removedGrants`, `removedWorkflowGrants`, `removedProductGrants`, `workflowMetrics`, `productFunctions`, `removedPendingGrants`, `preservedGrants`, `restoredGrants`, `skippedGrants`, legacy interface conversion details `managementGroupChangeImpliesRead` and `managementGroupReconfigurationRequired`, and human-readable `notices`), backup path, and `<BACKUP>.result.json` report path (full `idMap` lives in the report file). Importing a legacy package carrying `management_policy_operation` converts interface grants under the non-widening rules: full group coverage imports at that level, full CHANGE without READ imports as CHANGE and records `managementGroupChangeImpliesRead`, and partial groups are skipped and listed in `managementGroupReconfigurationRequired` while import completes normally.
- Any unknown column, invalid field, missing reference, or transaction failure rejects the entire import with table name and 1-based row number; all config writes, newly created accounts, and new domain memberships roll back cleanly.
- On HTTP timeout or ambiguous commit state, stop and inspect live target state first—never auto-retry or auto-restore.
- Deliver package, backup, and report paths along with read-back verification results (see [Domain Migration Verification Checklist](references/acceptance.md)), without printing passwords, tokens, or API keys, and never report an export alone as a completed publication.
