# 格物 · 数据同步（B 模块）

`feature-datagov-fusion-fix` 分支上格物原生数据同步模块的源码。它复用原版数据同步前端（`services/sync-engine/frontend` 的 Vue 组件、CSS、交互与口径），以平台产品层接入：

- `applications/data-governance/component-package/sync/`（本目录）：域组件源码。`src/entry.js` 把原版同步视图（`SyncRunsV2` 列表/详情、`StartSyncV2` 概览、`SyncWizardV2` 数据发布向导）包进嵌套 Vue 应用，用 memory history 承接原路由；`src/request-bridge.js` 把原 `@/utils/request` 的调用转发给面板上下文提供的 `gewu.dataSync.ops.v1`，模块内不直连网络。组件 id：`domain-component:32b5d889-fc93-446f-b6f8-94987a222182`。
- `applications/data-governance/projections/datagov-data-sync-state.json`：绑定该域组件的投影。
- `applications/data-governance/panels/datagov-data-sync/`：格物应用侧的同步面板（原 `datagov-workbench-native` 的 sync 槽位已指向 `panelId: "datagov-data-sync"`，A 的 application.json 无需改动）；`panel.mjs` 负责平台会话交换与同源治理代理请求，并向域组件 `provide` ops。

## 构建域组件

```sh
cd services/sync-engine/frontend && npm ci --legacy-peer-deps
cd ../../../applications/data-governance/component-package/sync && node build.mjs
```

构建产物写入本目录的 `component.mjs`（作为域组件登记源码，仓库内保留一份可直接登记的产物）。登记时使用 `component register <this-directory>`；面板与投影通过平台产品目录接口登记，或由 A 的格物应用登记流程统一发布（B 不改 A 的 `application.json` / 组件总清单 / 整应用发布配置）。

开发环境可在浏览器 `localStorage` 里用 `gewu.dataSync.apiBase` 指向独立的治理 API 代理（不改源码内默认值）；该分支正式默认走 `/apps/app-datagov-workbench/api`。

面板 ops 默认处于只读窗口：非 GET 请求在发出前被拒绝（只读预检 POST 例外）。只有在已具备可信发布回执、获批隔离目标且经过确认的窗口，才在该浏览器设置 `localStorage["gewu.dataSync.writes"] = "on"` 放开写入；不要把它当作长期开关。

范围、验证与缺口见 `docs/design/2026-12-20-datasync-fusion-fix-b.md`。
