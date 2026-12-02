# Technical Guide to Building a Panel Application

**Application IDs must start with `app-`; place application and entry paths under `/applications/<app-id>/`.**

Run all commands via `node <this-skill>/scripts/ontomato.mjs` (where `<this-skill>` is the directory containing this skill's `SKILL.md`):

```text
sdk current
sdk read docs/components.md
sdk read docs/components/<Name>.md
panel type <id> [--read <name>]
panel check <dir>
```

Use `sdk current` for release info and `panel type` for object types, reads, and operations. There is no `sdk list` or top-level `read ObjectType`.

Follow the [Product Layer and Application Composition Standard](references/standard.md) and the current SDK docs. Keep business logic and permission checks with resource owners, and fetch technical names, IDs, parameters, and relations through discovery commands and owner interfaces. For new panels start with [Panel authoring guide](references/panel-authoring/guide.md) and [Page templates](references/templates/README.md); when migrating an existing page, also read [Migrating an existing page into the product layer](references/migrate-existing-page.md) and [Application decomposition guide](references/app-standard/guide.md). See [FIELDS.md](references/panel-authoring/FIELDS.md) for member bindings and [RUNTIME.md](references/panel-authoring/RUNTIME.md) for runtime hooks and assistant interaction.

## Connection and workspace

Run `node <this-skill>/scripts/ontomato.mjs <command>`. JSON arguments accept inline JSON or `@file`; pass `--lang <tag>` for the response language.

- **Inside the platform**: the runtime injects `ONTOMATO_WORKBENCH_URL`, `ONTOMATO_ONTOLOGY_URL`, and a session credential, and the CLI resolves the session workspace automatically. Edit the mounted `work/` directory directly; never import it back into itself, run `git commit`, or write credentials into it. The runtime records one commit automatically after a run with changes (using the first line of the user request) and creates no commit when unchanged.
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

## Panels and application uses

For conversations inside an application, place the official `AgentChat` component and customize presentation with CSS overrides and slots; request an SDK enhancement if a needed capability is missing.

For an agent switcher, bind `AgentPicker`'s `rows` to `AgentDefinition.conversationCandidates` and wire both `selected` ports to the chat's `agentTarget`. For a separate heading, read the `selectedAgentDisplay` read-only output (`{ id, name, icon }`).

To offer PDF, dashboard, PPT, or other follow-up actions on replies, enable `resultActions: true` in `AgentChat` config; application-specific buttons may call `component.requestArtifactAction(message)` on the projection ref. `AgentChat` and `AgentArtifactPreview` keep host-provided artifact actions by default when `#artifact-actions` is omitted; a custom slot replaces them, so do not duplicate them. See [Conversation result actions](references/panel-authoring/recipes/conversation-workbench.md#conversation-result-actions).

For a management page, choose a matching [page template](references/templates/README.md) (prefer [two-entry-catalog-detail](references/templates/two-entry-catalog-detail/README.md) for multi-column catalogs with full-width detail), consult [Management page recipes](references/management-pages.md), or run `panel scaffold`:

1. **Discover reads and operations first**: run `panel type <type-id>` and compare with SDK component data ports. Customer ontology classes bind only through generic reads (`query`, `record`, `form`, `createForm`), MetricViews (declare `sourceObjectTypes` so writes auto-refresh metrics), and Actions (object-targeted and targetless); `platform:*` types use built-in platform reads and management operations.
2. **Respect boundaries and lookup order**:
   - Follow the [component and asset reuse order](references/panel-authoring/recipes/component-vs-panel-responsibility.md#component-and-asset-reuse-order-authoritative-rule) for choosing components, CSS appearance overrides, `config`, slots, and custom components.
   - Follow the [public state and `deepLink` rules](references/panel-authoring/recipes/url-parameters.md#public-state-and-deeplink-rules-authoritative-rule) for public state and flat URL parameters.
   - Panels handle only layout (`@container`/flex/grid, `<two-pane-layout>`, `<page-header>`) and wiring (`usePanelFormDraft`, `usePanelOutput`, `usePanelContext().notify()`); never read raw record fields, compute business calculations, call `fetch`/`XMLHttpRequest`, or use third-party UI tags/tokens (`el-*`, `--el-*`, `v-loading`, `element-plus`).
3. Run `panel check <directory>` to validate source, declarations, and bindings.
4. Keep the source commit, preview it in Application Builder, and publish through the page after user confirmation.

| Command | Result |
| --- | --- |
| `sdk read docs/components.md` | Grouped overview of panel-usable components (one line each) |
| `sdk read docs/components/<Name>.md` | Full single-page reference (data ports, config, expanded types, outputs, slots, events, and published style parts) |
| `sdk read docs/components/ui-primitives.md`, `docs/components/theme-tokens.md` | `<sdk-*>` UI primitives, `v-sdk-*` directives, and `--sdk-*` theme tokens |
| `sdk read components.json` | Machine-readable catalogue of components, UI primitives, and theme tokens |
| `sdk icons` | Available application icons from the current SDK |
| `component list` / `component read <id>` | List or read domain-registered custom components and current revisions |
| `component register <dir> [--revision <n>]` | Register or update a domain component from `component.json`, `component.html`, and optional `component.mjs` (`publicationAccess` required on first create) |
| `panel type <type-id> [--read <name>]` | Read signatures, `resultSchema`, and operations; `panel type --all` exports the full visible type table for offline checks |
| `panel delete application\|panel <id>` | Delete a trial application or panel through its owner |
| `panel projections [--q <text>] [--component <id>] [--object-type <typeId>] [--scope all\|mine\|shared] [--sort updated\|name] [--limit <n>] [--cursor <token>]` | Filter full visible projection catalogue before paging |
| `panel projection <id>`, `panel get <id>` | Read authorized projection or panel definition including current revision |
| `panel applications`, `panel uses <applicationId>` | List navigation catalog and visible application uses |
| `panel scaffold <type> <dir> [--id <app-id>] [--operation <id>] [--batch <id>]` | Scaffold an application with catalog and detail panels |
| `panel check <dir> [--sdk-dir <release-dir>]` | Validate source and bindings; pass `--sdk-dir` for offline checks |

### Custom domain components

Only when official components, CSS overrides, `config`, and slots cannot cover the need, register a single domain component with `node <this-skill>/scripts/ontomato.mjs component register <directory>` (assigns `domain-component:<uuid>`), declare it in `panel.json` under `manifest.components`, and place it in an official component slot (see [List slots & row operations](references/panel-authoring/recipes/list-slots-and-row-operations.md)). Set `publicationAccess` (`{"kind":"domain"}` or `{"kind":"policy","policyId":"..."}`) on initial create and omit it on `--revision <n>` updates. Third-party component package uploads are not open to authors (`sdk package <name>` is read-only inspection).

`component.json` contract highlights (no top-level `description`, no `declaration.visibility`):
- Top-level accepts `name`, `publicationAccess` (create only), and `declaration`; HTML/JS come from `component.html` and optional `component.mjs`.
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

- `application.json` holds the full application definition: `declaration` (`names`, `descriptions`, `icon` from `sdk icons` — `"chat"` and `"settings"` are platform-only — and `groups`); `entry` with **only** `path` and `renderer: "panels"` (**never write `entry.home` or `entryKey`**, derived by the platform from admitted `panelUses`); keep `panelUses` and preserve `allowStandalone`, `framePanelId`, `theme`, and `delivery`.
- `panels/<panelId>/panel.json` in an application tree requires `name`, `description`, `visibility` (`"private"` or `"domain"`, never `publicationAccess`), and `manifest` (plus optional `template`, `theme`, `content.messages`); `manifest.members` places formal projections via `target: { projectionId: "…" }` or nests panels by ID (short inline member syntax is reserved for platform built-ins and legacy single-panel registration).
- `projections/<projectionId>.json` stores definitions of projections owned by this application; cross-application reuse references the registered panel or projection ID without duplicating source files.
- Each `panelUse` has a stable `id`, domain-unique `pageKey`, `panelId`, `path`, and localized `names`; set `inMenu: false` on hidden entries such as detail pages; set `initialOpenEntryIds` on first publish to choose entries opened to domain members by default (`[]` starts restricted).

### Application static assets

Place owned images or videos under `assets/` at the application root (no separate manifest). Supported formats: PNG, JPEG, WebP, GIF, WebM (keep SVG inline), up to 8 MiB per file and 20 MiB per application. Reference assets exclusively as static literal `app-asset:assets/<path>` in HTML (`src`, `poster`, `srcset`) or CSS `url(...)` — dynamic runtime string concatenation is unsupported. Another application reusing the panel must supply the same `assets/<path>` file.

### Check, preview, and publish

Run `panel check <application-root>` to validate source, bindings, and static assets (pass `--sdk-dir` for offline checks with `unchecked` reporting, and `--type-table` to verify owner operations). The camelCase `config` keys in component docs and `components.json` match `panel check`; fix any unpublished key using `documented config keys` in the diagnostic.

Review the candidate in Application Builder and keep the source commit. Use the page's registered **Publish** operation to release; if the platform reports drift, run **Sync**, resolve conflicts in source, and then publish. Open the declared entry afterward to verify.

Constraints for legacy single-panel roots (`panel.json` + `panel.html` + `registration.json` — one panel per material, register nested child panels first, supply current positive `revision` on updates) are documented in [Check, preview, and publish](references/panel-authoring/recipes/register-and-open.md). Built-in panel checks are covered in [Platform development](references/platform-development.md#check-built-in-panels).

## Discover and save business capabilities

| Command | Purpose |
| --- | --- |
| `dataset-desc`, `classes` | Inspect current domain and available object classes |
| `schema <class> ...`, `relationships <class> ...` | Inspect technical attributes, types, and actual relationship mappings |
| `distinct-values <class> <attribute> [--like <pattern>] [--limit <n>]` | Read distinct attribute values under current user permissions |
| `execute-dsl <json or @file>` | Query live data under current user permissions using `ontoplato-query` DSL syntax |
| `function list/get/save/delete` | Manage Function definitions (`OPERATION_READ` / `OPERATION_WRITE`) |
| `metric-view find/get/generate/save/publish/delete` | Discover, sandbox-test (`generate [--save]`), save, publish, and delete MetricViews |
| `action context` / `action find/get/save/trial/publish/delete/re-explain` | Read Python protocol/helpers, save draft, run sandbox trial, publish, and re-explain Actions |
| `metric-view execute <id> [<params>] [--binding <id>]` | Execute a MetricView to read data |
| `action execute <id> [<params>] [--file <path> ...]` | Perform an authorized write Action (multipart files; vector param uses `{className, attrName, text, fileId, uploadFile}`) |

Prefer reusing existing interfaces. Authoring a new Action follows a single three-step lifecycle:

1. **Save draft (`action save`)**: saves immediately as `PENDING_REVIEW` and generates the code explanation in the background; omit `id` on create, pass `id` on update; never set `status: "PUBLISHED"` directly. The JSON payload must include an embedded `function` object and a top-level `target` (`keyParameter` must name a declared `TYPE_STRING` parameter in `function.parameters`). Minimal complete JSON example:

```json
{
  "name": "update_org_name",
  "description": "Update an organization's name by primary key",
  "target": { "className": "org", "keyParameter": "org_id" },
  "function": {
    "name": "update_org_name_fn",
    "description": "Update organization name",
    "operation": "OPERATION_WRITE",
    "parameters": [
      { "name": "org_id", "type": "TYPE_STRING", "description": "Organization primary key" },
      { "name": "name", "type": "TYPE_STRING", "description": "New organization name" }
    ],
    "files": [
      {
        "path": "main.py",
        "content": "# ontomato-python:2\nfrom query_runtime import update\n\ndef main(params):\n    update('org', {'name': params['name']}, {'field': 'id', 'operator': '=', 'value': params['org_id']})\n    return {'ok': True}\n"
      }
    ]
  }
}
```

2. **Sandbox trial (`action trial <id> [--sample <JSON|@file>] [--parameters <JSON|@file>]`)**: calls `POST /action/trial` to load the sample into an isolated business-database sandbox, validate preconditions, execute the Action, record the receipt against the canonical digest `(domainId, codeHash, target, parameters)`, and close the sandbox automatically. Any change to code, target, or parameter declarations invalidates prior trials.
3. **Publish gate (`action publish <id>`)**: before publishing via `POST /action/setStatus`, confirm in `action get <id>` that `codeSegments` matches the current `codeHash` and `trialStatus === "passed"` (run `action re-explain --missing --id <id>` if explanation is pending).
4. **Role `EXECUTE` grant (mandatory before binding into panels)**: publishing an Action does not automatically grant execution rights to any role—until granted, `action execute` returns `403 ACTION_NOT_GRANTED`, `panel type <class>` omits the Action from `operations`, and binding it in `ObjectForm` fails `panel check` with `not declared in the type table`. Following `ontoplato-permission`, grant `EXECUTE` on the published Action to the target role through `/permissions/policies` (paired with `ontoplato-page-operator` for user-confirmed changes inside platform conversations), then re-run `panel type` and `panel check`. When an object class has no authorized write Action yet, `panel scaffold` generates a read-only `ObjectSummary` detail panel rather than an `ObjectForm` edit form.

When an Action orchestrates Praxis workflows, use `query_runtime`'s `praxis_*` helpers with platform-injected `ONTOMATO_PRAXIS_URL` and `ONTOMATO_CALLER_TK` (never add the caller token to `function.parameters`, logs, ontology objects, or return values). Read `references/praxis-helpers.md` in `ontoplato-workflow-admin` for minimum input/output shapes and the idempotent Run lookup pattern.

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

The platform injects the Python helper module at Action runtime (not shipped in this skill); inspect the protocol and helpers with `action context`. Write helpers require a non-empty condition object for `where` (never a list); `appendVector`/`updateVector` require non-empty `text` (when `fileBase64` is omitted, text is stored as a UTF-8 attachment; when supplied, `text` is still required for embedding).

## Verifying actions and previews

Application and panel previews (plus conversations opened from a preview and delegated agents) read live data under the current user's permissions and **forbid formal business writes** with `PREVIEW_WRITE_FORBIDDEN` (executing Actions, running triggers now, starting/advancing workflows, or writing live objects/vectors; saving/publishing/deleting definitions and editing workspace files follow normal permissions). Verify Actions with `action trial` using the sample envelope below (replace classes and attributes with technical names from `schema`):

```json
{
  "objDatas": [{
    "className": "celestial_body",
    "rows": [
      {"id": "e2e-body-1", "name": "Sample A", "description": "Original A"},
      {"id": "e2e-body-2", "name": "Sample B", "description": "Original B"},
      {"id": "e2e-body-3", "name": "Sample C", "description": "Original C"}
    ]
  }],
  "relDatas": [],
  "vectorDatas": []
}
```

Vector sample entries use `{className, objectId, attrName, text}`. Verify live write behavior in the published panel under the intended user permissions.
