# Member detail

Full-width detail page for one domain member (`platform:User`).

## Navigation and state
- `selected` (`deepLink: true`): the `platform:User` being viewed or edited.
- `tab` (`deepLink: true`): `"profile"` (default, basic account fields), `"roles"` (roles, organization and permission attributes), or `"permissions"` (access check plus effective permissions).
- `accessCategory` (`deepLink: true`): active permission category filter on `tab: "permissions"` (`"entry"`, `"systemInterface"`, `"productObject"`, `"capabilityObject"`, `"businessData"`, `"workflowStep"`; defaults to `"entry"`).
- `inspectPolicy` (`deepLink: true`): a permission policy the reader arrived with from the policy page.
- `catalogPath` / `policiesPath` / `policyDetailPath` / `roleDetailPath` / `organizationPath` (`external: true`): sibling paths wired by the hosting application entry.
- Returning to `<catalogPath>` checks `editForm` via `usePanelBack` + `usePanelFormDraft` and prompts when there are unsaved changes.

## Header operations
- `resetPasswordBtn.resetPassword` (`users.resetPassword`): prompts the user to enter a new secret password (global account impact). Assistants cannot enter secret values.
- `revokeApiKeyBtn.revokeApiKey` (`users.revokeApiKey`): revokes all of the member's API keys in the current domain after impact confirmation; shown only when admitted by the owner (`hideWhenUnavailable: true`, domain administrators only, and only while the member has a key). Members create and delete their own keys from the account menu; administrators cannot issue a single key here (use the members catalog batch issuance).
- `removeBtn.remove` (`users.remove`): removes the member from the current domain after impact confirmation and navigates back to the catalog; built-in domain administrators are protected by owner unavailability.
- Save and Discard live in the page header (`page-header :draft`), never at the foot of the form.

## Editing the profile, the roles and the permission attributes
- `editForm` binds `platform:User.form` and saves through `platform:User.save`. One form, sliced by tab with `<object-form-fields>`: the `account` section on `tab: "profile"`, the `domainAccess` section (roles and permission attributes) on `tab: "roles"`. Both slices share one draft, one validation and one save.
- Assistants may fill non-secret fields via `fill_form` and request saving via `page_action` on `editForm`.
- Derived user attributes (`/derivedAttributes`, read-only, `domainAccess` section) show the member's values read from their ontology class and where they come from; they are changed by editing the source records, never through this form (see `ontoplato-permission`).

## Inspecting effective permissions
- `tab: "permissions"` opens with the entry access check (`accessInspect`) above `effectiveAccessList` (`ObjectList` bound to `platform:User.effectiveAccess` with `category: accessCategory`) and `effectiveAccessCounts` (`platform:User.effectiveAccessCounts`) for category counts (`entry`, `systemInterface`, `productObject`, `capabilityObject`, `businessData`, `workflowStep`).
- Each row's `sources` column renders clickable `platform:Role` and `platform:PermissionPolicy` references that navigate to `<roleDetailPath>` and `<policyDetailPath>`.
- `effectiveSummary` (`platform:User.effectivePermissions`) summarizes direct and effective roles and organization paths on `tab: "roles"`; below it `grantSources` (`platform:User.effectiveGrantSources`) lists every organization or position grant reaching the member, once each, with the roles it brings and whose data it shares. Its `organization` column is a `platform:OrgUnit` reference that opens `<organizationPath>` on that organization's `grants` tab, where the grant is edited.
- `effectiveSourceBanner` and `effectiveOrgShares` (`platform:User.effectiveOrgShares`) on `tab: "permissions"` show how each shared scope is computed (covered organizations, head count, contributed rows); see `ontoplato-permission` for full permission semantics.

## Checking access to an entry
- `accessInspect.accessContext` (`users.accessContext`) loads entries and candidate policies; `inspectPolicy` is preselected when reached through the member's own roles.
- `accessInspect.inspectAccess` (`users.inspectAccess`) checks one entry's reachability and missing grantable items; `accessInspect.grantAccess` (`users.grantAccess`) fills missing items into the chosen policy when the reader has permission to edit policies.
