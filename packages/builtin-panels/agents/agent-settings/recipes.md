# Agents catalog: how this panel works

Full-width directory of the domain's `platform:AgentDefinition` records — custom agents, product preset agents, and
system built-in agents (`app-builder`, `ops-diagnosis`, `retrieval`). Shared by Ontology Manager (`/ontology/agents`)
and Agent Platform (`/agents/settings`), each wiring its own sibling `detailPath` via application entry `inputs`.

## State

- `search` (`string`, `deepLink: true`): local search query filtering agents by name, category, status, or description.
- `creating` (`boolean`, `deepLink: true`): compatibility state that forwards to `<detailPath>?creating=true`.
- `detailPath` (`string`, `external: true`; not deep-linked): wired by the hosting application entry
  (`/ontology/agents/detail` or `/agents/settings/detail`).

## Navigation and creation

- Opening the catalog selects nothing automatically. Clicking any row opens `<detailPath>?selected=<id>`.
- New agent opens `<detailPath>?creating=true` directly. The full editor owns the unsaved form;
  the catalog probes `platform:AgentDefinition.createForm` only to check creation permission.
  No record is created until the editor's first save.
