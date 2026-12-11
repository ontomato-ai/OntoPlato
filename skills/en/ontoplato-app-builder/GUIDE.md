# Technical Guide to Building a Panel Application

This guide holds the technical details behind [SKILL.md](SKILL.md): connection, commands, application source, and publishing. Run every command as `node <this-skill>/scripts/ontomato.mjs <command>` (`<this-skill>` is the directory containing `SKILL.md`).

## Connection and workspace

Run `node <this-skill>/scripts/ontomato.mjs <command>`. JSON arguments accept inline JSON or `@file`; pass `--lang <tag>` for the response language.

- **Inside the platform**: the runtime injects `ONTOMATO_WORKBENCH_URL`, `ONTOMATO_ONTOLOGY_URL`, and a session credential, and the CLI resolves the session workspace automatically. Edit the mounted `work/` directory directly; never import it back into itself, run `git commit`, or write credentials into it. Commit with `commit_files` (paths relative to `work/`) under the rules in [SKILL.md Publishing and synchronization](SKILL.md#publishing-and-synchronization).
- **Outside the platform**: set `ONTOMATO_URL` to the deployment base URL (including any path prefix, or configure `envUrl` in `application.yml`) and supply `ONTOMATO_TK` (browser session token) or `ONTOMATO_API_KEY` (takes precedence). Follow [Check, preview, and publish](references/panel-authoring/recipes/register-and-open.md) to preview and publish local source.

A workspace is the application source tree. Business definitions stay on the backend — never copy them into the workspace as a second source of truth, and keep downloaded docs or scratch files outside the source tree.

### Connect the CLI from a signed-in browser

1. In your signed-in OntoPlato tab, open browser developer tools: in Chromium go to **Application → Local Storage**, select the site origin, and copy `data_agent_token` (or copy the `tk` request header from any authenticated API call).
2. In Bash or Zsh, set the deployment base URL, read the token silently, and verify access:

   ```sh
   export ONTOMATO_URL='https://your-host.example/your-deployment-prefix'
   unset ONTOMATO_API_KEY
   IFS= read -rs ONTOMATO_TK
   export ONTOMATO_TK
   node <this-skill>/scripts/ontomato.mjs panel type --all > /dev/null
   ```

If the deployment has no path prefix, use the origin alone. When the token expires, sign in again and repeat.

## Commands

| Command | Result |
| --- | --- |
| `sdk read docs/components.md` | Grouped overview of panel-usable components (one line each) |
| `sdk read docs/components/<Name>.md` | Full single-page reference (data ports, config, expanded types, outputs, slots, events, and published style parts) |
| `sdk read docs/components/ui-primitives.md`, `docs/components/theme-tokens.md` | `<sdk-*>` UI primitives, `v-sdk-*` directives, and `--sdk-*` theme tokens |
| `sdk read components.json` | Machine-readable catalogue of components, UI primitives, and theme tokens |
| `sdk icons` | Available application icons from the current SDK |
| `component list` / `component read <id>` | List or read domain-registered custom components and current revisions |
| `component register <dir> [--revision <n>]` | Register or update a domain component from `component.json`, `component.html`, and optional `component.mjs` (`publicationAccess` optional on first create, defaults to `{"kind":"self"}`) |
| `panel type <type-id> [--read <name>]` | Read signatures, `resultSchema`, and operations; `panel type --all` exports the full visible type table for offline checks |
| `panel delete application\|panel <id>` | Delete a trial application or panel through its owner |
| `panel projections [--q <text>] [--component <id>] [--object-type <typeId>] [--scope all\|mine\|shared] [--sort updated\|name] [--limit <n>] [--cursor <token>]` | Filter full visible projection catalogue before paging |
| `panel projection <id>`, `panel get <id>` | Read authorized projection or panel definition including current revision |
| `panel applications`, `panel uses <applicationId>` | List the navigation catalog; `panel uses` lists only the entries the caller can enter, so it cannot be used to check entry declarations (this application's entries are defined by `application.json`) |
| `panel scaffold <type> <dir> [--id <app-id>] [--operation <id>] [--batch <id>]` | Scaffold an application with catalog and detail panels (detail declares `detailOf` pointing to the catalog entry, and `initialOpenEntryIds` lists only the catalog entry); edit/create forms are generated only for platform types with `form.save`, customer classes get read-only pages |
| `panel check <dir> [--sdk-dir <release-dir>]` | Validate source and bindings; pass `--sdk-dir` for offline checks |

### Custom domain components

Only when official components, CSS overrides, `config`, and slots cannot cover the need, register a single domain component with `node <this-skill>/scripts/ontomato.mjs component register <directory>` (assigns `domain-component:<uuid>`), declare it in `panel.json` under `manifest.components`, and place it in an official component slot (see [List slots & row operations](references/panel-authoring/recipes/list-slots-and-row-operations.md)). On initial create, `publicationAccess` defaults to `{"kind":"self"}` and may be set to `{"kind":"domain"}` or (with `authorization.policies.change`) `{"kind":"policy","policyId":"..."}`; omit it on `--revision <n>` updates. Third-party component package uploads are not open to authors (`sdk package <name>` is read-only inspection).

`component.json` contract highlights (no top-level `description`, no `declaration.visibility`):
- Top-level accepts `name`, optional `publicationAccess` (create only, defaults to `{"kind":"self"}`), and `declaration`; HTML/JS come from `component.html` and optional `component.mjs`.
- `declaration` requires `role` (`"presentation" | "input" | "action"`), `meaning`, and `ports` (`{ "props": [], "events": [], "slots": [] }`); `componentId` is assigned on create and required on update.
- `config`, `operations`, and optional `bindsElement` are arrays (`[]` when empty); `data`, `inputs`, `outputs`, and optional `readOnlyOutputs` are objects (omit `data` for slot-only components; keep `data` at least `{}` for standalone projection components).
- Every `data.<key>.results` entry must use an actual result ID from `panel type` (such as `"panelRecord"`, `"panelRecordList"`, `"panelRecordQuery"`, `"panelRecordForm"`, `"panelGroupCounts"`, `"panelMetrics"`).

```json
{
  "name": "ExampleBadge",
  "publicationAccess": { "kind": "domain" },
  "declaration": {
    "role": "presentation",
    "meaning": "Display a single formatted status badge",
    "config": [],
    "inputs": {},
    "outputs": {},
    "readOnlyOutputs": {},
    "operations": [],
    "ports": { "props": [], "events": [], "slots": [] }
  }
}
```

## Application source

Platform projects and local authoring share the same tree; start from [Page templates](references/templates/README.md) or `panel scaffold`:

```text
application.json
panels/
  <panelId>/
    panel.json
    panel.html
    panel.mjs     # optional
    panel.css     # optional separate stylesheet
    recipes.md    # optional
projections/
  <projectionId>.json
assets/
  <image-or-video-files>
```

- `application.json` holds the full application definition: `declaration` (`names`, `descriptions`, `icon` from `sdk icons` — `"chat"` and `"settings"` are platform-only — and `groups`); `entry` with **only** `path` and `renderer: "panels"` (**never write `entry.home` or `entryKey`**; the platform derives them); keep `panelUses` and preserve `allowStandalone`, `framePanelId`, `theme`, and `delivery`.
- `panels/<panelId>/panel.json` in an application tree requires `name`, `description`, `visibility` (`"private"` or `"domain"`, never `publicationAccess`), and `manifest` (plus optional `template`, `theme`, `content.messages`); `manifest.members` places formal projections via `target: { projectionId: "…" }` or nests panels by ID (short inline member syntax is reserved for platform built-ins and legacy single-panel registration).
- `projections/<projectionId>.json` stores definitions of projections owned by this application; cross-application reuse references the registered panel or projection ID without duplicating source files. Within the same domain, panel IDs and projection IDs share one ID space, so a panel and a projection cannot use the same ID.
- Each entry (`panelUse`) has a stable `id`, domain-unique `pageKey`, `panelId`, `path`, and localized `names` (required; the menu, page catalogue, and permission policies display it).
- **Being in the menu and being allowed to enter are separate; detail entries follow their owning list.** `inMenu: false` only keeps an entry out of the application menu. A detail entry reached from a catalog/list must also declare `detailOf: "<list-entry-id>"` within the same application (cannot reference itself, chain to another detail entry, or point to a missing or cross-application entry). Once `detailOf` is declared, the detail entry is no longer granted separately: its admission follows the owning list's entry grant, and its panel, projection, and agent dependencies merge into that list. Standalone non-menu entries (without `detailOf`) still use their own entry grant; being in the menu, owning the application, or being a domain administrator never grants admission by itself.
- **`initialOpenEntryIds` takes effect only on first publication (application creation)**: list only independently grantable entries (omit detail entries that declare `detailOf`; opening the owning list brings along its detail dependencies automatically). The listed entries open to all domain members; any dependency object the registrant lacks permission to grant is skipped, the receipt reports what was granted and what was not granted, and administrators later view and fill gaps from the policy **Entries** tab. `[]` keeps all entries restricted. Later publications ignore the field; grantable entries added after creation are granted by administrators in permission policies.

### Application static assets

Place owned images or videos under `assets/` at the application root (no separate manifest). Supported formats: PNG, JPEG, WebP, GIF, WebM (keep SVG inline), up to 8 MiB per file and 20 MiB per application. Reference assets exclusively as static literal `app-asset:assets/<path>` in HTML (`src`, `poster`, `srcset`) or CSS `url(...)` — dynamic runtime string concatenation is unsupported. Another application reusing the panel must supply the same `assets/<path>` file.

### Check, preview, and publish

Run `panel check <application-root>` to validate source, bindings, and static assets (pass `--sdk-dir` for offline checks with `unchecked` reporting, and `--type-table` to verify owner operations). The camelCase `config` keys in component docs and `components.json` match `panel check`; fix any unpublished key using `documented config keys` in the diagnostic.

Preview the candidate in Application Builder and, with the user's agreement, release it through the page's registered **Publish** operation (confirmed in the conversation by default, without confirmation in full-auto sessions); if the platform reports drift, run **Sync**, resolve conflicts in source, and then publish. Open the declared entry afterward to verify.

- **Inside the platform**: publishing includes only committed content, and uncommitted changes are not published; leaving the commit empty publishes the latest commit.
- **Outside the platform**: once `panel check` reports zero errors, run `panel register <app dir>`; the source becomes a new commit of the application's Application Builder project and is published under the same rules, as described in [Check, preview, and publish](references/panel-authoring/recipes/register-and-open.md).

Constraints for legacy single-panel roots (`panel.json` + `panel.html` + `registration.json` — one panel per material, register nested child panels first, supply current positive `revision` on updates) are documented in [Check, preview, and publish](references/panel-authoring/recipes/register-and-open.md). Built-in panel checks are covered in [Platform development](references/platform-development.md#check-built-in-panels).

## Discover and save business capabilities

| Command | Purpose |
| --- | --- |
| `dataset-desc`, `classes` | Inspect current domain and available object classes |
| `schema <class> ...`, `relationships <class> ...` | Inspect technical attributes and field descriptions plus relationship names, endpoints, and descriptions; read relationship `type/linkTable*` through `ontoplato-model-builder` `get-ontomap` |
| `distinct-values <class> <attribute> [--like <pattern>] [--limit <n>]` | Read distinct attribute values under current user permissions |
| `execute-dsl <json or @file>` | Query live data under current user permissions using `ontoplato-query` DSL syntax |
| `function list/get/save/delete` | Manage Function definitions (`OPERATION_READ` / `OPERATION_WRITE`) |
| `metric-view find/get/generate/save/publish/delete` | Discover, sandbox-test (`generate [--save]`), save, publish (first publication takes optional `--access self\|domain\|policy:<policyId>`, default `self`), and delete MetricViews |
| `action context` / `action find/get/save/trial/publish/delete/re-explain` | Read Python protocol/helpers, save draft, run sandbox trial, publish, and re-explain Actions |
| `metric-view execute <id> [<params>] [--binding <id>]` | Execute a MetricView to read data |
| `action execute <id> [<params>] [--file <path> ...]` | Perform an authorized write Action (multipart files; vector param uses `{className, attrName, text, fileId, uploadFile}`) |

Reuse existing metrics and Actions first. How to write, trial, and publish Actions, MetricViews, and Functions is defined by the `ontoplato-capability-builder` skill (including the function package format and complete examples); the table above lists the matching commands this skill's script provides.

`relationships` only lets an application discover relationship identities and endpoints. It does not write the ontomap or return the physical realization of `fk`, `n:n`, or `graph`; use `ontoplato-model-builder` to inspect or change the stored relationship format.

To bind an Action into a panel, grant its execute right to the roles that use the panel: `panel type` lists only Actions the caller may execute, and an unlisted Action fails `panel check` with `not declared in the type table`.

## Agent delegation

In a platform conversation, use the native `agent` tool or `node <this-skill>/scripts/ontomato.mjs agent <command>`. The script uses the current run's authority under the same preview write restrictions as the native tool.

## Command input and failure contract

Positional arguments (names, IDs, paths, etc.) are strings; arguments without brackets are required, bracketed ones are optional. JSON input is parsed once; missing fields or wrong types exit non-zero preserving the owner's field name and message. For import commands, inspect per-item `failures` in addition to HTTP status.

| Commands | JSON/body types and defaults |
| --- | --- |
| `schema`, `relationships` | At least one class name, sent as `classNames: string[]`. |
| `execute-dsl` | Required DSL JSON following `ontoplato-query` grammar. |
| `function list/get/save/delete` | `list` filter defaults to `{}`; `READ`/`WRITE` use `files` and top-level `parameters` (no boolean parameter type). |
| `metric-view generate` | Required complete MetricView definition JSON; pass `--save` to persist a verified definition. |
| `action trial` | Required saved `<id>`, optional `--sample` (defaults to empty sample for pure computation) and `--parameters`; exits non-zero when `passed === false`. |
| `action` / `metric-view` `execute` | Required `<id>`; `{}` default applies only to zero-parameter assets, otherwise all declared keys must be present (`null` accepted, `""` and `0` preserved, missing key fails with `Missing parameter: <name>`). |
| `sdk current/read` | `read` requires a path relative to the current SDK release. |
| `component list/read/register` | `read` requires `domain-component:<uuid>`; `register` requires a directory, plus `--revision <n>` on update. |
| `panel check` | Requires a directory; `--material` for legacy single-panel mode; `--sdk-dir` (and optional `--type-table`) for offline checks. |
| `workspace list/commits/sessions/tree/create/get/rename/delete/content/diff/restore/import` | Required IDs/paths/messages for all commands except `list`; missing IDs or commits are never invented. |


## Preview write protection

Application and panel previews (and conversations and delegated agents opened in a preview) read live data with the current user's permissions but **forbid every real business write** with `PREVIEW_WRITE_FORBIDDEN` (no Action execution, immediate triggers, starting or advancing workflows, or writing real objects/vectors; saving, publishing, or deleting definitions and editing workspace files follow normal permissions). Verify Action behavior with a sandbox trial (see `ontoplato-capability-builder`); verify real business writes on the published page with the target users' permissions.
