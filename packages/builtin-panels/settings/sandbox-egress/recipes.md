# Sandbox egress (`builtin-product-sandbox-egress`)

Settings panel for configuring domain-level sandbox outbound network rules and inspecting egress audit records.

## Common flows

- **Inspect deployment policy**: open `tab = "policy"` (default) to inspect the read-only `policySummary` and `deploymentRules` derived from `SANDBOX_EGRESS_POLICY`.
- **Edit domain egress policy**: modify `/defaultAction` (`inherit`, `ask`, or `deny`) or add/edit rows in `/rules` (`domain` — domain name, IP address, or CIDR range; optional `methods`, `action`, optional `note`) in `policyForm`, then save via `platform:SandboxEgressPolicy.save`. Leaving `methods` empty forwards HTTPS via raw `CONNECT` passthrough (preserving private CA verification).
- **Browse egress records**: switch `state.tab = "records"`, filter by `decision`, `sourceKind`, `method` (including `CONNECT` for passthrough HTTPS tunnels), or `keyword`, and set `state.selectedRecord` to `{ className: "platform:SandboxEgressRecord", primaryKey: "<id>" }` to view the full record metadata.
