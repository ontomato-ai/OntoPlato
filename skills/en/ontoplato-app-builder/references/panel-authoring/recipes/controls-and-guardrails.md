# Panel controls and platform guardrails

- **Allowed imports in `panel.mjs`.** Import only from `vue` and `@ontomato/sdk/panel`. Never import `element-plus`
  or any third-party UI library, and never write `<el-*>` tags, `v-loading`, or `--el-*` CSS tokens.
- **Overlays & notifications.** Use `<sdk-dialog>` / `<sdk-drawer>` for modal/drawer overlays (such as centered create
  forms). The SDK guards close-button, backdrop, Escape and `handleClose()` requests. Discard affects only dirty
  forms inside the overlay. For an `ObjectForm` with dialog Back handling, bind `:model-value` one way and use
  `:before-close` to call `done()` only when `await dialogBack.back()` succeeds. Drive a custom footer Save with
  `usePanelFormDraft`. See the [dialog recipe](../../management-pages.md#guard-a-form-dialog).
- **Native panel CSS.** The host wraps panel `<style>` / `panel.css` in native browser
  `@scope ([data-panel-instance="..."]) to ([data-panel-instance])`, so rules apply only to this panel instance
  (including its `[data-panel-overlay-root][data-panel-instance]` `SdkPopover`, `SdkDialog`, and `SdkDrawer` overlays)
  and stop at any nested panel boundary. Use ordinary descendant selectors such as `.wrap .sdk-owner-form` or
  `[data-member="history"] .sdk-object-list-card`. Omit Vue SFC selectors `:deep` and `::v-deep`.

## Override official component appearance with panel CSS

Follow the [component and asset reuse order](component-vs-panel-responsibility.md#component-and-asset-reuse-order-authoritative-rule) for boundaries between CSS appearance overrides and `config`. Scope every override under a panel container class or `[data-member="<slot>"]`, and prefer the part class names published in `sdk read docs/components/<Name>.md` and `components.json`.

### Examples

```css
/* 1. Hide a built-in button (e.g. hide AgentChat's built-in New chat button when the page has its own) */
[data-member="chat"] .sdk-agent-chat-header-actions > .sdk-agent-chat-btn {
  display: none;
}

/* 2. Adjust card height in an ObjectList */
[data-member="history"] .sdk-object-list-card {
  min-height: 0;
  padding: 12px 16px;
}

/* 3. Change the primary color for a panel region (or set in application.json / panel.json `theme`) */
.brand-surface {
  --sdk-color-primary: #5f4bff;
}
```

To change the primary color for the whole application or panel (including overlays and dark mode), set the overridable
`--sdk-*` tokens in `application.json` or `panel.json` `theme` (`sdk read docs/components/theme-tokens.md`):

```json
{
  "theme": {
    "light": { "--sdk-color-primary": "#5f4bff" },
    "dark": { "--sdk-color-primary": "#8b7bff" }
  }
}
```

## Pick items to add with PickerDialog

Do not hand-write a modal picker dialog. Place a `PickerDialog` projection bound to the candidate owner read
(`data.options` or `data.rows`), and wire its `open` (boolean, `deepLink: false`) and `selected` (string primary-key
list, `deepLink: false`) ports to panel state in both directions.

`panels/<panelId>/panel.json` excerpt:

```json
{
  "manifest": {
    "state": {
      "addMembersOpen": { "type": { "kind": "scalar", "type": "boolean" }, "default": false, "deepLink": false },
      "pickedMembers": { "type": { "kind": "list", "items": { "kind": "scalar", "type": "string" } }, "default": [], "deepLink": false }
    },
    "members": {
      "memberPicker": {
        "target": { "projectionId": "<picker-projection-id>" },
        "inputs": { "open": { "state": "addMembersOpen" }, "selected": { "state": "pickedMembers" } },
        "outputs": { "open": { "state": "addMembersOpen" }, "selected": { "state": "pickedMembers" } }
      }
    }
  }
}
```

`projections/<picker-projection-id>.json`:

```json
{
  "name": "Add members",
  "description": "",
  "visibility": "domain",
  "componentId": "@ontomato/sdk:PickerDialog",
  "inputs": {
    "open": { "kind": "scalar", "type": "boolean" },
    "selected": { "kind": "list", "items": { "kind": "scalar", "type": "string" } }
  },
  "outputs": {
    "open": { "kind": "scalar", "type": "boolean" },
    "selected": { "kind": "list", "items": { "kind": "scalar", "type": "string" } }
  },
  "data": {
    "options": { "source": { "type": { "kind": "PlatformObjectType", "id": "platform:User" } }, "read": "options", "params": {} }
  },
  "config": { "titleKey": "role.addMembersTitle", "confirmLabelKey": "role.addMembersConfirm" }
}
```

```html
<projection slot="memberPicker" @confirm="onMembersConfirmed">
  <template #extra>
    <!-- Optional placement-specific controls backed by the panel's own state -->
  </template>
</projection>
```

When confirming adds through an owner write (such as role members), run a registered panel operation whose parameter
reads `selected` (`usePanelOperation` / `OperationButton`), so a reader's confirm and an agent's `page_action` run the
same operation. Search and the agent path are described on `sdk read docs/components/PickerDialog.md`.
