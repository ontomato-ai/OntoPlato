# Member detail

Full-width detail page for one domain member (`platform:User`).

## Navigation and state
- `selected` (`deepLink: true`): the `platform:User` being viewed or edited.
- `tab` (`deepLink: true`): `"profile"` (default, basic account fields), `"roles"` (roles, organization and permission attributes), or `"permissions"` (access check plus effective permissions).
- `accessCategory` (`deepLink: true`): active permission category filter on `tab: "permissions"` (`"entry"`, `"systemInterface"`, `"productObject"`, `"capabilityObject"`, `"businessData"`, `"workflowStep"`; defaults to `"entry"`).
- `inspectPolicy` (`deepLink: true`): a permission policy the reader arrived with from the policy page.
- `catalogPath` / `policiesPath` / `policyDetailPath` / `roleDetailPath` (`external: true`): sibling paths wired by the hosting application entry.
- Returning to `<catalogPath>` checks `editForm` via `usePanelBack` + `usePanelFormDraft` and prompts when there are unsaved changes.

## Header operations
- `resetPasswordBtn.resetPassword` (`users.resetPassword`): prompts the user to enter a new secret password (global account impact). Assistants cannot enter secret values.
- `generateApiKeyBtn.generateApiKey` / `regenerateApiKeyBtn.regenerateApiKey` / `revokeApiKeyBtn.revokeApiKey`: shown only when admitted by the owner (`hideWhenUnavailable: true`, domain administrators only). Issuing or regenerating delivers the one-time plaintext key through the platform `SecretDeliveryDialog`.
- `removeBtn.remove` (`users.remove`): removes the member from the current domain after impact confirmation and navigates back to the catalog; built-in domain administrators are protected by owner unavailability.
- Save and Discard live in the page header (`page-header :draft`), never at the foot of the form.

## Editing the profile, the roles and the permission attributes
- `editForm` binds `platform:User.form` and saves through `platform:User.save`. One form, sliced by tab with `<object-form-fields>`: the `account` section on `tab: "profile"`, the `domainAccess` section (roles and permission attributes) on `tab: "roles"`. Both slices share one draft, one validation and one save.
- Assistants may fill non-secret fields via `fill_form` and request saving via `page_action` on `editForm`.

## Inspecting effective permissions
- `tab: "permissions"` opens with the access check and then the member's own rights in `effectiveAccessList` (`ObjectList` bound to `platform:User.effectiveAccess` with `category: accessCategory`), sharing the same owner read shape and table columns as the Role Detail "Permission summary" tab.
- `effectiveAccessCounts` (`RecordTemplate` bound to `platform:User.effectiveAccessCounts`) renders the owner's total count and publishes per-category counts (`entryCount`, `systemInterfaceCount`, `productObjectCount`, `capabilityObjectCount`, `businessDataCount`, `workflowStepCount`, `totalCount`) for the category dropdown.
  - `entry` — the entries he may open, with their application.
  - `systemInterface` — the platform's management operations, read and change apart.
  - `productObject` / `capabilityObject` — panels, projections, components, agents, applications, and actions (with their scope), metrics, read functions, workflows, write functions, triggers. Which kind sits in which layer is the policy page's own vocabulary.
  - `businessData` — the object classes he sees, with the row rules and the field rules in force.
  - `workflowStep` — the steps his roles take in published workflows. These come from the workflow definition, not from a policy, so they read on their own and name the role that holds the step.
- Each row's `sources` column renders clickable `platform:Role` and `platform:PermissionPolicy` references that navigate to `<roleDetailPath>` and `<policyDetailPath>`.
- `effectiveSourceBanner` + `effectiveSummary` (`platform:User.effectivePermissions`) name the member's roles and organization paths on `tab: "roles"`.
- `effectiveOrgShares` (`platform:User.effectiveOrgShares`): the organization data shares that widen his business data, with the roles each share adds.

## Checking access to an entry
- The check sits at the top of `tab: "permissions"`: `accessInspect.accessContext` (`users.accessContext`) reads the domain's application entries, the entry-and-object policies this member's own roles carry with the roles and people each one reaches, and whether the reader may change policies. The entry picker waits for the operation descriptor before it loads. `inspectPolicy` is preselected only when the member reaches that policy through his own roles; otherwise the page says why it is not preselected.
- `accessInspect.inspectAccess` (`users.inspectAccess`) checks one entry for this member: whether he may enter, every object the entry brings with its level and source, and the grantable items he still lacks. Workflow-derived grants are reported, never filled here.
- `accessInspect.grantAccess` (`users.grantAccess`) writes the missing entry and objects into the policy the reader picks, through the same owner write the policy page uses. Only a reader with the `权限与策略管理·更改` management operation sees the policy picker and the fill button.
