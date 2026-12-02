# OntoPlato Product Layer and Application Composition Standard

This standard defines the five product-layer object types, how applications are composed, what page authors must follow, and what the platform guarantees.

## Scope

1. Applies to all application assembly on the platform. Both external teams building custom applications and platform developers migrating built-in pages use the same SDK and the same `ontoplato-app-builder` skill.
2. Existing systems adapt to this standard; external custom formats are not preserved verbatim.
3. This standard specifies four areas: principles, the five-object model, authoring rules, and platform guarantees.
4. Domain-less platform administration pages (super-admin domain/account consoles, platform licensing, and system monitoring) remain native pages because product-layer entry admission, use grants, and runtime execution are domain-scoped (§2.3.1, §2.4).

## 1. Principles

1. **Ontology-grounded**: declare clearly what ontology element each UI block renders and what operation it invokes; business rules, data, and permissions stay with their owners.
2. **Agent-friendly**: use standard HTML, CSS, and Vue, keep platform-specific syntax minimal, provide runnable examples, and emit actionable diagnostics.
3. **General-purpose**: one model fits all pages; extend the general side when a legitimate page needs a capability rather than adding page-specific exceptions.
4. **Clear boundaries**: each object type owns one responsibility, maintained in one place.
5. **Simple**: every constraint must name the specific failure it prevents; never elevate a pattern that only holds for some pages into a universal rule.
6. **Non-bypassable permissions and non-regressing performance**: guard these two floors with the simplest mechanism that holds.

## 2. Model

### 2.1 Five object types

| Object | Responsibility | Boundary |
| --- | --- | --- |
| Base component | Defines how a UI block draws and interacts, with a machine-readable declaration | Presentation only (formatting, local sorting, selection, layout). Data belongs to the fact layer, calculations/mutations to the capability layer, and authorization to the governance layer. |
| Projection | Instantiates a base component against ontology elements with data bindings and display config | Binds only read functions, write functions, or agents — never a raw fact-layer class directly. |
| Panel | Composes projections and nested panels with layout, wiring, and typed public state | Path, menu label, and entry admission belong to the application using the panel, not to the panel itself. |
| Application | Publishable unit with name, icon, description, entry table, frame panel, delivery manifest, theme, and standalone flag | Applications never nest applications. |
| Agent | Configures system prompt, skills, model, data scope, external tools, and default automation identity | Peer to applications; can converse with users or be invoked by another agent. |

- **2.1.1 "Page" is not a sixth object type**: a page is an application entry using a panel.
- **2.1.2 Three component sources**: (1) official platform SDK catalogue, (2) third-party packages, (3) domain-registered author components.
- **2.1.3 Projection bindings**: bind platform generic reads or MetricViews (reads), Actions (writes), built-in platform reads/operations (`platform:*`), or an agent (`AgentChat` / `ConversationEntry`).
- **2.1.4 One panel model**: panels place projections and nested panels as named members (independent instances if placed twice; no circular references). Data-free official UI primitives are not members.
- **2.1.5 Cross-app reuse**: reference existing panels or projections by ID; each consuming application sets its own entry admission.
- **2.1.6 Generated page descriptions**: `ontoplato-page-operator` teaches generic method only; the platform generates each entry's live page description from its panel, projections, components, and optional `recipes.md`.

### 2.2 Four-layer UI hierarchy

1. **Platform shell** (sidebar, account area, app switcher, beside-conversation slot).
2. **Application frame panel** (app menu, badges, shared frame state; platform default frame used when omitted).
3. **Current entry panel** (placed inside the frame, or directly beside a conversation without frame).
4. **Inside the panel** (nested panels, projections, and data-free UI primitives).

### 2.3 Entries and opening modes

- **2.3.1 Entry admission belongs to the consuming application**: either open to all domain members or gated by that application's own permission code (non-menu entries remain addressable).
- **2.3.2 Three opening modes**: full-page in platform, beside a conversation (no frame), or standalone external link (when `allowStandalone: true`). Panel behavior and permissions are identical across all modes.

### 2.4 Permissions

Three non-overlapping layers:
1. **Entry admission** (platform app catalog per initiating user and consuming entry).
2. **Content use grant** (platform panel & projection use grants, separate from edit grants).
3. **Data & operation authorization** (owner enforces on every request; changing entry or hiding buttons never grants access).

