# Migrating an Existing Page into the Product Layer

Follow this step-by-step guide when moving an existing page (such as a legacy business page, frontend prototype, or standalone Vue page) into the OntoPlato product layer as a standard panel application.

There is one core goal: **preserve everything humans can see and do while giving agents the exact same form, button, API, and permissions.**

---

## 1. Role of the original page

The original page is your **specification**, not source code to copy-paste.

Before writing code, turn the original page into two checklists to verify against after migration:

1. **Visible business content checklist**: every block of business data shown to users (table columns, summary numbers, detail cards/fields, charts, and role-based visibility).
2. **Executable actions checklist**: every user action (filtering, switching tabs, navigating to details, creating, editing/saving, deleting, approving, batch actions, and confirmation requirements).

> Migrate only what the original page actually uses today — neither pre-build speculative future features nor drop key existing operations.

---

## 2. What migrates and what must not be copied verbatim

| Category | Keep? | How to migrate |
| --- | --- | --- |
| Layout structure (two-pane cards, toolbars, header placement, dialog shells) | **Yes** | Rebuild with standard HTML, flex/grid, CSS `@container` queries, and platform tokens (`--sdk-*`, `--spacing-*`, `--page-gutter`, `--page-content-gap`). Never hardcode `window.innerWidth` or viewport-height subtractions. |
| Static copy, section headings, help notes, pure visual polish | **Yes** | Keep in `panel.html` (localized strings in `panel.json` `content.messages`); no projection needed. |
| Direct `fetch` / `axios` / `XMLHttpRequest` calls to business APIs | **No** | Remove completely. Reads go through projection declarations, writes go through declared operations; `panel check` rejects direct network calls. |
| Frontend sums, counts, or business judgments (e.g. "overdue if > 3 days") | **No** | Move to the capability layer (MetricView or Action). Base components only format owner-supplied values. |
| Hand-coded `<table>`, cards, or forms reading raw record fields | **No** | Replace with official SDK projections (`ObjectList`, `ObjectSummary`, `ObjectForm`, `ObjectHeader`, `ObjectRefCard`, `MetricCard`, `RecordTemplate`, `RecordGraph`, etc.). |
| Third-party UI library tags or tokens (`el-*`, `--el-*`, `v-loading`, `element-plus`) | **No** | Replace with official data-free primitives (`<page-header>`, `<sdk-*>`, `v-sdk-*`, `--sdk-*`). |

---

## 3. Map each checklist item to the product and capability layers

Run `node <this-skill>/scripts/ontomato.mjs panel type <type-id>` to inspect existing platform and ontology reads and operations:

| Original page element | Where it belongs in the product layer |
| --- | --- |
| **Lists, details, forms (customer classes such as `Student`, `Order`)** | Bind projections to platform generic reads (`query`, `record`, `form`, `createForm`). `bindsElement` in the catalogue marks applicable types only; every actual binding must go through a declared read or operation. |
| **Platform objects (such as `platform:Relationship`, `platform:Application`)** | Bind projections to built-in platform reads and management operations. |
| **Business-defined counts, summary sentences, status judgments** | Author a `MetricView` (read, with `sourceObjectTypes` for auto-refresh after writes) or `Action` (write). Base components format only via `RecordTemplate`, exact-match `valueMap`, or local text matching (`filteredCount`) on a complete unpaged list (paged lists always use owner `total`). |
| **Edit/save, delete, approve, create, global batch actions** | Bind published `Action`s or built-in platform operations. Edit Actions must accept all editable attributes (same name, `{ "formField": "/pointer" }`, or `{ "formFields": { "k": "/pointer" } }`; unaccepted fields become read-only). Create and global actions use targetless Actions (`target: { source: "none" }`, listed under `targetlessOperations` in `panel type <type-id>` or `panel type --all`). |
| **Missing business capability** | Have the capability owner add the read, MetricView, form field, or Action; never work around it in panel scripts. |

> **Current customer-class form & targetless Action boundaries**
> 1. **Restricted data-scope roles cannot run targetless creates**: if a role has only a restricted data scope on a targetless create Action, both humans and agents are refused consistently (`ACTION_TARGET_OUT_OF_SCOPE`).
> 2. **Omitting `affects` skips list auto-refresh**: always declare `affects` on targetless create Actions so lists and metrics refresh after creation.
> 3. **Targetless Actions do not auto-select from plain text output**: current adapters return `affected.objects: []` for targetless customer Actions; close/clear the create dialog with a success toast and let `affects` refresh the list.
> 4. **Clearing text fields submits `""`**: clearing a text field currently submits `""` rather than distinguishing database `NULL` from empty string.

---

## 4. State placement: public state, `deepLink`, and private Vue state

