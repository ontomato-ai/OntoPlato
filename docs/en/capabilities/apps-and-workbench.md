# Apps and workbench

Read this page to open and verify existing applications, view dashboards, or find the app-building process and SDK documentation for an Agent.

<a name="use-an-existing-application"></a>

## Use existing applications and dashboards

- **Personal workspace and finding applications**: the default landing page after signing in is **Personal workspace** (`/home`). Open **Application gallery** to search for and enter applications; frequently used applications can be pinned to **Personal workspace**, and recently visited entries also remain there.
- **Product names and functional entries**: the platform rail keeps functional names, while the application area uses the product name as its primary identity: Analysis for Agent platform, Episteme for Ontology-enhanced knowledge base, Pelagos for Application gallery, Forma for App builder, Nous for Agent builder, and Polis for Permissions. Applications with a secondary menu show the product name above its functional heading, with the functional name in small supporting text. Applications without a secondary menu show the product name at the far start of the content header, separated by a subtle rule from the functional name and description stacked beside it. Record titles, back links, and page actions remain available. Chinese interfaces emphasize the Chinese product name with its English name in supporting text; English interfaces emphasize the English product name.
- **Three opening modes and deep links**: application entries can be opened inside the platform, side-by-side next to a conversation, or via a standalone link (with `?standalone=1`, hiding the platform sidebar; an application may disable standalone opening in its configuration). Public page state is written directly into standard URL query parameters (such as `/dashboards?dashboardId=...&cardId=...`), so copying the link or refreshing returns to the same selected state.
- **Use Dashboards**:
  - Open **Dashboards** from the sidebar to view, group, and organize common business metrics, supporting three card types—**chart cards**, **metric cards** (single-row results), and **table cards**—strictly isolated per user and current domain.
  - There are two ways to capture cards from a data Q&A conversation: click **Add to Dashboard** on a single chart or data card to add that chart (preserving its visualization spec) or data table (saved directly as a full-width table card) into a new or existing dashboard; to have the model plan multiple cards from an entire answer, click **Create Dashboard** below the answer.
  - When opening, refreshing, or adjusting filter parameters on dashboard cards, the platform executes only the bound MetricView (`MetricView`) under the current user's permissions—it never reruns chart-generation skills and never aggregates business numbers in the browser. If a MetricView's output columns change and no longer match the chart binding, the card explicitly displays `CARD_OUTPUT_MISMATCH` along with the missing fields. If you have questions about how a metric is defined, inspect its original definition under **Ontology manager → Capabilities → Metric Views**; see [Query and metrics](query-and-metrics.md).
  - Personal dashboards can directly adopt candidate metrics that the creator is permitted to execute without publishing them first; however, placing a chart or metric component into a team-facing product panel or object view requires the metric to be published.
- **How components, projections, panels, and entries divide the work**:
  - **Base components** are general UI widgets provided by the SDK; a **projection** binds a base component to reads/operations plus display settings; a **panel** consists of layout, styling, state, and members (projections or nested panels) and saves its current definition directly (with version numbers preventing concurrent overwrites, and no separate publish snapshot).
  - An **application** uses **entries** to attach panels to concrete access paths, localized names (`names`), menu visibility (`inMenu`), fixed parameters, and admission policies. The same panel can be referenced directly by multiple application entries—updating a projection updates all references in sync, while paths and permissions remain managed independently per entry.
  - **Deleting an application with the panels and projections only it uses**: the delete confirmation lists the panels and projections only this application uses (found by following panel references from its frame, entries and delivery list; those still used by another application, entry, panel or object detail, platform-provided ones and ones you cannot see are not listed), with an **Also delete these panels and projections** checkbox that starts checked. Left checked, they are deleted one by one after the application; any you may not edit, or that something else started using meanwhile, is kept, and the completion message names it and why. Unchecked, only the application is deleted. A panel another application uses as its frame or in an entry cannot be deleted on its own either.

<a name="choose-the-authoring-reference"></a>

## Find app-building and SDK references

Application development details and the component catalog are maintained by the companion skills and the SDK-generated reference for the installed version; this page does not duplicate them. Before you start, go straight to the matching source:

| What you want to do | Where to look |
| --- | --- |
| Create an application, migrate old pages, or review the check, preview, and registration flow | `skills/en/ontoplato-app-builder/SKILL.md` in this repository |
| Choose a base component, or check which property configurations a component supports | Follow `ontoplato-app-builder` and its companion references to read the component reference generated from the installed SDK |
| Bind a query, metric, or business action to a projection on a panel | Use the target domain's author identity to discover available capabilities per `ontoplato-app-builder` |
| Have an agent interpret or operate the live page beside a conversation | Built-in platform skill `ontoplato-page-operator` (works automatically from the current page description) |
| Manage dashboard card layouts via CLI without a live page | `skills/en/ontoplato-dashboard/SKILL.md` in this repository |

After registering an application following the check, preview, and registration flow in `ontoplato-app-builder`, do not inspect it only with the author account—switch to a real target reader's identity, open the entry from **Application gallery**, and verify that data display and permission boundaries match expectations. To migrate a custom application to another deployment environment, bring along the workspace source files and registration materials (plus static assets such as images and fonts), prepare dependencies and grants in the target environment, and revalidate and register following `ontoplato-app-builder`.
