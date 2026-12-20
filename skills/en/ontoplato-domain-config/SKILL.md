---
name: ontoplato-domain-config
description: "Copy or publish a domain's complete configuration (business model, metrics and actions, business knowledge, organization and permissions) to another domain on the same OntoPlato service: use when the user says \"copy production to a test domain\", \"publish the verified test domain back to production\", \"roll back to before the last publish\", or \"export the domain configuration as a backup\". Business databases and records are not migrated. Built-in domain administrators of the source and target domains run it from a terminal outside the platform; use ontoplato-permission to change only this domain's permissions, ontoplato-model-builder only its business model, and ontoplato-capability-builder only its metrics or actions."
compatibility: Node.js 24+
---

# Domain Config

This skill uses the bundled script `node <this-skill>/scripts/domain-config.mjs` (where `<this-skill>` is the directory containing this `SKILL.md`) to export, copy, overwrite-publish, and roll back domain configurations across domains in the same OntoPlato deployment. The active package format version (`formatVersion`), business fields, and legacy compatibility checks are owned and enforced by the backend snapshot and preflight endpoints, while the script attaches the canonical service URL, running product version, and export timestamp; incompatible legacy packages must be re-exported on the current version.

The standard flow exports a production domain into a test domain; after verifying governance changes in test, export the test domain and publish it back to production. Every import saves a target backup snapshot first so rolling back is simply importing that backup.

## Choose the requested scope

| User goal | Action and completion basis |
| --- | --- |
| List accessible domains | Omit `domainId` in the config JSON and run `domains <config.json>`. Read-only. |
| Export or back up a domain | Run `export <config.json> <package.json>`. Read-only snapshot; modifies no domain and never reports an export as published. |
| Copy to test or overwrite-publish | After confirming target domain and overwrite authorization, pausing governance edits and relevant background tasks on both domains, and confirming the target domain's business database is ready, run `import <target.json> <package.json> <backup.json>`. The script runs version and full preflight checks, saves the target backup, and replaces domain config in one transaction. Report per-table counts, excluded items, `authorizationChanges` (especially workflow/product retained-asset grants to re-grant), any fixed-ID caller updates required from `idMap`, and the backup and report paths in plain business terms. |
| Roll back the same domain | Only on explicit request, import the earlier same-domain automatic backup back into its origin domain (still saves a pre-restore snapshot first). |
| Deep read-back or release QA verification | Read [Domain Migration Verification Checklist](references/acceptance.md) only when thorough post-migration read-back or QA acceptance is requested; do not force negative QA tests on routine migrations. |

## Migration scope and boundaries