- **2.4.1 Human actions** use the human user's identity and permissions.
- **2.4.2 Agent actions (human–agent parity)**: humans and agents operate the live page through the **same form, same button, same API, and same permissions**. Interactive agents inherit the signed-in user's permissions (`executionUserId` applies only to unattended automation); headless/delegated agents do not operate pages. Live page agents can:
  - **Observe**: read current public state, live unsaved form contents, and owner-scoped projection reads.
  - **Navigate**: open or switch entries with deep-linkable state written to the URL (refused if caller lacks entry admission).
  - **Update state**: update declared public state (including non-`deepLink` state) in place without reload or write.
  - **Fill form**: edit live form fields in place, highlight changes, leave unsaved, and never silently overwrite existing unsaved human edits.
  - **Save & execute**: invoke declared operations via the page's own entry; defaults to per-intent user confirmation in conversation (invalidated if the form or target changes; skipped only in full-auto sessions; each intent executes once).
  - **Two human-only exceptions**: choosing local files from the user's device for upload/import, and entering/receiving owner-marked secrets or one-time secrets. Only the active conversational agent modifies the user's visible page.

### 2.5 Sources and definitions

Panels, projections, and applications share the same authoring format whether domain-registered or platform built-in.

## 3. Rules for authors

### 3.1 Judgment rules (enforced by authors)

1. **Container-driven layout**: size by container (`@container`, flex, grid), never hardcoded window dimensions; work full-page, embedded, and beside a conversation.
2. **Reads through projections, writes through declared operations**: never call business APIs directly; local UI buttons use `<sdk-button>`, business writes invoke bound operations, inline forms bind an operation or are referenced via `draft`, and post-write state/navigation relies on operation receipts.
3. **No direct ontology rendering in panels**: display ontology data via base components (exceptions: unsaved drafts via component draft outputs, and read-only projection outputs in text-only slots).
4. **No business calculations or judgments in panels or base components**: calculations and thresholds belong to MetricViews, Actions, or platform reads; components only format via `RecordTemplate`, exact-match `valueMap`, or local text matching (`filteredCount`) on complete unpaged lists (paged lists always use owner `total`).
5. **Use only declared read-only projection outputs**: `usePanelOutput` / `usePanelOutputs` may only feed member inputs, drive presence/equality/zero visibility or navigation checks, or fill text-only slots.
6. **No automatic writes on display**: never mutate business data on mount, restore, select, or redraw.
7. **Component and asset reuse order**: follow official defaults → scoped panel CSS & theme tokens for appearance → `config` for behavior/data → official Vue slots → custom domain component as last resort (see `component-vs-panel-responsibility.md`).
8. **Explicit page headers**: panels place `<page-header>` when needed; the platform does not inject one.
9. **Public state and `deepLink`**: declare view-determining and form/dialog-opening state in `manifest.state`; mark `deepLink: true` only for view-restoration state, never for dialog toggles or active-edit trackers (see `url-parameters.md`); document common flows in `recipes.md`.
10. **Reuse first, escalate gaps to owners, verify migrated pages item by item**.
11. **Base components**: never call business APIs directly; declare clear `meaning`, data ports, config, inputs, outputs, and operations.

### 3.2 Machine-checked rules (`panel check`)

1. Use official SDK data-free UI primitives (`<sdk-*>`, `v-sdk-*`, `--sdk-*`), never third-party UI libraries (`el-*`, `--el-*`, `v-loading`, `element-plus`).
2. Panel manifests, typed public state, and projection/component bindings must conform to SDK schemas.
3. Component declarations specify `meaning` and actual data/config/ports.
4. Direct network calls (`fetch`, `XMLHttpRequest`, `EventSource`, `WebSocket`) inside panel or author component scripts are rejected.

## 4. Platform guarantees

1. **Data fetching & refresh**: the platform fetches projection reads, surfaces loading/empty/error/forbidden states, and refreshes affected reads after writes while preserving unsaved edits.
2. **State precedence**: external wired input → URL/open state → user-persisted value → declared default. Identity, permissions, locale, and theme are supplied by the platform.
3. **No accidental writes**: loading, refreshing, restoring URLs, or selecting never triggers business writes.
4. **Nesting isolation**: repeated panel placements keep isolated state; circular panel nesting is blocked.
5. **Scoped CSS & themes**: panel CSS is isolated per panel instance via native `@scope` and overrides official component appearance cleanly via `--sdk-*` tokens.
6. **Readable flat URLs & layout regions**: deep-linkable state encodes as flat named query parameters; the shell enforces admission and grants before mounting or exposing page context to agents; the bottom page composer does not consume panel layout height and can be disabled per entry (`pageComposer: "none"`).
7. **Reference protection**: referenced objects cannot be trivially deleted; component upgrades protect in-use interfaces; sharing a panel grants readable projection uses within the sharer's authority.
8. **Recovery**: authorized users can export/recover current platform definitions if local source files are lost.
