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

- **完整离线校验（推荐，同时核对属主读法、参数、操作、Action 与平台/域组件包）：**

```sh
node <this-skill>/scripts/ontomato.mjs panel check ./my-app \
  --sdk-dir "$SDK_RELEASE" \
  --type-table ./type-table.json \
  --component-package ./shared/charts \
  --domain-component-package ./local/charts
# 或直接调用独立校验脚本（需 --type-table）：
node <this-skill>/scripts/panel-check.mjs ./my-app --sdk-dir "$SDK_RELEASE" --type-table ./type-table.json
```

平台共享包通过 `--component-package <dir>` 传入，本域组件包通过 `--domain-component-package <dir>` 传入，两者可重复传参并允许同名并存，按同一规则核对声明与接线。离线模式下未提供本地目录的平台包、本域包或域单件依赖会被列为 `unchecked`（输出 `status: "unchecked"`），**不得视作已通过**。

- **仅结构离线校验（省略 `--type-table`）：**

```sh
node <this-skill>/scripts/ontomato.mjs panel check ./my-app --sdk-dir "$SDK_RELEASE"
```

省略 `--type-table` 会校验 `application.json`（含 `declaration.icon`，合法图标由 `node <this-skill>/scripts/ontomato.mjs sdk icons` 列出）、`panel.json`/`projections/*.json` 结构、允许的导入、CSS/UI 护栏与组件端口，**但不会核对属主读法、参数、操作或客户 `Action` ID**（可查看输出的 `typeTableChecked` 字段确认）。需要向服务端查已登记投影或面板时，运行在线 `node <this-skill>/scripts/ontomato.mjs panel check ./my-app`。

### `config` 键以组件单页为准

`config` 只能设置组件单页（`docs/components/<ComponentId>.md`，与 `components.json` 同源）公开的键；未公开键会被 `panel check` 拒绝并在运行期忽略（平台内置面板 `--builtin` 不受此限）。

### 指标图表与单成员刷新

`MetricChart` 是普通投影：`config.chartFile` 写存储图表文件（数据集 `source` 为空，不内嵌 `ontomato.metric` 或 `ontomato.dataset`），`data.result` 读取指标视图输出（`{ "source": { "object": { "literal": { "className": "platform:MetricView", "primaryKey": "<metricId>" } } }, "read": "result", "params": { … } }`）。`panel check` 按投影契约核对内联 `MetricChart` 成员：缺 `chartFile`、内嵌指标引用或 `data.result` 读法不对都会指出成员路径。复用已登记的图表投影时，按其投影 ID 放置（`target: { "projectionId": "<id>" }`）。需要原位刷新单个已挂载投影时，调用其 `<projection>` 模板 ref 的 `refresh()`（[展示组件](../RUNTIME.md#display-components)）。修改用户个人看板上的图表见[修改个人看板](personal-board-editing.md)。
