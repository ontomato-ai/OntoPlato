# 格物 · 数据同步（B 模块）

格物应用内的数据同步模块源码。它复用原版数据同步前端（`services/sync-engine/frontend` 的 Vue 组件、CSS、交互与口径），以平台产品层接入：

- `components/gewu-data-sync/`：域组件源码。`src/entry.js` 把原版同步视图（首期为 `SyncRunsV2` 列表与 `BatchDetailDrawer` 详情）包进嵌套 Vue 应用，用 memory history 承接原路由；`src/request-bridge.js` 把原 `@/utils/request` 的调用转发给面板上下文提供的 `gewu.dataSync.ops.v1`，模块内不直连网络。
- `projections/gewu-data-sync-state.json`：绑定该域组件的投影。
- `panels/gewu-data-sync/`：格物应用侧的同步面板；`panel.mjs` 负责平台会话交换与同源治理代理请求，并向域组件 `provide` ops。
- `application.json`：联调用独立应用声明（A 负责把它并入正式格物应用的入口清单）。

## 构建域组件

```sh
cd services/sync-engine/frontend && npm ci --legacy-peer-deps
cd ../../../applications/gewu-data-sync/components/gewu-data-sync && npm ci --legacy-peer-deps
node build.mjs
```

构建产物写入 `components/gewu-data-sync/component.mjs`，随后用面板构建技能的命令登记：

```sh
node <panel-builder>/scripts/ontomato.mjs component register applications/gewu-data-sync/components/gewu-data-sync
node <panel-builder>/scripts/ontomato.mjs panel check applications/gewu-data-sync
node <app-builder>/scripts/ontomato.mjs panel register applications/gewu-data-sync
```

开发环境可在浏览器 `localStorage` 里用 `gewu.dataSync.apiBase` 指向独立的治理 API 代理（不改源码内默认值）；正式环境默认走 `/apps/app-datagov-workbench/api`。

面板 ops 默认处于只读窗口：非 GET 请求在发出前被拒绝（只读预检 POST 例外）。只有在已具备可信发布回执、获批隔离目标且经过确认的窗口，才在该浏览器设置 `localStorage["gewu.dataSync.writes"] = "on"` 放开写入；不要把它当作长期开关。

范围与缺口见 `docs/design/2026-12-19-gewu-data-sync-b.md`。
