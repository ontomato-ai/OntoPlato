# App Builder Technical Guide

This guide covers the application-layer technical details for [SKILL.md](SKILL.md): connection setup, application commands, `application.json` and entry admission, static assets, preview and publishing, agent delegation, and preview write protection. Run commands via `node <this-skill>/scripts/ontomato.mjs <command>` (where `<this-skill>` is the directory containing this skill's `SKILL.md`). For panel, projection, and component authoring and `panel check`, see `ontoplato-panel-builder`.

## Connection and workspace

JSON arguments accept inline JSON or `@file`; pass `--lang <tag>` to choose the response language.

- **Inside the platform**: the host injects `ONTOMATO_WORKBENCH_URL`, `ONTOMATO_ONTOLOGY_URL`, and session credentials, and the CLI resolves the active workspace automatically. Edit the mounted `work/` directory directly—never import it into itself, never run `git commit`, and never write credentials into it. Commit with `commit_files` (paths relative to `work/`) as described in [SKILL.md Preview, committing, and publishing](SKILL.md#preview-committing-and-publishing).
- **Outside the platform**: set `ONTOMATO_URL` to the deployment root URL (including any deployment prefix, or configure `envUrl` in `application.yml`) and set `ONTOMATO_TK` (browser session token) or `ONTOMATO_API_KEY` (API key takes precedence). See [Check, preview, and publish](references/register-and-open.md) for the external workflow.

The workspace is the application source tree. Keep business definitions on the backend—never copy them into the workspace as a second source of truth—and keep downloaded reference docs or temporary files outside the source tree.

### Connect the CLI from a signed-in browser

1. Open Developer Tools on a signed-in OntoPlato tab: in Chromium go to **Application → Local Storage**, select the current site, and copy `data_agent_token` (or copy the `tk` header from an authenticated request under **Request Headers**).
2. In Bash / Zsh, set the deployment root URL, read the token silently, and verify:

   ```sh
   export ONTOMATO_URL='https://your-host.example/your-deployment-prefix'
   unset ONTOMATO_API_KEY
   IFS= read -rs ONTOMATO_TK
   export ONTOMATO_TK
   node <this-skill>/scripts/ontomato.mjs panel applications > /dev/null
   ```

Omit the path prefix when the deployment runs at the origin root; if the token expires, sign in again and copy a fresh one.

## Application commands

| Command | Purpose |
| --- | --- |
| `sdk icons` | List application icon names supported by the current SDK |
| `panel applications`, `panel uses <applicationId>` | List navigable applications; `panel uses` lists only entries the caller may enter and cannot verify declared entries (`application.json` is the source of truth) |
| `panel preview <working\|commit> [--workspace <id>]` | Fetch the single-panel preview candidate JSON for a personal workspace |
| `panel register <dir\|json\|@file> [--material <file>]` | Publish an application directory externally or register legacy single-panel material |
| `panel delete application <id>` | Delete a trial application through its owner (delete panels via `ontoplato-panel-builder`) |
| `workspace list\|create\|get\|tree\|commits\|sessions\|content\|diff\|rename\|delete\|import\|restore` | Manage personal workspaces and commits outside the platform |
| `agent <command>` | Delegate to an agent (inherits current permissions and preview write protection) |

## Application source

Platform projects and local checkouts share the same directory layout:

```text
application.json
panels/
  <panelId>/
    panel.json
    panel.html
    panel.mjs     # optional
    panel.css     # optional stylesheet
    recipes.md    # optional
projections/
  <projectionId>.json
assets/
  <image or video files>
```

File contracts and authoring rules for `panels/` and `projections/` live in `ontoplato-panel-builder`. Application definition and entries live in `application.json`:

- `application.json` holds the full application definition: `declaration` has multilingual `names` and `descriptions`, `icon` (chosen from `sdk icons`, e.g., `"app-window"`; `"chat"` and `"settings"` are reserved for built-in platform apps), and `groups`; `entry` contains only `path` and `renderer: "panels"` (**never write `entry.home` or `entryKey`**—the platform derives them); preserve `panelUses` and any present `allowStandalone`, `framePanelId`, `theme`, and `delivery`. `delivery.packages` is a string array of package references returned by the catalogue (for example `"charts"` for a platform package and `"domain-package:charts"` for a domain package).
- Drafts imported from cross-domain application packages keep domain-relative component and domain-package references as unbound `unconfirmed:<originalRef>` placeholders (even when a same-named, wiring-compatible entry exists in the target domain), while `IMPORT.md` lists usage locations, sources, target-domain candidates, and action hints. **Deleting `IMPORT.md` does not skip confirmation**; select target-domain entries via `ontoplato-panel-builder` `component list` and replace every `unconfirmed:` reference before preview or publish verification can pass.
- Each entry (`panelUse`) has a stable `id`, domain-unique `pageKey`, `panelId`, `path`, and multilingual `names` (required—used in menus, page catalogs, and permission policies); optionally configure `inputs` (wiring a panel's `external: true` state, including paths to sibling entries) and `defaultAgent` (overriding the default assistant with `{"kind":"id","id":"<agentId>"}` or `{"kind":"preset","agentKind":"<kind>"}`).
- **Menu visibility and entry admission are separate.** `inMenu: false` only hides an entry from the application menu—used for detail pages reached by navigating with an object; it still opens by path and checks admission as usual. Authors and co-authors can always enter every entry of their own application; for everyone else, entry admission is decided solely by permission-policy grants on that entry—being in the menu or being a domain admin does not grant access.
- **`initialOpenEntryIds` applies only on first publish (application creation) and governs only users other than authors and co-authors**: listed entries open to all members of the domain; dependent objects the registrant lacks authority to grant are skipped and reported in the response so an administrator can fill gaps from the permission policy's **Entries** tab. Include every entry other users must enter, including `inMenu: false` detail pages; pass `[]` to keep the app accessible only to authors and co-authors. Later publishes ignore `initialOpenEntryIds`; grant newly added entries via permission policies.

### Application static assets

Place images or videos owned by this application directly under `assets/` in the source root (no extra manifest required). Supported formats are PNG, JPEG, WebP, GIF, and WebM (keep SVG inline), up to 8 MiB per file and 20 MiB total application source. Reference them strictly as literal `app-asset:assets/<path>` in static HTML (`src`, `poster`, `srcset`) or CSS `url(...)`—dynamic path concatenation in scripts is unsupported. Another application reusing such a panel must also provide the same `assets/<path>` file.

## Preview and publishing

Before publishing, run `panel check <app-root>` via `ontoplato-panel-builder` until there are zero errors.

Preview the candidate in Application Builder and, with user consent, publish through the page's registered **Publish** operation (confirmed in chat by default, or without confirmation in autonomous sessions). If the platform reports drift, run **Sync** and resolve conflicts in source before publishing. After publishing, open the declared entries to verify the live pages.

- **Inside the platform**: publishing includes only committed content—uncommitted edits are not published; leaving commit blank publishes the latest commit.
- **Outside the platform**: once `panel check` passes with zero errors, run `panel register <app-dir>` to submit the directory as a new commit on the application's Application Builder project and publish it under the same rules; see [Check, preview, and publish](references/register-and-open.md).

Rules for legacy single-panel directories (`panel.json` + `panel.html` + `registration.json`) are covered in [Check, preview, and publish](references/register-and-open.md).

## Agent delegation

In platform conversations, use the native `agent` tool or `node <this-skill>/scripts/ontomato.mjs agent <command>`, which inherits the caller's permissions and preview write protection.

## Command inputs and failure contract

Positional arguments (names, IDs, paths) are strings; unbracketed arguments are required and bracketed ones are optional. JSON is parsed once; missing fields or type errors exit non-zero with the owner's field name and error message.

| Command group | Arguments and defaults |
| --- | --- |
| `sdk icons` | No arguments; returns the application icon names supported by the current SDK. |
| `panel applications` / `panel uses <id>` | `uses` requires an application ID. |
| `panel preview <working\|commit>` | Requires `--workspace <id>` outside the platform; resolves the current workspace automatically inside the platform. |
| `panel register` | Requires an application directory or registration JSON/`@file`; use `--material` for legacy single-panel directories. |
| `panel delete application <id>` | Requires an application ID. |
| `workspace list/commits/sessions/tree/create/get/rename/delete/content/diff/restore/import` | Every subcommand except `list` requires its ID, path, or commit message; never invent missing IDs or commits. |

## Preview write protection

Application and panel previews—including conversations and delegated agents opened inside a preview—read live data under the caller's permissions but **forbid all production business writes**, failing with `PREVIEW_WRITE_FORBIDDEN` (blocking Action execution, immediate triggers, workflow starts/transitions, and live object/vector writes; saving/publishing/deleting definitions and editing workspace files remain allowed under normal permissions). Verify Action behavior via sandbox trials (see `ontoplato-capability-builder`), and verify real business writes on the published page under target user permissions.
