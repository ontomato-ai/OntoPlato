# Role detail recipes

## Inspect a role

1. Open `<detailPath>?selected=<roleId>` (optionally `&tab=policies|members|workflowSteps|summary&accessCategory=entry`). Sibling paths (`catalogPath`, `detailPath`, `policyDetailPath`, `memberDetailPath`) are wired by the hosting application entry.
2. The page header displays the role name, type badge, and member/policy count summary.
3. Switch between **Permission policies**, **Members**, **Workflow steps**, and **Permission summary** using the underline tabs.
4. On the **Permission summary** tab (available for all roles including the reserved domain-member role), pick a category from the dropdown (`entry`, `systemInterface`, `productObject`, `capabilityObject`, `businessData`, `workflowStep`; defaults to `entry`) to inspect everything this role grants (`platform:Role.effectiveAccess` and `platform:Role.effectiveAccessCounts`), and click any role or policy reference in the Source column to navigate to its detail page.

## Manage permission policies on a role

1. On the **Permission policies** tab, click **+ Add policies** to open the searchable multi-select candidate picker.
2. Review the impact notice ("Will affect N member(s) in this role") and confirm to run `roles.addPolicies`.
3. Click **Remove** on a policy row to run `roles.removePolicies`.
4. Click a policy name to open its detail page (`<policyDetailPath>`), or click any sibling role chip to jump to that role's detail page.

## Manage members on a role

1. On the **Members** tab, click **+ Add members** to pick active domain members not yet in this role (`roles.addMembers`).
2. Click **Remove** on a member row to run `roles.removeMembers`.
3. Click a member to open their detail page (`<memberDetailPath>`), or click any other role chip to navigate to that role.

## Edit name & description or delete

1. Click **Edit name & description** in the page header to update `/roleName` and `/roleDesc` via `platform:Role.save`.
2. Open the `···` menu in the page header to delete the role via `roles.delete`; once deleted, the page returns to `<catalogPath>`.
3. The reserved domain-member role is read-only: a top banner explains that it is managed by the domain lifecycle, and edit/add/remove controls are omitted.
