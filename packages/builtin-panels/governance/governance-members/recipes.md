# Members catalog

Full-width catalog of members (`platform:User`) in the current domain.

## Navigation and state
- `search` (`deepLink: true`): filters the member table by login account or display name via `platform:User.query`.
- `checked`: cross-page multi-selected `platform:User` references for batch removal (`batchRemove.remove`) or scoped batch API key issuance.
- `inspectPolicy` (`deepLink: true`): a permission policy the reader arrived with (the policy page sends `?inspectPolicy=<policyId>`). It is passed on to the detail link so the detail page can preselect it.
- `detailPath` / `roleDetailPath` (`external: true`): sibling member-detail and role-detail paths wired by the hosting application entry.
- Clicking a member row or the inline **Detail** / **Permissions** row action navigates to `<detailPath>?selected=<userId>` (optionally with `tab=permissions`), carrying `inspectPolicy` when the reader arrived with it.

## Creating and adding members
- **Create member**: set `creating: true` to open the centered create dialog hosting `createForm` (`platform:User.createForm` + `platform:User.save`).
  - `/loginPasswd` is a secret field (`x-secret` / `secret: true`); assistants must ask the user to type the password directly in the form rather than filling it programmatically.
  - Closing the dialog while `createForm` has unsaved edits triggers the platform's unsaved-changes confirmation.
- **Add existing account**: set `addingMember: true` to open the dialog, look up a platform account by exact login code via `addAccountPicker` (`platform:User.lookupAccount`), optionally select domain roles via `addRolePicker` (`platform:Role.query`), and submit via `addMemberSubmit.addMember`.

## Per-row and batch operations
- Row overflow menu exposes:
  - `list.resetPassword` (`users.resetPassword`): prompts the user to enter a new secret password (global account impact). Assistants cannot supply secret input values.
  - `list.revokeApiKey` (`users.revokeApiKey`): revokes all of the member's API keys in the current domain; shown only when admitted by the owner (`hideWhenUnavailable: true`, requires `member-api-keys` change permission, and only while the member has a key). Members create and delete their own keys from the account menu.
  - `list.remove` (`users.remove`): removes the member from the current domain only; built-in domain administrators are protected by owner unavailability.
- **Batch remove**: check one or more rows and run `batchRemove.remove` in the batch toolbar.
- **Batch generate & export API keys**: set `batchApiKeyDialog: true`, configure `batchApiKeyScope` (`"selected"` or `"all"`) and `batchApiKeyRegenerate` (`false` issues one new key only to members without any key; `true` revokes every existing key of each target and issues one new key), then run `batchApiKeySubmit.issueApiKeyBatch`. After owner impact confirmation, the platform opens `SecretDeliveryDialog` with a one-time CSV download.
