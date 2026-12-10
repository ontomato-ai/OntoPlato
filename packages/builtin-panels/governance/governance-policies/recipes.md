# Maintain permission policies

- Shared across applications via entry-wired `detailPath` (`external: true`).
- Filter the permission policy table by setting `search` via `present` (`deepLink: true`). The table is ordered by policy name.
- The page header carries "pending grants (N)" by policy: the `policyPending` member reads `permissionPolicies.listPendingSummary` across the domain, groups the candidates by policy, and opens a policy's detail page from the dialog.
- Each row summarizes its configured grant counts (`managementGroupCount`, `objectGrantCount`, `dataRuleCount`, `pendingGrantCount` via `permissionSummary`) and displays `defaultPolicyBadge` when `isDomainMemberDefault` is true.
- Create a permission policy: set `creating: true` via `present`, fill `createPolicyForm` (`/postName`, `/postType`, `/postDesc`) with `fill_form`, and save via `page_action` on `createPolicyForm`'s declared `platform:PermissionPolicy.save` operation. On creation, the panel navigates to `<detailPath>?selected=<policyId>` so management operations or object/data permissions can be configured immediately.
- Edit a permission policy (including the domain member default policy): click any row or its `edit` action (or navigate via `present` to `<detailPath>?selected=<policyId>`).
- Delete a permission policy: invoke the `deletePolicy` (`permissionPolicies.delete`) row operation on `policiesList` with the row's key (`platform:PermissionPolicy:<policyId>`). The reserved domain member default policy (`isDomainMemberDefault: true`) and policies with child policies are disabled and refused by the owner with an explicit unavailable reason.