Follow the [public state and `deepLink` rules](panel-authoring/recipes/url-parameters.md#public-state-and-deeplink-rules-authoritative-rule) to decide what belongs in `manifest.state`, what may set `deepLink: true`, and what stays in private Vue state.

> Read projection-provided signals (selected label, list `total` / `loadedCount` / `filteredCount`, form `dirty`, owner scalar outputs) via `usePanelOutput(member, name)` instead of writable public state. Presence, equality, or zero checks for `v-if` visibility are not business calculations.

---

## 5. Component selection and visual overrides

Follow the [component and asset reuse order](panel-authoring/recipes/component-vs-panel-responsibility.md#component-and-asset-reuse-order-authoritative-rule) (official defaults → panel CSS/theme tokens → `config` → official Vue slots → custom domain component as last resort); see [Controls & guardrails](panel-authoring/recipes/controls-and-guardrails.md#override-official-component-appearance-with-panel-css) for concrete CSS override examples.

---

## 6. Button classification

1. **Pure local UI actions** (open create dialog, switch tab/view, go back, navigate, discard unsaved draft, refresh): plain `<sdk-button>`, no projection.
2. **Direct business writes** (delete, approve, publish, disable, targetless create): `OperationButton` projection, `ObjectList` `config.rowActions`, or `ObjectHeader` `operations`.
3. **Form Save / Discard**: `ObjectForm`'s own bar (`config.actions: "footer" | "create-only"`), or `<page-header :draft="formDraft">` wired with `usePanelFormDraft("form")`. When another member's operation submits a form draft, declare `draft: "<formMember>"` explicitly.

---

## 7. Application entries, admission, and frame

- **Entries (`application.json`)**: app ID starts with `app-`, entry paths under `/applications/<app-id>/`, unique `pageKey` per domain; menu entries provide `names` and hidden detail entries set `inMenu: false`; build cross-entry URLs with `panelAddress(DETAIL_PATH, { selected: ref.primaryKey })`.
- **Admission**: keep `panelUses[].id` stable; set `initialOpenEntryIds` on first publish (`[]` starts restricted); manage ongoing access via object policies.
- **Frame panel**: omit for the platform's default app menu; author a custom frame only when entries share frame-level state (deep-linkable frame state appears as `frame.<name>` in URLs). Frames are omitted beside conversations.

---

## 8. Verification checklist

1. **Static check**: `node <this-skill>/scripts/ontomato.mjs panel check <app-dir>` passes cleanly.
2. **Preview & publish**: preview the commit in Application Builder, publish after user confirmation (standard §2.4.2), and open the published entry.
3. **Original checklists**: verify every visible block and action under real data and permission denials.
4. **Dual-width check**: inspect at both full-page and beside-conversation narrow widths (no overflow, clean stacking, scrollable dialogs).
5. **Live assistant check beside conversation**: verify observe/read, navigate with flat URL, update public state without writes, `fill_form` with unsaved-edit protection, and `page_action` confirmation + auto-refresh.

---

## 9. Common pitfalls

| Pitfall | Why it fails | Correct approach |
| --- | --- | --- |
| Reading raw record fields directly in panel templates | Breaks projection traceability and assistant visibility | Render via official/registered projections; read only declared `usePanelOutput` signals in scripts |
| Summing rows or using `rows.length` as paged total | Hides business logic in UI and misreports paged totals | Move calculations to MetricView/Action; use `usePanelOutput("list", "total")` (`null` if unknown) |
| Passing whole row records into cell slots or doing math in slots | Breaks row data boundaries | `ObjectList` slots receive `value` / `displayText` / `tone` only; use nested `<projection :inputs="{ target: ref }">` for row details |
| Keeping tabs, filters, or create-dialog flags in private Vue `ref` | Invisible and uncontrollable for the assistant | Declare business view/dialog toggles in `manifest.state` |
| Marking `creating`, `editingEntryId`, or `grantDialog` as `deepLink: true` | Shared URLs pop open transient dialogs | Follow the `deepLink` rules in `url-parameters.md` |
| Triggering writes on page load or selection (e.g. auto mark-as-read) | Violates no-write-on-display | Write only on explicit user click or agent `page_action` |
| Customer form fields appear read-only unexpectedly | Customer forms allow editing only fields accepted by the bound save Action | Bind Action parameters by name or `{ "formField": "/pointer" }` / `{ "formFields": { ... } }` |
| Guessing newly created object ID from the last row of a refreshed list | Races under concurrency or sorting | Navigate only when the operation returns explicit `created`; otherwise close dialog and let `affects` refresh |
| Expecting clickable row selection without a writable public `selected` state | Lists forbid private selection | Bind writable `state: { selected: "selected" }` or navigate on `@choose` |

---

## 10. Before vs. after example (Student Directory & Maintenance)

### Before (legacy standalone Vue page with multiple violations)

```html
<!-- Legacy pattern: direct fetch, frontend counting, hand-coded table, private state, unconfirmed write -->
<script setup>
import { ref, computed, onMounted } from "vue";
const students = ref([]);
const selected = ref(null);
const showCreate = ref(false);          // Private state: assistant cannot open
const statusFilter = ref("all");        // Private state: not deep-linkable or controllable

onMounted(async () => {
  const res = await fetch("/api/students"); // Direct business API call
  students.value = await res.json();
});

const summaryText = computed(() => {    // Business calculation in UI
  const pending = students.value.filter(s => s.reviewStatus === "pending").length;
  return `Total ${students.value.length}, ${pending} pending`;
});

async function saveStudent(form) {
  await fetch(`/api/students/${form.id}`, { method: "POST", body: JSON.stringify(form) });
}
</script>

<template>
  <div class="header">
    <span>{{ summaryText }}</span>
    <el-button type="primary" @click="showCreate = true">New student</el-button>
  </div>
  <el-table :data="students" @row-click="row => selected = row">
    <el-table-column prop="name" label="Name" />
    <el-table-column label="Review status">
      <template #default="{ row }">
        <el-tag :type="row.pendingDays > 3 ? 'danger' : 'success'">{{ row.reviewStatus }}</el-tag>
      </template>
    </el-table-column>
  </el-table>
</template>
```

### After

Start from the [list-detail-edit template](templates/list-detail-edit/README.md). Keep selected student, search term, and edit mode in public state, with only selection and search marked deep-linkable. Bind list/detail reads to the Student class and bind create/save to its named Actions. Missing or forbidden records explain the reason in place in the detail header; switching records or opening create confirms unsaved edits first.

Display pending counts via an owner-defined MetricView projection. Bind delete (if needed) to the domain's delete Action using `OperationButton` ([Invoke owner operations](panel-authoring/recipes/invoke-owner-operations.md)). Verify beside a conversation that `present`, `fill_form`, and `page_action` operate the exact same form and refresh affected lists and metrics automatically.
