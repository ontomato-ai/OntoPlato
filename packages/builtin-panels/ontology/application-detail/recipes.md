# Application detail — agent recipes

This non-menu detail page inspects and maintains one `platform:Application` at `/ontology/applications/detail`.

## Public states

- `selected`: the `platform:Application` being inspected (`deepLink: true`).
- `tab`: `"identity"` (basics, standalone toggle & copyable external link), `"entries"` (navigation entries table with real entry admission status or bulk editor), `"assets"` (used panels & their projections/members), or `"permissions"` (application edit permissions plus direct link to manage entry grants on permission policies).
- `entriesView`: `"list"` (`entriesList` `ObjectList`) or `"bulk"` (`entriesForm` `ObjectForm`).
- `editingEntryId`: `"__new__"` or an existing entry ID to open the single-entry `entryForm` dialog (public state only, not written to the URL).
- `inspectedPanel`: the `platform:ProductPanel` inspected in the Panels & Projections tab.
- `publishDialog`: boolean opening the shared `publishForm` (`builderPublishForm` + `applications.publishBuilderSource`) dialog.

## Common flows

1. **Edit identity or toggle standalone opening (`allowStandalone`)**:
   - Open with `tab: "identity"` via `present`, fill fields in `save` via `fill_form`, and save via `page_action` when requested.
   - When `allowStandalone` is enabled, `runtimeSummary` / `summary` exposes the copyable `externalLink`; disabling `allowStandalone` hides `externalLink`.
   - `allowSharing` is disabled for new applications. Enable it to expose the floating Share button and allow read-only share-link creation. Disabling it hides the button and prevents new share links.
2. **Add, edit, or delete an entry**:
   - Open `tab: "entries"` (with `editingEntryId` for the single-entry `entryForm` dialog or `entriesView: "bulk"` for `entriesForm`) via `present`, fill via `fill_form`, and save via `page_action`, or run `deleteEntry` declared on `entriesList` via `page_action`.
3. **Publish a committed version**:
   - Open `publishDialog: true` via `present` (or click Publish in the page header), choose the commit (defaults to latest) in `publishForm` via `fill_form`, and submit `applications.publishBuilderSource` via `page_action`. Market-managed applications are refused according to managed rules.
4. **Delete an application**:
   - Invoke `deleteApp` (`applications.delete`) on the selected `platform:Application` (requires confirmation).
5. **Return to the catalogue**:
   - Navigate to `/ontology/applications`.
