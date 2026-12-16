# Panel Builder Technical Guide

This guide covers the technical details for [SKILL.md](SKILL.md): connection setup, CLI commands, custom domain components, `panels/` and `projections/` file contracts, and validation rules. Run commands via `node <this-skill>/scripts/ontomato.mjs <command>` (where `<this-skill>` is the directory containing this skill's `SKILL.md`). For `application.json`, entry admission, workspace commits, and publishing, see `ontoplato-app-builder`.

## Connection

JSON arguments accept inline JSON or `@file`; pass `--lang <tag>` to choose the response language.

- **Inside the platform**: the host injects `ONTOMATO_WORKBENCH_URL` and session credentials automatically; run `panel check` and related commands directly against the mounted `work/` directory.
- **Outside the platform**: set `ONTOMATO_URL` to the deployment root URL (including any deployment prefix, or configure `envUrl` in `application.yml`) and set `ONTOMATO_TK` (browser session token) or `ONTOMATO_API_KEY` (API key takes precedence).

Verify a browser token (`ONTOMATO_TK`) against the deployment:

```sh
export ONTOMATO_URL='https://your-host.example/your-deployment-prefix'
unset ONTOMATO_API_KEY
IFS= read -rs ONTOMATO_TK
export ONTOMATO_TK
node <this-skill>/scripts/ontomato.mjs panel type --all > /dev/null
```

## Commands

| Command | Purpose |
| --- | --- |
| `sdk current` | Inspect the current SDK release (version, digest, paths) |
| `sdk read docs/components.md` | Grouped overview of available panel components (one line each) |
| `sdk read docs/components/<Name>.md` | Full component specification (data ports, config, expanded types, outputs, slots, events, and public style parts) |
| `sdk read docs/components/ui-primitives.md`, `docs/components/theme-tokens.md` | `<sdk-*>` UI primitives, `v-sdk-*` directives, and `--sdk-*` theme tokens |
| `sdk read components.json` | Machine-readable catalog of components, UI primitives, and theme tokens |
| `sdk icons`, `sdk package <name>` | List available icons, or inspect a component package (read-only) |
| `component list [--search <text>] [--offset <n>] [--limit <n>]` | Query the unified component catalogue authorized for the current user (SDK, platform packages, domain packages, and domain components; returns full `componentId`, source, group, meaning, and port declarations) |
| `component read <id>` | Read a registered individual domain component and its current revision |
| `component register <dir> [--revision <n>]` | Register or update an individual domain component from `component.json`, `component.html`, and optional `component.mjs` (`publicationAccess` defaults to `{"kind":"self"}` on create) |
| `panel type <type-id> [--read <name>]` | Inspect object-type reads, parameters, `resultSchema`, and operations; `panel type --all` exports the full type table for offline checks |
| `panel projections [--q <text>] [--component <id>] [--object-type <typeId>] [--scope all\|mine\|shared] [--sort updated\|name] [--limit <n>] [--cursor <token>]` | Search authorized projections (filters across all matching records before paginating) |
| `panel projection <id>`, `panel get <id>` | Read an authorized projection or panel definition (including its current revision) |
| `panel delete panel <id>` | Delete a panel through its owner (delete applications via `ontoplato-app-builder`) |
| `panel scaffold <type> <dir> [--id <app-id>] [--operation <id>] [--batch <id>]` | Scaffold a catalog + detail pair from the type table (`initialOpenEntryIds` includes both entries); generates create/edit forms only for platform types with `form.save`, and read-only pages for customer classes |
| `panel check <dir> [--sdk-dir <release-dir>] [--component-package <dir>]... [--domain-component-package <dir>]... [--type-table <file>]` | Validate panel source and bindings; `--sdk-dir` checks offline and reports unprovided dependencies under `unchecked` (never treated as valid); use `--builtin --sdk-dir <release-dir>` for built-in panels |

To bind an Action into a panel, its execute right must be granted to the roles using the panel: `panel type` lists only Actions the caller is authorized to execute, and unlisted Actions fail `panel check` with `not declared in the type table`.

## Component sources and custom domain components

Available components come from four unified sources—query them with `component list` and copy the returned full `componentId` verbatim (never hand-write source prefixes, domain IDs, versions, or digests):
- **Platform SDK** (`source: "sdk"`): `@ontomato/sdk:<Name>`;
- **Platform component package** (`source: "platform-package"`): `<pkg>:<Member>` (for example `charts:Pie`);
- **Domain component package** (`source: "domain-package"`): `domain-package:<pkg>:<Member>` (for example `domain-package:charts:Pie`); same-named platform and domain packages can coexist on the same page;
- **Individual domain component** (`source: "domain-component"`): `domain-component:<uuid>`.

Components that declare `data` must be bound in `projections/<id>.json` (`componentId`) and placed with `<projection slot="…">`. Presentation-only members without `data` (individual domain components or pure presentation members from installed platform/domain packages, such as `charts:StatusPill` or `domain-package:charts:StatusPill`) may be declared under `panel.json` `manifest.components` and used directly in slots, without bypassing projections to read or write business data. When referencing platform or domain packages, list their `packageRef` entries in `application.json` `delivery.packages` (for example `["charts", "domain-package:charts"]`).

Only when official components, installed packages, CSS overrides, `config`, and slots cannot meet the need, register an individual domain component with `node <this-skill>/scripts/ontomato.mjs component register <directory>` (writes `domain-component:<uuid>` automatically), declare it in `panel.json` `manifest.components`, and place it in an official component slot (see [List slots and row operations](references/panel-authoring/recipes/list-slots-and-row-operations.md) for a full example). On first registration, `component.json` may set `publicationAccess` (defaults to `{"kind":"self"}`; optional `{"kind":"domain"}` or, with `authorization.policies.change`, `{"kind":"policy","policyId":"..."}`); omit it when updating with `--revision <n>`. Components installed via a package can only be updated by replacing the entire package—never edited individually.

Core `component.json` contract (no top-level `description`, no `declaration.visibility`):
- Top level has `name`, optional `publicationAccess` (create only, defaults to `{"kind":"self"}`), and `declaration`; HTML/JS are read from sibling `component.html` and optional `component.mjs`.
- `declaration` requires `role` (`"presentation" | "input" | "action"`), `meaning`, and `ports` (`{ "props": [], "events": [], "slots": [] }`), with optional `group` (one of the nine built-in groups or a custom group label); `componentId` is assigned on create and required on update.
- `config`, `operations`, and optional `bindsElement` are arrays (`[]` when empty); `data`, `inputs`, `outputs`, and optional `readOnlyOutputs` are objects (slot-only components omit `data`; standalone projection components keep `data` at least `{}`).
- `data.<key>.results` must use real result IDs returned by `panel type` (such as `"panelRecord"`, `"panelRecordList"`, `"panelRecordQuery"`, `"panelRecordForm"`, `"panelGroupCounts"`, `"panelMetrics"`).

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

## Panel and projection source files

Inside an application source tree, panels and projections live under `panels/` and `projections/` (start from [Page templates](references/templates/README.md) or `panel scaffold`):

- `panels/<panelId>/panel.json` in an application tree must contain `name`, `description`, `visibility` (`"private"` or `"domain"`; never `publicationAccess`), and `manifest` (optional `template`, `theme`, `content.messages`); `manifest.members` places formal projections via `target: { projectionId: "…" }` or embeds panels by ID (shorthand inline members are reserved for built-in platform panels and legacy single-panel registration materials). Place `panel.html` and optional `panel.mjs`, `panel.css`, and `recipes.md` in the same directory.
- `projections/<projectionId>.json` holds full definitions for projections owned by this application; when reusing across applications, reference the registered panel ID or projection ID instead of copying source. Panel IDs and projection IDs share one namespace per domain—a panel and a projection cannot share an ID.
- Reference static images/videos in HTML (`src`, `poster`, `srcset`) or CSS `url(...)` as literal `app-asset:assets/<path>`; see `ontoplato-app-builder` `GUIDE.md` for asset size limits and layout.

## Validation and command failure contract

Run `panel check <app-root>` to validate source, declarations, styles, and bindings. CamelCase `config` keys in component pages, `components.json`, and `panel check` come from the same source; fix any unpublished-key error using the `documented config keys` listed in the error. Built-in panel checks are documented in [Platform development](references/platform-development.md#check-built-in-panels).

Positional arguments (names, IDs, paths) are strings; unbracketed arguments are required and bracketed ones are optional. JSON is parsed once; missing fields or type errors exit non-zero with the owner's field name and error message.

| Command group | Arguments and defaults |
| --- | --- |
| `sdk current/icons/package/read` | `read` requires a path relative to the current SDK release directory; `package` requires a package name. |
| `component list/read/register` | `list` accepts `--search`/`--offset`/`--limit`; `read` requires `domain-component:<uuid>`; `register` requires a directory and `--revision <n>` on update. |
| `panel type` | Requires `<type-id>` or `--all`. |
| `panel check` | Requires a directory; `--material` for legacy single-panel mode; `--sdk-dir` (plus optional `--type-table` / `--component-package` / `--domain-component-package`) for offline checks. |
| `panel scaffold` | Requires `<type>` and `<new-dir>`. |
| `panel delete panel <id>` | Requires a panel ID. |
