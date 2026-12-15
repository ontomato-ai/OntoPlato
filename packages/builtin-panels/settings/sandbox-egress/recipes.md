# Sandbox egress (`builtin-product-sandbox-egress`)

Settings panel for configuring domain-level sandbox outbound network rules and inspecting egress audit records.

## Common flows

- **Inspect deployment policy**: open `tab = "policy"` (default) to inspect the read-only `policySummary` and `deploymentRules` derived from `SANDBOX_EGRESS_POLICY`.
- **Edit domain egress policy**: modify `/defaultAction` (`ask` or `deny`) or add/edit rows in `/rules` (`domain`, optional `methods`, `action`, optional `note`) in `policyForm`, then save via `platform:SandboxEgressPolicy.save`.
- **Browse egress records**: switch `state.tab = "records"`, filter by `decision`, `sourceKind`, `method`, or `keyword`, and set `state.selectedRecord` to `{ className: "platform:SandboxEgressRecord", primaryKey: "<id>" }` to view the full record metadata.
