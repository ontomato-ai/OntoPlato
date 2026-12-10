# Configure a permission policy

- Shared across applications via entry-wired `catalogPath`, `membersPath`, and `roleDetailPath` (`external: true`). See `ontoplato-permission` for full policy and row/column permission semantics.
- Single-transaction editing: basic fields (`/postName`, `/postType`, `/postDesc`) and permission fields share one `policyForm` (`platform:PermissionPolicy.save`), saved or discarded via `PageHeader` (do not submit parent policy or sort fields).
- Interface policy (`postType === 1`): edit `/managementGroups` on `policyForm` via `fill_form` (assigning `"READ"`, `"CHANGE"`, or `"none"` per owner-declared function group; mixed groups grant view automatically when change is granted) and save via `page_action`.
- Entry-and-object policy (`postType === 3`): two tabs (`entry` | `object`) from the owner's `grantVocabulary`:
  - `entry`: add entries through **Add entries** (`policyAccess.previewEntryGrant` -> `policyAccess.grantEntries`); `/entryIds` is read-only.
  - `object`: edit `/objectGrants` (all 10 object kinds in one table with kind filter, IME-safe search, and Add Object picker) and `/createKinds` (creatable object types) on `policyForm`, then save via `platform:PermissionPolicy.save`.
  - Pending grants in the page header: `policyAccess.listPending` + `policyAccess.resolvePending`; checking member access links to `#<membersPath>?inspectPolicy=<policyId>`.
- Business data policy (`postType === 2`, `/dataPermissions`): switch class via `present` on `selectedClass` (`deepLink: true`), toggle `dataMode` (`"column"` | `"row"`), edit `/dataPermissions/<escapedClass>/fieldPermissions` or `/rowPermission` on `policyForm`, and save via `platform:PermissionPolicy.save`.
- Domain member default policy (`isDomainMemberDefault`): displays `defaultPolicyBanner`, remains editable, and cannot be deleted. Delete non-default policies via `deletePolicy` (`permissionPolicies.delete`), returning to `<catalogPath>`.
