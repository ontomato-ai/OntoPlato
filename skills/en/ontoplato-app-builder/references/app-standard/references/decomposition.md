# Decomposition Checklist Template

Fill one sheet per page: "Understand" first, then "Decompose".

## Understand the page

| Question | Answer |
| --- | --- |
| Path and menu label | |
| Who can enter (all domain members, or which permission code) | |
| Which objects are shown and operated on (ontology classes) | |
| What counts as "selected" on this page | |
| Available actions | List form-based (edit then save) and click-based (run immediately) separately |
| Visual blocks on the page and what each draws | |
| Which APIs supply the data and who owns each | |

## Decompose

### Projections

One row for every block connected to data.

| Block | Base component | Data source | Read and parameters | Config | Inputs | Outputs and operations |
| --- | --- | --- | --- | --- | --- | --- |
| | Official component name; or "New: ..." | A class / one object / one operation (name the ontology element) | e.g. "filtered query with search", "MetricView result with term" | Fixed display options | Runtime values passed in | Emitted values; executable operations |

There are only three data sources:
- **A class**: all objects of a class (with optional filters).
- **One item**: a MetricView or a single object (fixed or passed via input).
- **One operation**: an Action (binding makes it invocable, never auto-executes).

Reading the same source twice with different parameters counts as two separate data bindings with distinct names.

### Panel

| Item | Specification |
| --- | --- |
| Members | Which projections and nested panels (list twice if placed twice) |
| Layout | Position and width of each member; conditional visibility; repeated blocks |
| State | One row per state: name, type (scalar, object, object-union, list), user-persisted?, deep-linkable?, external? |
| Wiring | Which member output writes which state; which member inputs read it |
| Events | Click actions: set state, invoke operation, open panel (inline, drawer, dialog, or navigate) |
| Assistant recipes | Step-by-step common tasks in plain language for `recipes.md` |

### Business logic moving to the capability layer

One row for every calculation, validation, mutation, or permission check currently in page code.

| Current UI logic | Target capability | Notes |
| --- | --- | --- |
| | MetricView / Function / Action / Permission policy | Inputs, outputs, affected objects |

### Custom UI components (last resort only)

List only components that official SDK components, CSS overrides, `config`, and slots cannot cover.

| Component | What it draws, does, and does not do | Required data | Config | Inputs | Outputs and operations |
| --- | --- | --- | --- | --- | --- |

### Ontology prerequisites to build first

| Missing item (class, relation, MetricView, Action) | Used by which projection |
| --- | --- |

## Application entry table

| Entry path | Panel | Wired panel inputs | Menu label | Group and order | Admission | Default assistant |
| --- | --- | --- | --- | --- | --- | --- |

Entries without a menu label stay hidden from the menu (`inMenu: false`) and open only via links or navigation from other panels.
