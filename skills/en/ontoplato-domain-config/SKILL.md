---
name: ontoplato-domain-config
description: "Export, copy, overwrite-publish, and restore ontology, capability assets, business knowledge, and organization/permission configurations across domains within the same OntoPlato deployment. Business data and A/B databases remain managed by the caller."
compatibility: Requires Node.js 24 or newer and built-in domain administrator credentials for the source and target domains.
---

# OntoPlato Domain Config

This skill delivers one configuration package format and two operations: export and import. Export from a production domain and import into a test domain; after testing and acceptance, export from the test domain and publish back to production. Every import first saves a target backup snapshot; to roll back, import that backup.

Use the bundled [domain-config.mjs](scripts/domain-config.mjs) with no product checkout or npm dependencies. Packages use format 3 (`formatVersion: 3`): business fields and versions come from the backend read-only snapshot, while the script adds the canonical service URL, running product version, and export timestamp. Format 4.1.9 packages must be re-exported after upgrading the source service to 5.0; legacy 5.0 format 2 packages must be re-exported with the current version. Historical acceptance evidence is recorded in [acceptance records](references/acceptance.md).

## Scope

Fixed to the 20 domain configuration tables:

- Complete raw ontology definition (`json_rule`), including dataset description, classes, attributes, relationships, and field mappings.
- All Actions and in-scope Functions. Release packages include only `PUBLISHED` MetricViews and their parameter presets (`metric_view_binding`), whereas automatic backups include all MetricView states and presets so same-domain restore reproduces original states.
- Business knowledge, statuses, tags, and existing retrieval vectors for knowledge, assets, and metric presets.
- Organization tree, positions, member memberships and protection locks, and position assignments.
- Roles, management actions, entry/object policies, row/column policies, role-policy bindings, direct user roles, organization/position grants and shared scopes, and permission user attributes.

Both release packages and backups exclude workflow-generated metrics (along with their parameter presets and dedicated functions) and product-registered action functions; import preserves those retained assets in the target domain. Release packages (`kind: "release"`) also exclude direct object grants pointing to retained assets; when policies are replaced, grants on the target's previous policies pointing to retained assets are removed and reported so they can be re-granted. Automatic backups (`kind: "backup"`) preserve direct grants pointing to retained assets in `object_policy_grant` with the transient boolean marker `retained_asset_target: true` (never stored in DB, allowed only for same-domain backup restore, rejected in release packages).

Business A/B databases, business records, attachments, model/embedding settings, data source connections, agents, MCP services, custom domain skills, scheduled triggers, and conversation history stay in their respective environments. Target A/B databases must expose the same classes/tables, fields, and relationship keys expected by the ontology.

Domain ID, domain name, existing global accounts, passwords, target domain members, and API keys are preserved. Users are matched by exact `loginCode` against global accounts, added to the target domain if already present, or created as ordinary accounts with no default password if absent. Source built-in administrators map to the target built-in administrator without adding the source administrator to the target domain or copying admin keys.

The script uploads the package untouched; the backend selects the mapping mode from the package origin domain, `kind`, and authenticated target domain:

- **Release (`kind: "release"`)**: single-ID objects (including `metric_view_binding`) receive fresh IDs with cross-references rewritten; user account identities keep their IDs. External callers holding fixed Action/Function/MetricView/preset IDs must update them using `idMap` from the import report.
- **Same-domain restore (`kind: "backup"`)**: restricted to restoring into the original domain (`domain.id` must match target), preserving original IDs. Policies, roles, and grants are reconciled to the backup snapshot: existing policies update in place, matching grants stay, missing backup grants restore, post-backup grants are removed; `retained_asset_target: true` grants whose target asset has been deleted are skipped and reported individually; missing in-package references reject the entire package. Pending grants outside the package survive on retained policies and cascade-delete on removed policies with counts reported.

External grants must be confirmed by their owner before import proceeds, and import halts before modifying data if any replaced target Action or Function is referenced by a platform scheduled task. Integrations using a domain API key continue working with the original key.

## Prerequisites

1. Node.js 24 or newer.
2. Built-in domain administrator credentials for the source and target domains (domains pre-created by super admin).
3. Single data-engine instance (permission cache invalidation is performed by the backend after transaction commit; multi-instance coordination is out of scope).
4. Matching Embedding endpoint, model, and vector dimensions in both domains with ready vector status. Release export verifies source vector readiness; import retains existing vectors without regenerating them.

## Configuration

Store credentials only in a private local env file (`chmod 600`), never inside this skill or package files (for example `ONTOMATO_DOMAIN_PASSWORD=...`). Source the env file in the shell without expanding secret values in command arguments, logs, or conversation text.

Prepare one non-secret JSON config per domain:

```json
{
  "url": "https://ontomato.example.com",
  "domainId": "target-domain-id",
  "loginCode": "domain-admin-login",
  "passwordEnv": "ONTOMATO_DOMAIN_PASSWORD"
}
```

To inspect available domains, omit `domainId` and run (`<this-skill>` is the directory this SKILL.md is in):

```sh
node <this-skill>/scripts/domain-config.mjs domains source.json
```

Use the exact same canonical URL for domains on the same deployment; the package records this URL to block accidental cross-deployment imports. Set `"locale": "en"` in the config JSON for English output.

## Execution

Export is read-only. Before publishing, coordinate pausing governance edits and relevant background tasks and ensure target A/B databases are ready. Confirm explicit authorization to overwrite the target domain before running import.

```sh
# Copy production domain to test domain
node <this-skill>/scripts/domain-config.mjs export production.json production-package.json
node <this-skill>/scripts/domain-config.mjs import test.json production-package.json test-before-import.json

# Publish tested domain back to production
node <this-skill>/scripts/domain-config.mjs export test.json tested-package.json
node <this-skill>/scripts/domain-config.mjs import production.json tested-package.json production-before-publish.json

# Restore production from backup (still saves a pre-restore backup first)
node <this-skill>/scripts/domain-config.mjs import production.json production-before-publish.json production-before-restore.json
```

Always use fresh filenames: the script refuses to overwrite existing packages, backups, or reports and writes files with mode `0600`. Keep packages intact—never hand-delete tables or mix data across domains.

The backend first runs version preflight, then the script validates same-service URL, fetches a target backup snapshot, and runs full preflight with both the source package and expected target snapshot. Only after preflight passes does the script save the backup and submit the import inside a single PostgreSQL transaction. If target state changes after backup, the import aborts cleanly.

## Results and Recovery

- On success, the script outputs the target domain, per-table written `counts`, asset/grant exclusion counts, `authorizationChanges`, backup path, and `.result.json` report path (including `idMap` for single-ID tables including `metric_view_binding`).
- `authorizationChanges` is returned by the backend (`removedGrants`, `removedWorkflowGrants`, `removedProductGrants`, `workflowMetrics`, `productFunctions`, `removedPendingGrants`, `preservedGrants`, `restoredGrants`, and `skippedGrants` with `table`, 1-based `row`, `policyId`, `targetKind`, `targetKey`, `verb`, `scope`). The script reports these directly without inferring them locally.
- Any unknown column, invalid row, missing reference, or transaction error rejects the entire import with table name and 1-based row number; all config writes, newly created accounts, and new memberships roll back cleanly.
- Permission cache invalidation is owned by the backend upon transaction commit.
- On HTTP timeout or ambiguous commit state, stop and read target state first—never auto-retry or auto-restore.

Deliver package, backup, and report paths along with actual read-back verification results, without printing passwords, tokens, or API keys.
