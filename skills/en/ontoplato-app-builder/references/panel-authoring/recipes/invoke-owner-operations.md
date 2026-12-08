# Invoke declared owner operations

Prefer a mounted `OperationButton`. It runs platform operations (`kind: "PlatformOperation"`) and customer business
Actions (`kind: "Action"`, object-targeted or targetless), shows the owner's reason for an unavailable operation, and has
a compact `iconOnly` form; its options are on `sdk read docs/components/OperationButton.md`.

### Wire a customer business `Action` on `OperationButton`

In the projection file, set `"componentId": "@ontomato/sdk:OperationButton"`, declare the object or object-list input
under `inputs` (`"data"` may be omitted when the projection declares no data reads), bind
`operations.<localName>.operation` to `{ "kind": "Action", "id": "<action-id>" }`, and point `config.operation` to
`"<localName>"`:

```json
{
  "componentId": "@ontomato/sdk:OperationButton",
  "inputs": {
    "target": { "kind": "object", "objectType": "ExpenseClaim" }
  },
  "outputs": {},
  "operations": {
    "approve": {
      "operation": { "kind": "Action", "id": "expense.approve" },
      "target": { "input": "target" }
    }
  },
  "config": {
    "operation": "approve",
    "type": "primary",
    "hideWhenUnavailable": true
  },
  "name": "approve-expense",
  "description": "Approve the selected expense claim",
  "visibility": "domain"
}
```

Then place the projection in `panel.json` with `"inputs": { "target": { "state": "selected" } }`. For a targetless
customer `Action` (such as creating a new record or running a global job), declare no target input and omit the
operation's `target`; see [Customer `ObjectType` forms and targetless Actions](customer-object-forms-and-actions.md).

### Custom button or menu (`usePanelOperation`)

If you draw a custom button or menu, call `usePanelOperation(member, name, options?)` in synchronous setup. Use the same
availability and disabled conditions for the visible control and the hook, and put shared post-operation behavior
in `onSettled`. The mounted hook registers the action automatically, so a reader's click and `page_action` share
its target, confirmation and settlement. Pass `entry: false` for a background flow or to read a dialog operation before
its button mounts ([Operation IDs and write results](../RUNTIME.md#operation-ids-and-write-results)).

```js
const { run, running, operation } = usePanelOperation("archive", "archive", {
  available: () => detailReady.value,
  disabled: () => saving.value,
  onSettled: (receipt) => {
    if (receipt.response?.outcome?.kind === "success") return goBack();
  },
});
```

Invoke `run()` from the button, use `!operation || saving || running` for its disabled state and show the button
only when `detailReady`. Setting a self-managed flag to `true` in the click handler before `run()` makes the click
a no-op if that same flag is passed as `options.busy`. Use the hook's returned `running` state to track its own run.

For an assistant row action, pass `rowKey` in the exact `<ClassName>:<primaryKey>` format. Copy it verbatim from
the snapshot row and pass it to `page_action` with the declared operation ID.
