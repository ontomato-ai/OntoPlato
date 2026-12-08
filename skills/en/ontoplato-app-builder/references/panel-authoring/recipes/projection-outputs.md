# Read-only projection outputs

Render business data with projections. Use `usePanelOutput(member, name)` in synchronous Vue setup for a declared
read-only output. It starts no reads. Only mounting the projection lets its component request its data. Keep the
producer mounted with `v-show` when temporarily hidden and its output controls surrounding layout. Wrap trailing
projections in a compact container (for example an inline-flex span inside `<app-menu #item-trailing>`) so the
projection's box fits the slot. Mount dependent UI only when its inputs are ready.

Wire one member's read-only output directly to another member's inputs in that member's placement. For example, connect
the `ObjectForm` member `form` to `AnnotatedCode.currentCode` in the code member's placement:

```json
{
  "inputs": {
    "currentCode": { "output": { "member": "form", "name": "draft", "path": "/function/code" } },
    "language": { "literal": "python" }
  }
}
```

Use a JSON Pointer for nested values and omit `path` for the whole output. Keep outputs such as
`usePanelOutput("list", "listed")` and `usePanelOutput("form", "draft")` outside writable `manifest.state`. A writable
output reaches state only through the placement's `outputs` ([Ports](../FIELDS.md#ports)).
