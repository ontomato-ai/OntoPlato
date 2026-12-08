# Check and open an application

## Preview and publish a local application tree

Use this flow for a directory with `application.json`, `panels/`, and any owned `projections/`. Connect the CLI to the
same deployment and domain as your browser using the [connection guide](../../../GUIDE.md#connection-and-workspace).
You need access to Application Builder and permission to publish the application.

1. In **Application Builder**, select **New application** and open the resulting draft. Use the assigned `app-…` ID
   shown in the selected draft's address for the application and entry paths under `/applications/<app-id>/`.
   Write `entry` as `{ "path": "/applications/<app-id>", "renderer": "panels" }` (do not write `entry.home` — the
   platform derives it), choose `icon` from `sdk icons`, and declare the entries, including the
   first publish's `initialOpenEntryIds`, as in [Application source](../../../GUIDE.md#application-source).
2. From your terminal, check the complete local source against the target deployment.

   ```sh
   node <this-skill>/scripts/ontomato.mjs panel check "$APP_DIR"
   ```

   Set `APP_DIR` to the directory containing `application.json`. The component single page, `components.json`, and
   this check share the camelCase `config` names. Use the keys listed in the error to correct an unpublished key.
3. In the selected draft's Application Builder conversation, provide the local files with their relative paths and
   ask the agent to copy them into the mounted `work/` directory and run `panel check` on that tree. The runtime
   records a source commit after the run. Use **Files** to inspect the copied tree and **History** to identify the commit.
   The CLI's `workspace create` and `workspace import` operate on personal workspaces. Application Builder's draft
   source is stored in the application's workspace.
4. Open the workspace pane and select **Preview**. Choose the entry to review. After user confirmation, use
   **Publish** for the checked commit. If the page reports drift for an existing app, follow the
   [Sync and Publish instructions](../../../GUIDE.md#check-preview-and-publish).
5. Open the published app from Application Builder or navigate to its resolved entry path / `entry.path` from
   `application.json` on the deployment. Check that the entry opens with the intended access.

## Register an existing single-panel source

For an existing root with `panel.json`, `panel.html` and `registration.json` (where `panel.json` omits `name`,
`description`, `visibility` and the registration file supplies them):

- **One panel per registration material**: legacy `panel register` accepts exactly one panel per registration
  material; use an `application.json` tree (`panels/<id>/`) for multi-panel apps.
- **Register dependencies bottom-up**: when a standalone panel nests another panel (`target.panelId`), register the
  referenced child panel first; otherwise single-panel `panel check` reports it as not found.
- **Existing owner updates require the current `revision`**: before `mode: "update"` updates an existing panel or
  projection, fetch its current positive integer `revision` via `panel get <id>` or `panel projection <id>` and write it
  into `registration.json` (a missing or stale value is rejected as an error or a 409 conflict).
- **Application entry fields**: `mode: "create"` requires `entry`, `panelUses`, `declaration` and `initialOpenEntryIds`;
  `mode: "update"` accepts only `entry`, `panelUses`, and optional `framePanelId`, `theme`, `delivery`, and partial
  `declaration` (`names`, `descriptions`, `icon`, `allowStandalone` — no `initialOpenEntryIds` or `groups`).

```sh
node <this-skill>/scripts/ontomato.mjs panel check "$PANEL_DIR" --material "$MATERIAL"
node <this-skill>/scripts/ontomato.mjs panel register "$PANEL_DIR" --material "$MATERIAL"
node <this-skill>/scripts/ontomato.mjs panel applications
```

A single-panel candidate in a personal workspace can also be previewed: run `workspace create` / `workspace import`,
then `panel preview <working|commit> --workspace <id>` returns its preview JSON. The candidate needs a runtime-ready
`panel.json` whose manifest references existing authorized panels and projections. Complete application trees render
in Application Builder's **Preview** tab.
