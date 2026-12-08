# 扁平命名 URL 参数与 `deepLink` 规则

## 公开状态与 `deepLink` 规则（权威规则）

- **哪些状态进 `manifest.state`**：决定用户看到哪部分业务内容或打开业务表单/弹窗的状态（选中对象、页签、视图模式、筛选、排序、分页、编辑模式、新建/授权弹窗开关等），一律声明为面板公开状态，以便人和智能体通过 `present` 共用同一套视图控制；不影响业务内容的纯本地瞬态交互（悬停、帮助提示展开、滚动位置）留在 Vue 私有状态里。
- **哪些状态允许标 `deepLink: true`**：**只有回到同一视图所需的状态**才能标 `deepLink: true`——例如 `selected`、`tab`、`search`、`filter`、`sort`、视图模式。
- **严禁标 `deepLink: true` 的状态**：`creating`、`grantDialog`、`dialog`、`compose`、`editingEntryId` 等弹窗开关与瞬时编辑态**严禁标 `deepLink: true`**（保持 `deepLink: false`），避免把链接发给他人时一打开就自动弹框，同时仍保持公开以便智能体打开与检查。

## 用 `panelAddress` 构造扁平地址

目标入口的 `path` 以本应用 `application.json` 的 `panelUses` 为准（见[应用源码结构](../../../GUIDE.md#应用源码结构)）；`panel uses <app-id>` 只返回调用者能进入的入口。通过 `@ontomato/sdk/panel` 的 `panelAddress(path, state)` 生成跳转地址：

```js
import { panelAddress, usePanelContext } from "@ontomato/sdk/panel";

const { navigate } = usePanelContext();
// 单类型对象状态 -> "/ontology/relations/detail?selected=belongs_to"
await navigate(panelAddress("/ontology/relations/detail", { selected: ref.primaryKey }));
// 多类型 object-union 状态 -> "/ontology/map?selected=platform:ObjectType~Student&tab=relations"
await navigate(panelAddress("/ontology/map", {
  selected: { className: "platform:ObjectType", primaryKey: "Student" },
  tab: "relations",
}));
```

每个 `deepLink: true` 字段各占一个扁平查询参数；各状态类型的编码见[地址中的状态](../RUNTIME.md#state-in-an-address)。外壳保留参数（`standalone`、`from`）以及 `frame.*` 参数会由 `panelAddress` 自动保留，不要把它们用作面板状态名。
