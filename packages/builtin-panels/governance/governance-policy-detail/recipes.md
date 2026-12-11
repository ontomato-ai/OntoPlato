# Configure a permission policy

- Shared across applications via entry-wired `catalogPath`, `membersPath`, and `roleDetailPath` (`external: true`). See `ontoplato-permission` for full policy and row/column permission semantics.
- Single-transaction editing: basic fields (`/postName`, `/postType`, `/postDesc`) and permission fields share one `policyForm` (`platform:PermissionPolicy.save`), saved or discarded via `PageHeader` (do not submit parent policy or sort fields).
- Interface policy (`postType === 1`): edit `/managementOperations` (`string[]`) on `policyForm` via the group-rooted per-operation tree (groups select all or show indeterminate; each operation is checked independently with no coupling between Read and Change) and save via `page_action`.
- Entry-and-object policy (`postType === 3`): two tabs (`entry` | `object`) writing to the same form draft (`/entryIds` and each object's `field` / `editField`):
  - `entry`: Application → Entry → Objects file tree. Checking an entry brings its grantable dependencies (including built-in objects) into the shared draft; unchecking revokes exclusive dependencies at their required tier with Undo. Each object row shows and edits its tier directly (built-in objects allow Use only; actions expose Execute + scope and Edit), marks missing dependencies inline, and offers inline Fill.
  - `object`: full domain grantable catalog grouped by layer (Product layer, Capability layer) and kind (collapsed by default), with IME-safe search and a Granted-only toggle.
  - Checking member access links to `#<membersPath>?inspectPolicy=<policyId>`.
- Business data policy (`postType === 2`, `/dataPermissions`): open the class drawer to edit `/dataPermissions/<escapedClass>/fieldPermissions` or `/rowPermission` on `policyForm`, and save via `platform:PermissionPolicy.save`.
- Domain member default policy (`isDomainMemberDefault`): displays `defaultPolicyBanner`, remains editable, and cannot be deleted. Delete non-default policies via `deletePolicy` (`permissionPolicies.delete`), returning to `<catalogPath>`.
