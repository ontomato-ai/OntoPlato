# Acceptance Scope

## Historical Acceptance Record (2026-10-29, 4.1.1 Baseline)

On 2026-10-29, metadata structure and user/domain/permission APIs were verified against the `v4.1.1` baseline across two dedicated test domains on the same deployment.

The test environment data-engine image reported `4.1.2-dev`, so this evidence represents the 4.1.1 source baseline verified on the designated test environment without replacing the application image.

Verified items:

- Production export, cross-domain copy, tested release publish back to production, and automatic pre-import backup restore.
- Release packages contained only published MetricViews; backup restore recovered unpublished MetricViews.
- System-generated assets, standalone Functions, and shared Functions across multiple MetricViews with new ID mapping.
- Source domain remained untouched; target domain was replaced and restored cleanly.
- Existing global accounts were reused and joined to the target domain; missing accounts were recreated and re-linked to permission attributes.
- Target built-in administrator was preserved without joining the source administrator.
- Original API keys and account IDs remained valid after copy and restore.
- Organization hierarchy, member protection locks, position assignments, role policies, all-data flags, shared organization scopes, and permission user attributes.
- Effective row permission read-back and knowledge retrieval via live Embedding search.
- CLI export, import, backup, and ID mapping report generation.
- Real PostgreSQL insertion failure rollback verified that prior DELETE and INSERT operations rolled back completely without emptying target configuration.

Business A/B database copying, business data writes, Action/Function runtime execution, external fixed-ID caller updates, and multi-instance cache coordination were outside the scope of that acceptance run.

## Format 3 (5.0) Live Environment Acceptance (Pending)

As of 2026-11-30, format 3 (`formatVersion: 3`) CLI and documentation changes are pending full end-to-end verification against an integrated 5.0 backend in an isolated environment:

- Metric parameter presets (`metric_view_binding`): verify both same-domain restore (IDs preserved) and cross-domain release (new IDs mapped in `idMap.metric_view_binding`), including preset counts, content, existing vectors, and parent references.
- Same-domain backup ID preservation and grant reconciliation: verify original IDs remain intact, grants on existing workflow metrics/functions and product functions restore to backup state, post-backup grants are removed, pending grants on retained policies survive, and `removedPendingGrants` accurately counts grants removed with deleted policies.
- Skipped grants and boundary guards for deleted retained assets: verify restore succeeds with `skippedGrants` detailing table, 1-based row, policy, target, verb, and scope when a retained asset was deleted; verify release packages with `retained_asset_target`, cross-domain backup imports, and missing in-package asset references are rejected.
- All 20 tables owner validation and transaction rollback: inject invalid rows/unknown columns per table to confirm rejection with exact table name and 1-based row number and full rollback of config, newly created accounts, and memberships.
- Legacy package preflight, vector readiness gate, and backend cache invalidation: confirm 4.1.9 upgrade guidance via `/domain-config/preflight/version`, format 2 re-export guidance, source vector readiness check on release export, and backend permission cache invalidation on commit.

Test domains and accounts are created and cleaned up by the verifier; configuration packages and permission evidence are sensitive and never distributed with this skill.
