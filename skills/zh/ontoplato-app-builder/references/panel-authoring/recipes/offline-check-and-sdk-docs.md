# 离线校验与 SDK 组件参考

已安装的 SDK 发行目录包含 `docs/components.md`（分组概览）、组件单页 `docs/components/<ComponentId>.md`、`docs/components/ui-primitives.md`、`docs/components/theme-tokens.md`、`components.json`（机器可读目录）与 `docs/reference.md`（完整 API 参考，按需查阅）。在线环境用 `node <this-skill>/scripts/ontomato.mjs sdk read docs/components.md` 与 `sdk read docs/components/<ComponentId>.md` 读取。

### 从已连接环境拉取离线校验材料

离线运行 `panel check` 只需从目标部署拉取三个 SDK 文件（`sdk.json`、`components.json`、`node/panel-check.mjs`）以及作者类型表（`type-table.json`）：

```sh
mkdir -p "$SDK_RELEASE/node"
node <this-skill>/scripts/ontomato.mjs sdk read sdk.json > "$SDK_RELEASE/sdk.json"
node <this-skill>/scripts/ontomato.mjs sdk read components.json > "$SDK_RELEASE/components.json"
node <this-skill>/scripts/ontomato.mjs sdk read node/panel-check.mjs > "$SDK_RELEASE/node/panel-check.mjs"
node <this-skill>/scripts/ontomato.mjs panel type --all > ./type-table.json
```

### 运行离线校验（带类型表 vs. 仅结构校验）

- **完整离线校验（推荐，同时核对属主读法、参数、操作与 Action）：**

```sh
node <this-skill>/scripts/ontomato.mjs panel check ./my-app --sdk-dir "$SDK_RELEASE" --type-table ./type-table.json
# 或直接调用独立校验脚本（需 --type-table）：
node <this-skill>/scripts/panel-check.mjs ./my-app --sdk-dir "$SDK_RELEASE" --type-table ./type-table.json
```

- **仅结构离线校验（省略 `--type-table`）：**

```sh
node <this-skill>/scripts/ontomato.mjs panel check ./my-app --sdk-dir "$SDK_RELEASE"
```

省略 `--type-table` 会校验 `application.json`（含 `declaration.icon`，合法图标由 `node <this-skill>/scripts/ontomato.mjs sdk icons` 列出）、`panel.json`/`projections/*.json` 结构、允许的导入、CSS/UI 护栏与组件端口，**但不会核对属主读法、参数、操作或客户 `Action` ID**（可查看输出的 `typeTableChecked` 字段确认）。需要向服务端查已登记投影或面板时，运行在线 `node <this-skill>/scripts/ontomato.mjs panel check ./my-app`。

### `config` 键以组件单页为准

`config` 只能设置组件单页（`docs/components/<ComponentId>.md`，与 `components.json` 同源）公开的键；未公开键会被 `panel check` 拒绝并在运行期忽略（平台内置面板 `--builtin` 不受此限）。

### 指标图表与单成员刷新

复用已有仪表盘卡片的指标图表时，声明 `component: "MetricChart"` 与 `sourceCard: { dashboardId, cardId }` 并在 `state` 中接线输入；`MetricChart` 也可不带 `sourceCard` 直接绑定数据用于独立或预览图表。需要原位刷新单个已挂载投影（如某张卡片）而不重载整张面板时，给 `<projection slot="...">` 挂 Vue `ref` 并调用 `memberRef.value?.refresh()`；该 ref 的 `component` 属性同时暴露组件文档声明的实例 API（如 `AgentChat.requestArtifactAction`）。
