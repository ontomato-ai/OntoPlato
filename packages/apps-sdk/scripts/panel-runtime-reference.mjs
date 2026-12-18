import assert from "node:assert/strict";
import { readFile, writeFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import ts from "typescript";
import { zodToJsonSchema } from "zod-to-json-schema";
import { referenceMarkdown, componentMetadata } from "../reference.mjs";
import { ENTRIES } from "../release-entries.mjs";
import { PANEL_ADDRESS_RESERVED_QUERY_KEYS, panelDataStateSchema } from "@ontomato/contracts/panel-host";
import { directPanelPortTypeSchema, panelChildObjectIdentitySchema } from "@ontomato/contracts/panel-manifest";
import { panelModuleSpecifiers } from "@ontomato/contracts/panel-module";

const destinations = [
  new URL("../../../skills/zh/ontoplato-panel-builder/references/panel-authoring/RUNTIME.md", import.meta.url),
  new URL("../../../skills/en/ontoplato-panel-builder/references/panel-authoring/RUNTIME.md", import.meta.url),
];
const root = fileURLToPath(new URL("../", import.meta.url));
const tsconfig = fileURLToPath(new URL("../tsconfig.json", import.meta.url));
const source = fileURLToPath(new URL("../src/catalogue.ts", import.meta.url));
const entries = ENTRIES.filter(({ specifier }) => [panelModuleSpecifiers.sdk, "@ontomato/sdk/base"].includes(specifier));
const reference = referenceMarkdown({ root, tsconfig, entries });
const sections = new Map(reference.split(/^### /mu).slice(1).map(section => [
  section.split("\n", 1)[0],
  section.split(/^## /mu)[0].trimEnd(),
]));

function sdkSection(name) {
  const section = sections.get(name);
  assert.ok(section, `SDK reference is missing '${name}'`);
  const signature = section.lastIndexOf("\n```ts\n");
  assert.ok(signature >= 0, `SDK reference has no declaration for ${name}`);
  const description = section.slice(0, signature).split("\n```")[0].trimEnd();
  return "### " + description + "\n" + section.slice(signature);
}

function sdkFields(name, fields) {
  const text = sdkSection(name).split("```ts\n")[1].split("\n```")[0];
  const source = ts.createSourceFile("reference.ts", text, ts.ScriptTarget.ESNext, true);
  const [declaration] = source.statements;
  const selected = declaration.members.filter(member => fields.includes(member.name.getText(source)));
  assert.ok(selected.length, `SDK reference is missing fields of '${name}'`);
  const fence = "```";
  return [
    "### " + name,
    "",
    fence + "ts",
    "interface " + name + " {" + selected.map(member => member.getFullText(source)).join("") + "\n}",
    fence,
  ].join("\n");
}

function contractType(schema, root = schema) {
  if (schema.$ref) {
    const target = schema.$ref.split("/").slice(1).reduce((object, key) => object[key], root);
    return contractType(target, root);
  }
  if (schema.const !== undefined) return JSON.stringify(schema.const);
  if (!schema.properties) {
    assert.ok(schema.type);
    return schema.type;
  }
  return `{ ${Object.entries(schema.properties).map(([name, field]) =>
    `${name}: ${contractType(field, root)}`).join("; ")} }`;
}

const catalogue = componentMetadata({ tsconfig, source }).map(({ metadata }) => metadata);
const { data: listReads } = catalogue.find(({ componentId }) => componentId === "ObjectList");
const listSize = sections.get("`<object-list>` ObjectList").split("\n").find(line => line.startsWith("| `page-size` |"));
assert.ok(listSize, "The ObjectList reference is missing pageSize");
const portSchema = zodToJsonSchema(directPanelPortTypeSchema);
const port = portSchema.anyOf.flatMap(alternative => alternative.anyOf ?? [alternative])
  .find(alternative => alternative.properties?.kind?.const === "child-object");
const child = zodToJsonSchema(panelChildObjectIdentitySchema);

const mark = "`";
const asCode = value => mark + value + mark;
const inline = values => values.map(asCode).join(", ");

const datumStatuses = panelDataStateSchema.options.map(variant => variant.shape.status.value);
const contents = [
  "<!-- Generated from SDK declarations and panel contracts by pnpm --filter @ontomato/apps-sdk generate:panel-runtime-reference. -->",
  "# Panel runtime reference",
  "",
  "## Imports",
  "",
  `Direct panel modules can import ${inline(Object.values(panelModuleSpecifiers))}.`,
  "",
  "To show an application by its icon key, draw `<component :is=\"appIcon(key)\" :size=\"16\" />` with `appIcon` from",
  "`@ontomato/sdk/panel`: it is the platform's own icon for the key, and an unknown key draws the platform's fallback.",
  "",
  "## Vue setup",
  "",
  sdkSection("usePanelContext"),
  "",
  sdkFields("PanelContext", ["instance", "refreshing", "refreshObjects", "t", "navigate", "navigateBack", "notify", "confirmLeaveUnsaved", "currentEntry", "entryMenu", "currentUser", "hasLocalDraft"]),
  "",
  sdkFields("PanelInstance", ["state", "outputs", "pageContext", "forms", "refreshing", "onObjectChanged", "refreshObjects"]),
  "",
  sdkSection("PanelStateStore"),
  "",
  sdkSection("usePanelOutput"),
  "",
  "`usePanelOutput` reads from `instance.outputs`. Outputs are published by mounted projections. Subscribing never mounts a",
  "member or starts its reads. The component requests its named data when it mounts. An output with no",
  "published value is `null`. Use an `inputs` binding such as `{ output: { member, name, path } }` to connect",
  "the output directly to another member. Omit `path` for the whole value or use a JSON Pointer for a nested value.",
  "",
  sdkSection("usePanelOutputs"),
  "",
  sdkSection("usePanelFormDraft"),
  "",
  sdkSection("UsePanelFormDraftOptions"),
  "",
  sdkSection("PageHeaderDraft"),
  "",
  sdkSection("AppMenuGroup"),
  "",
  sdkSection("AppMenuItem"),
  "",
  sdkSection("PanelFormHandle"),
  "",
  "`PanelFormHandle.refreshDraft()` refreshes the owner's fields, options and errors in place while the form is dirty,",
  "preserving the unsaved draft and its baseline. A clean form adopts the new description and baseline.",
  "",
  "On `<object-form-fields>`, use either `:parent` or `:fields`. Setting `:parent` makes the component ignore `:fields`.",
  "Use `:parent=\"activeClassParent\" :exclude=\"['/rowPermission']\"` to omit a child of that parent, or omit `:parent`",
  "and pass full absolute JSON pointers in `:fields`.",
  "",
  sdkSection("usePanelNarrow"),
  "",
  sdkSection("UsePanelNarrowOptions"),
  "",
  sdkSection("usePanelBack"),
  "",
  "Back layers close last-in first-out. `<sdk-dialog>` and `<sdk-drawer>` automatically guard dirty forms registered",
  "through `useProjectionForm` before closing via the close button, backdrop, Escape, or `handleClose()`. Discarding",
  "clears only the dirty forms inside that overlay. For a form dialog with a Back layer, bind `:model-value` and",
  "`:before-close`. Call `done()` only when `await dialogBack.back()` returns true. Drive a custom Save button with",
  "`usePanelFormDraft`. Use the same Back layer for the dialog's Cancel button.",
  "",
  sdkSection("UsePanelBackOptions"),
  "",
  sdkSection("PanelBackHandle"),
  "",
  sdkSection("savePanelFile"),
  "",
  "## Personal application files",
  "",
  "The host binds this client to the registered application and the current user. Preview panels cannot access it.",
  "Writes require either `ifNoneMatch: \"*\"` or the revision returned by the last read as `ifMatch`.",
  "Store relative resource paths in documents, never temporary resource URLs or login credentials.",
  "",
  sdkSection("useApplicationFiles"),
  "",
  "## Agent session state",
  "",
  "Choose storage by how long the data lives. State that belongs to one conversation, such as which draft the",
  "conversation is editing, goes in agent session state: the platform deletes it with the conversation, whichever way",
  "the conversation is deleted. Files the reader keeps independently of any conversation go in personal application",
  "files. A cache that can be rebuilt from the conversation's artifacts, such as a preview image, stays in the browser.",
  "",
  "Each conversation keeps one JSON value per application, up to 256 KiB, shared by all entries of that application.",
  "Write with the revision you read; `null` creates the first value. A 412 `SESSION_STATE_CONFLICT` means another",
  "write came first: read again, reapply the change, and write again. Writing `null` clears the value.",
  "",
  "```js",
  "const sessionState = useAgentSessionState();",
  "async function bindDraft(sessionId, draftId) {",
  "  for (;;) {",
  "    const { value, revision } = await sessionState.read(sessionId);",
  "    try {",
  "      return await sessionState.write(sessionId, { ...value, draftId }, { revision });",
  "    } catch (error) {",
  "      if (error.code !== \"SESSION_STATE_CONFLICT\") throw error;",
  "    }",
  "  }",
  "}",
  "```",
  "",
  sdkSection("useAgentSessionState"),
  "",
  "## Projection outputs and operations",
  "",
  `A mounted \`ObjectList\` or \`ObjectHeader\` exposes its datum status as ${inline(datumStatuses)}. Before the member`,
  "publishes, its status output is `null`. Keep the header mounted for a selected record so the component can",
  "display the owner's missing, forbidden, or error state in place. Owner-declared read outputs pass through to",
  "`usePanelOutput`, alongside the header's own `label`, `status`, and `errorMessage`.",
  "",
  'For the current list batch, read `usePanelOutput("list", "listed")`. It returns typed references when ready,',
  "`[]` when empty, and `null` when unavailable or before the first result. Keep the output separate from public",
  "state. Searches, filters, sorting, and paging preserve the selection. Only default-select when there was no",
  "selection on open. Keep a specified missing or forbidden selection in place. Use `v-show` to retain a list across",
  "tab switches. `total` is owner-reported, `loadedCount` counts loaded rows, and `filteredCount` counts local matches",
  "only for a complete unpaged list without server search. Unavailable counts are `null`.",
  "",
  "### Domain component member SDK",
  "",
  "In a registered domain component's `component.mjs`, `@ontomato/sdk/panel` supplies only the member hooks below,",
  "`usePanelOutput`/`usePanelOutputs` and the slot hooks `useFormFieldSlot`/`useListRowSlot`; `mountPanel`,",
  "`usePanelContext`, `usePanelOperation` and the other panel hooks exist only in `panel.mjs`. A",
  "template-only component renders its supplied props and slots and can place existing components. Use a",
  "module with synchronous `setup()` for the component's own read, append consumption, and write logic.",
  "",
  "- `useMemberData(name)` keeps a value read current. `useMemberRead(name)` returns a one-shot",
  "  function taking the parameter object, including `{}` for a read with no parameters. Its",
  "  underlying call is `member.data.read(name, params)`.",
  "- `observeMemberData(name, consume, { fixedParams, onEnd })` observes an append datum. Apply all",
  "  items in the synchronous `consume(items, { position, gap })` callback. The host records the",
  "  successful batch position and uses it on reconnect. Call the returned stop function to end",
  "  this observation.",
  "  To start after an asynchronous initial read, capture `const observe = observeMemberData(name)`",
  "  in `setup()`, then call `observe(consume, options)` in the effect scope for the selected target.",
  "- `useMemberOperations()` gives the current member's admission descriptors by local name.",
  "  `useMemberOperation(name)` gives the reactive `state` of one descriptor and",
  "  `run(input): Promise<PanelWriteResult>` for a declared single-object write. Call it in",
  "  `setup()` and invoke `run` in the reader's interaction. The projection binds the target,",
  "  the host handles confirmation, and the result carries the cancellation or dispatch receipt.",
  "  Treat a ready descriptor with `value.unavailable` as unavailable. That field retains the owner's",
  "  reason when present and also reports operations outside this handle's scope, such as batch,",
  "  targetless, and form-draft writes. For those controls use the corresponding panel operation or",
  "  official control. Handle preparation rejections and check the returned dispatch outcome before",
  "  reporting a successful write or clearing input.",
  "",
  "Panel composition and cross-member operations belong to `panel.mjs`.",
  "",
  sdkSection("usePanelOperation"),
  "",
  sdkSection("UsePanelOperationOptions"),
  "",
  sdkSection("PanelOperationHandle"),
  "",
  "### Operation IDs and write results",
  "",
  "The member declaration's `operation` is the owner's full ID. Invoke using the member-qualified ID from the page",
  "skill's Declared operations. For a member `opRunNow` declaring `triggers.runNow`, pass `opRunNow.runNow`",
  "as `operation` to `page_action`. In Vue, the same binding is `usePanelOperation(\"opRunNow\", \"runNow\", options?)`,",
  "which registers a mounted page action entry automatically. Pass `{ entry: false }` for a background flow or",
  "to subscribe ahead of time to an operation behind a dialog. For example,",
  "`usePanelOperation(\"submit\", \"apply\", { entry: false })` exposes the operation read through `state`. Once",
  "`state.value.status === \"ready\"`, pass `state.value.value.apply?.unavailable?.reason` to `<sdk-tooltip>` on the outer disabled toolbar button.",
  "Only the dialog's `OperationButton` registers a `page_action`.",
  "",
  "In Vue, call the hook’s `run(input)`. The SDK obtains the target from the binding and the host",
  "handles confirmation and requests. For an action write, the hook resolves to a receipt. Read these fields before",
  "updating the editor or announcing a successful write.",
  "",
  "- `decision: \"cancel\"` means the user cancelled. Keep the editor open.",
  "- On `decision: \"confirm\"`, read `response`. If its kind is `not-dispatched`, show its message.",
  "- For a single dispatched call, `response.outcome.kind === \"success\"` confirms the write. Use its `data` and then",
  "  show success. On `refusal` or `failure`, keep the edits and show the owner's message and any named field errors.",
  "- A successful create carries the owner-reported `created: { objectType, primaryKey }`, also available as",
  "  `operation.created` on completion. Without it, the success has no key to navigate to. Use `affected` for refresh.",
  "- A null or `unknown` outcome leaves the result unconfirmed. A batch receipt reports one outcome per item.",
  "",
  "`OperationInputDialog` uses password inputs for owner fields with `secret: true`. `PanelHost` mounts",
  "`SecretDeliveryDialog` once per panel and delivers one-time secrets from all write entries, including",
  "`ObjectForm`, `OperationButton`, `ObjectList` row actions and `usePanelOperation`. The operator receives the",
  "secret. Assistant observation hides the plaintext, and the assistant leaves secret entry and delivery to the person.",
  "",
  "## Page header and navigation",
  "",
  "Place the official presentational `<page-header>` component at the top of a panel's content when the page needs a",
  "header, and omit it for headerless pages. Pass `title` (or a `#title` slot with a projection-bound component such as",
  "`<projection>` / `ObjectSummary`), optional `description`, optional `back-label` + `@back` wired to",
  "`usePanelContext().navigateBack(instance.state.values.value.catalogPath)` on detail entries (with `catalogPath` wired from the entry's `inputs` into an `external: true` state) or `usePanelBack` for panel-local views, right-side controls in `#actions` (such as ordinary `<sdk-button>`, `<OperationButton>`, inline counts,",
  "or search inputs), and optional `:draft` from `usePanelFormDraft` for Save/Discard/unsaved feedback. Buttons in",
  "`<page-header>` change declared panel state or call declared owner operations, so skills continue to produce valid",
  "deep-link addresses and `page_action` calls.",
  "",
  "For forward navigation, call `usePanelContext().navigate(panelAddress(path, state))`. Never hardcode sibling entry",
  "paths inside a panel: declare an `external: true` string state (for example `detailPath` or `catalogPath`) and wire",
  "each target entry's path from `panelUses[].inputs` in `application.json`; `panel uses <application-id>` lists only",
  "the entries the caller can open, so it does not confirm what the application declares. A detail entry leaves with",
  "`navigateBack(fallback)` (see `PanelContext`); the catalog-to-detail pattern is the",
  "[two-entry template](../templates/two-entry-catalog-detail/README.md).",
  "",
  "When `<page-header :draft>` carries Save and Discard, set `ObjectForm`'s `config.actions` to `\"none\"`, or to",
  "`\"create-only\"` to keep its Create bar; its other options are on `sdk read docs/components/ObjectForm.md`.",
  "",
  "## Display components",
  "",
  "Format business values with the official display components instead of panel HTML: `TypedValue`, `RecordTemplate`,",
  "`InfoBanner`, `ObjectRefCard`, `MetricCard`, `GroupedGrid`, `OperationResult`, and `ObjectList` columns with",
  "`valueMap`. Each binds `data.record`, `data.result` (`platform:MetricView/Output`) or `data.rows` as its page lists",
  "(`sdk read docs/components.md`, then `sdk read docs/components/<Name>.md`).",
  "",
  "A `<projection ref=\"...\">` template ref exposes `refresh()`, which re-reads that member only, and `component`, the",
  "mounted component's own API when its page documents one (for example `AgentChat.requestArtifactAction`).",
  "",
  "## Assistants beside the panel",
  "",
  "Assistants act through the page operator's live tools (`observe_display`, `present`, `fill_form`, `page_action`) on",
  "the same public state, mounted forms and declared operations as the reader. A `present` that would switch or",
  "unmount a dirty form returns `blocked_unsaved`.",
  "",
  "When a selection watcher resets related fields, use `instance.state.lastPatchedKeys` to preserve fields explicitly",
  "set in the same state patch, such as a trial dialog and its parameters supplied together by `present`.",
  "",
  "## List paging",
  "",
  `ObjectList's ${asCode("data.rows")} accepts ${inline(listReads.rows.results)} and supplies the declared parameters ${inline(listReads.rows.runtimeParams)}.`,
  "",
  "| Prop | Type | Required | Default | Description |",
  "| --- | --- | --- | --- | --- |",
  listSize.replace("`page-size`", "`config.pageSize`"),
  "",
  "## State in an address",
  "",
  "Each `deepLink: true` field has its own flat query parameter; a value equal to the field's `default` is omitted.",
  "Scalars write their value (`?tab=entries`). Single-type `object` fields use bare `primaryKey` (`?selected=my-app`),",
  "`object-union` fields use `className~primaryKey` (`?selected=platform:ObjectType~Student`), and `child-object` fields",
  "use `parentPrimaryKey~primaryKey` (`?field=Student~name`), or the bare child key while another `deepLink` field holds",
  "that parent. List fields repeat the parameter (`?tag=a&tag=b`); an empty list uses `?tag=`. Frame fields use the",
  "`frame.` prefix (`?frame.term=2026-fall`). Build in-app links with `panelAddress(path, state)` from `@ontomato/sdk/panel`.",
  `The shell owns ${inline(PANEL_ADDRESS_RESERVED_QUERY_KEYS)}.`,
  "",
  "### Child objects",
  "",
  `- State field type ${asCode(contractType(port, portSchema))}.`,
  `- A value in that field ${asCode(contractType(child))}.`,
  "",
  "### Object reference shapes quick reference",
  "",
  "| Where | Shape |",
  "| --- | --- |",
  "| Panel state, `@saved` event | `{ className, primaryKey }` |",
  "| URL query parameter (`deepLink: true`) | `primaryKey` (fixed `object`) or `className~primaryKey` (`object-union`) |",
  "| `instance.pageContext.value.selection` item | `{ id, label, ... }` |",
  "",
].join("\n");

if (process.argv.includes("--check")) {
  for (const destination of destinations) {
    assert.equal(await readFile(destination, "utf8"), contents, "Regenerate the panel runtime reference");
  }
} else {
  for (const destination of destinations) {
    await writeFile(destination, contents);
  }
}
