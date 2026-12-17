# Domain Migration Verification Checklist

Use sections 1–3 when detailed post-migration read-back is requested. Section 4 covers backup-restore and negative-boundary QA checks for release or regression verification—do not manufacture failure cases during routine domain migrations. Do not rely solely on exit codes or row counts to confirm equivalence.

## 1. Export and release boundaries

- [ ] `export` produces a package matching the backend's current format version with mode `0600`, and release export is rejected when source vectors are not ready.
- [ ] Release packages (`kind: "release"`) contain only `PUBLISHED` MetricViews and their parameter presets (`metric_view_binding`), excluding workflow metrics, product functions, and direct grants targeting retained assets.
- [ ] After cross-domain publication, the source domain remains untouched; the target domain's built-in administrator is preserved and the source built-in administrator is not added to the target domain.

## 2. Assets, presets, and ID mapping

- [ ] Read-back on the target domain matches ontology definitions (`json_rule`), Actions, Functions, MetricViews, metric presets (`metric_view_binding`), and business knowledge in counts, content, and parent-child references.
- [ ] `<BACKUP>.result.json` includes a complete `idMap` for all single-ID tables (including `metric_view_binding`), and any external callers referencing fixed asset IDs have been updated accordingly.
- [ ] Imported knowledge and asset retrieval vectors return expected recall results without re-embedding.

## 3. Accounts, organizations, and permission alignment

- [ ] Existing global accounts reuse by exact `loginCode` and join the target domain; absent accounts are created as ordinary accounts without a default password and bound to permission attributes; existing API keys stay valid after both migration and restore.
- [ ] Organization tree, member locks, position assignments, roles, all three policy types, full-data flags, shared org scopes, and user-attribute row permissions read back consistently, with permission cache invalidated upon transaction commit.
- [ ] Review `authorizationChanges` and `notices` in the report: verify `removedWorkflowGrants`, `removedProductGrants`, and `skippedGrants` are handled or re-granted as needed.

## 4. Same-domain restore and negative-boundary checks (release/regression QA only)

- [ ] Importing a same-domain automatic backup (`kind: "backup"`) preserves original IDs, restores unpublished MetricViews and presets, removes post-backup grants, restores grants on still-existing retained assets, and lists grants for deleted retained assets in `skippedGrants`.
- [ ] Invalid operations are rejected cleanly: cross-service URL imports, incompatible legacy package versions, cross-domain backup imports, `retained_asset_target` inside a release package, or unknown columns / invalid rows / missing references fail with table name and 1-based row number while rolling back all config writes, newly created accounts, and new domain memberships.

Test domains and accounts are created and cleaned up by the verifier; store packages, backups, reports, and permission evidence privately and never bundle them inside the skill.
