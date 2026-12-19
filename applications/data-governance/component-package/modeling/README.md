# Native modeling component

This directory reconstructs the original DataGov modeling workbench as the
OntoPlato domain component `domain-component:71288792-a687-40ec-8510-431948c97a95`.

## Sources

`build.mjs` composes the original Vue SFCs from `applications/data-governance/ui/src`
with the host-neutral helpers in `../modeling-candidate/`:

- `graph-data.mjs` contains the relation-domain subset filter and stable ontology tree.
- `modeling-session.mjs` contains conversation and attachment state.
- `model-editor.mjs` contains the platform-named create/edit form adapter.
- `postgres-form.mjs` contains the DataGov form adapter used by the source editor.

No component code calls the legacy DataGov HTTP API. The component reads objects,
relationships and attributes through the platform projection, and writes through the
named platform operations declared in `../../projections/gewu-modeling-session.json`.

## Configuration

The host injects deployment-neutral configuration through the projection `config`.
`scopeId` is optional and only controls the original workspace empty-state scope; it
defaults to a positive local scope when the host does not provide one. The build rejects
hard-coded application IDs, legacy API paths, credential storage reads and network calls
inside the emitted component module.

## Build

From the repository root, after the workspace dependencies are installed:

```sh
node --import ./packages/contracts/node_modules/tsx/dist/loader.mjs \
  applications/data-governance/component-package/modeling/build.mjs
```

The artifact defaults to `applications/data-governance/component-package/dist/modeling/component.json`.
Set `MODELING_BUILD_OUT` to write it elsewhere. The build verifies:

- the declaration in `declaration.json` matches the projection component ID;
- the projection and declaration pass the platform compatibility check;
- the relation-domain filter keeps two objects and one relationship for the sample graph.

The platform panel `gewu-modeling` binds this component through its `modeling` slot and
`gewu-modeling-session` projection. Panel registration, deployment paths and release
state are host responsibilities and are not emitted by this build.