Fixed to the 22 domain configuration tables (plus the domain's sandbox egress policy):

- Complete raw ontology definition (`json_rule`): dataset description, classes, attributes, relationships, and field mappings.
- All Actions and in-scope Functions. Release packages (`kind: "release"`) include only `PUBLISHED` MetricViews and their parameter presets (`metric_view_binding`), while automatic backups (`kind: "backup"`) include all MetricView states and presets so same-domain restore reproduces original states.
- Business knowledge (statuses and tags) plus existing retrieval vectors for knowledge, assets, and metric presets.
- Organization tree, positions, member memberships and protection locks, and position assignments.
- Roles, management operation policies, entry/object policies, row/column policies, role-policy bindings, direct user roles, organization/position grants and shared scopes, permission user attributes, and derived user attribute definitions.
- Platform rail defaults (`domain_rail_default`): the applications and agents shown to everyone by default; defaults whose matching object is missing in the target domain are skipped on cross-domain release and listed in the report.
- The domain's sandbox egress policy (top-level `sandboxEgressPolicy`, not one of the 22 tables): the domain default policy and egress rules.

**Retained and excluded boundaries:**

- Both release packages and backups exclude workflow-generated metrics (along with their parameter presets and dedicated functions) and product-registered action functions; import retains those assets in the target domain.
- Release packages (`kind: "release"`) also exclude direct object grants pointing to retained assets as well as `AGENT`/`TRIGGER` grants keyed to source-domain private instance IDs (reported under `excludedGrants` in the export summary); any `AGENT`/`TRIGGER` grants still present in the package are type-level `CREATE` grants (empty object key) or cross-domain shared built-in object grants, which are intentionally preserved. When policies are replaced, grants on the target's previous policies pointing to retained assets are removed and reported so they can be re-granted.
- Automatic backups (`kind: "backup"`) preserve direct grants pointing to retained assets in `object_policy_grant` with the transient boolean marker `retained_asset_target: true` (never persisted to DB, allowed only for same-domain backup restore, rejected in release packages).
- Each domain's business databases, business records, attachments, model/embedding settings, data source connections, agents, MCP services, custom domain skills, scheduled triggers, and conversation history stay in their respective environments. The target domain's business databases must provide the same classes/tables, fields, and relationship keys expected by the business model mapping; connection cutover is coordinated by the caller.

**Identity and ID mapping rules:**

- Domain ID, domain name, existing global accounts, passwords, target domain members, and API keys are preserved. Users match by exact `loginCode` against global accounts: existing accounts join the target domain, absent ones are created as ordinary accounts with no default password. Source built-in administrators map to the target built-in administrator without adding the source admin to the target domain or copying admin keys.
- The script uploads the package verbatim; the backend determines mapping mode from package origin domain, `kind`, and authenticated target domain:
  - **Cross-domain release (`kind: "release"`)**: single-ID objects (including `metric_view_binding`) receive fresh IDs with cross-references rewritten; user account IDs stay unchanged. External callers referencing fixed Action/Function/MetricView/preset IDs must update them from `idMap` in the import report.
  - **Same-domain restore (`kind: "backup"`)**: restricted to restoring into the original domain (`domain.id` must match target), preserving original IDs. Matching-ID policies update in place, missing backup grants restore, post-backup grants are removed; `retained_asset_target: true` grants whose target asset no longer exists are skipped and reported individually; missing in-package references reject the entire package.
- Out-of-package grants require owner confirmation of kind and key, and import halts before modifying data if any replaced target Action or Function is referenced by a scheduled trigger. Integrations querying via a domain API key keep using the original key.

## Runtime boundaries and prerequisites

1. **Standalone outside the platform**: run this tool outside platform agent callbacks (Node.js 24+, no product checkout or third-party npm packages required). Backend `/domain-config/*` endpoints explicitly reject platform agent callback credentials and query grants, and require **built-in domain administrator** credentials for source and target domains (excluding super admin and ordinary users; target domains must be pre-created by super admin). Never attempt to invoke it through an in-platform agent callback or bypass identity checks. When a platform-managed conversation is refused or cannot run it, politely explain that this is how the migration tool works rather than a fault: the built-in administrators of both domains run it from a terminal outside the platform; to change one setting in the current domain, use `ontoplato-permission`, `ontoplato-model-builder`, or `ontoplato-capability-builder` directly.
2. **Single data-engine instance**: permission cache invalidation runs server-side upon transaction commit; multi-instance cache coordination is out of scope.
3. **Matching embedding setup**: Embedding endpoint, model, and vector dimensions match across both domains, with source vectors ready (release export checks vector readiness; import reuses stored vectors without re-embedding).

## Configuration and execution

For an existing external connection, omit both `loginCode` and `passwordEnv` to use the administrator connection from the environment or `application.yml`. The configured `domainId` must match the authenticated domain.

Store passwords exclusively in a private local env file (`chmod 600`, e.g., `ONTOMATO_DOMAIN_PASSWORD=...`)—never inside this skill, config JSON, or transcripts.

Prepare one non-secret JSON config per domain (the script handles login and protocol details automatically):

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

```bash
# List domains accessible to an account (omit domainId in source.json)
node <this-skill>/scripts/domain-config.mjs domains source.json

# 1. Export production and copy into test (saves test-before-import.json first)
node <this-skill>/scripts/domain-config.mjs export production.json production-package.json
node <this-skill>/scripts/domain-config.mjs import test.json production-package.json test-before-import.json

# 2. After testing in test, export test and publish back to production
node <this-skill>/scripts/domain-config.mjs export test.json tested-package.json
node <this-skill>/scripts/domain-config.mjs import production.json tested-package.json production-before-publish.json

# 3. Roll back production from backup (still saves a pre-restore snapshot first)
node <this-skill>/scripts/domain-config.mjs import production.json production-before-publish.json production-before-restore.json
```

- Always pass fresh output paths: the script refuses to overwrite existing packages, backups, or `.result.json` reports and creates files with mode `0600`. Never hand-delete tables or mix data across domains.
- The script automatically runs version/format preflight → same-service URL check → fetch target backup snapshot → full preflight → write local backup → single transaction validating expected snapshot and replacing domain config → server-side permission cache invalidation on commit. If target state changes after backup, import aborts cleanly.

## Results, failures, and timeouts

- On success, prints target domain, per-table `counts`, excluded asset/grant counts, `authorizationChanges` (`removedGrants`, `removedWorkflowGrants`, `removedProductGrants`, `workflowMetrics`, `productFunctions`, `preservedGrants`, `restoredGrants`, `skippedGrants`, and human-readable `notices`), the rail defaults a cross-domain release could not carry because the target domain has no matching object (`skippedRailDefaults`), backup path, and `<BACKUP>.result.json` report path (full `idMap` lives in the report file).
- Any unknown column, invalid field, missing reference, or transaction failure rejects the entire import with table name and 1-based row number; all config writes, newly created accounts, and new domain memberships roll back cleanly.
- On HTTP timeout or ambiguous commit state, stop and inspect live target state first—never auto-retry or auto-restore.
- Never print passwords, tokens, or API keys in output; when deep post-migration verification or release QA is requested, follow [Domain Migration Verification Checklist](references/acceptance.md).
- Report to users in business language: what configuration moved, what was skipped or must be re-granted, what external callers must update, and where the backup is; do not list internal table or field names, `formatVersion`, or the full `idMap` unless asked.
- When authentication or permission is refused, say which step stopped: only the built-in domain administrators of the source and target domains are accepted, so super admins and ordinary members are refused and the respective domain administrators must run it; if the target domain does not exist, a super admin must create it first. None of these is a platform defect or product feedback.
