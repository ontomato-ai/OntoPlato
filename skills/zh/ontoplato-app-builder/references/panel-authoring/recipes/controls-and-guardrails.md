# 面板控件、样式复写与平台护栏

- **`panel.mjs` 允许的导入。** 只允许从 `vue` 与 `@ontomato/sdk/panel` 导入。严禁引入 `element-plus` 或其他第三方 UI 库，严禁写 `<el-*>`、`v-loading` 或 `--el-*` 变量。
- **弹层与通知。** 弹窗与抽屉（如居中新建表单）使用 `<sdk-dialog>` / `<sdk-drawer>`。SDK 自动拦截关闭按钮、遮罩、Escape 与 `handleClose()`；放弃修改仅影响弹层内的脏表单。弹窗内放 `ObjectForm` 且需返回保护时，单向绑定 `:model-value`，在 `:before-close` 中仅当 `await dialogBack.back()` 成功时调用 `done()`，自定义底栏保存用 `usePanelFormDraft` 驱动（详见[保护表单弹窗](../../management-pages.md#保护表单弹窗)）。
- **原生面板 CSS。** 宿主用浏览器原生 `@scope ([data-panel-instance="..."]) to ([data-panel-instance])` 包裹 `<style>` / `panel.css`，规则仅作用于当前面板实例（含挂在其 `[data-panel-overlay-root][data-panel-instance]` 中的 `SdkPopover`/`SdkDialog`/`SdkDrawer` 弹层）并在嵌套面板边界自动停止。使用普通后代选择器（如 `.wrap .sdk-owner-form` 或 `[data-member="history"] .sdk-object-list-card`），不要写 Vue SFC 伪选择器 `:deep` / `::v-deep`。

## 用面板 CSS 覆盖官方组件外观

组件选型与外观复写边界见[组件与资产复用顺序](component-vs-panel-responsibility.md#组件与资产复用顺序权威规则)。具体复写时请记住：使用面板容器类或 `[data-member="<slot>"]` 限定作用范围，优先使用 `sdk read docs/components/<Name>.md` 与 `components.json` 公布的部件类名。

### 示例

```css
/* 1. 隐藏内置按钮（例如页面已有新建按钮时隐藏 AgentChat 内置新建对话按钮） */
[data-member="chat"] .sdk-agent-chat-header-actions > .sdk-agent-chat-btn {
  display: none;
}

/* 2. 调整 ObjectList 卡片高度与内边距 */
[data-member="history"] .sdk-object-list-card {
  min-height: 0;
  padding: 12px 16px;
}

/* 3. 调整局部区域主色（整应用/整面板主色请配置在 application.json / panel.json 的 theme 中） */
.brand-surface {
  --sdk-color-primary: #5f4bff;
}
```

要修改整个应用或面板（含弹层与暗色模式）的主色，在 `application.json` 或 `panel.json` 的 `theme` 中设置可覆写的 `--sdk-*` 变量（`sdk read docs/components/theme-tokens.md`）：

```json
{
  "theme": {
    "light": { "--sdk-color-primary": "#5f4bff" },
    "dark": { "--sdk-color-primary": "#8b7bff" }
  }
}
```

## 用 `PickerDialog` 弹窗选择添加项

不要手写弹窗选择器。放置一个绑定候选属主读法（`data.options` 或 `data.rows`）的 `PickerDialog` 投影，把它的 `open`（布尔、`deepLink: false`）与 `selected`（字符串主键列表、`deepLink: false`）两个端口与面板状态双向接线。

`panels/<panelId>/panel.json` 片段：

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

`projections/<picker-projection-id>.json`：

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
    <!-- 可选：由面板自身状态驱动的附加控件 -->
  </template>
</projection>
```

确认后需要属主写入时（如添加角色成员），调用以 `selected` 为参数的已登记面板操作（`usePanelOperation` / `OperationButton`），使人工确认与智能体 `page_action` 走同一操作。搜索方式与智能体路径见 `sdk read docs/components/PickerDialog.md`。
