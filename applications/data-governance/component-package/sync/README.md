# 格物 · 数据同步

系统内置链路：`app-datagov-workbench` → `builtin-product-datagov-workbench` 的
`syncPanel` → `builtin-product-gewu-data-sync` → `builtin-product-gewu-data-sync-state`
→ `@ontomato/sdk:GewuDataSync`。入口在格物三栏的右侧工作台，不需要安装域组件、iframe 或浏览器开关。

组件使用原 `services/sync-engine/frontend` 的列表、详情、概览及向导，在独立 Pinia 和内存路由中运行。
请求适配器只调用投影声明的读取和具名操作。授权、项目归属和写入确认由现有平台及治理服务处理，
不从浏览器获取服务凭据。不把 API 派发、流程执行缺少读取契约的情况显示成零条。
创建目标、测试连接与自动创建目标不属于这四个操作，不得在打开页面时写入。

## 构建和升级

从仓库根目录执行（须已安装工作区及建模前端依赖）：

```sh
(cd services/sync-engine/frontend && npm ci --legacy-peer-deps)
node applications/data-governance/component-package/modeling/builtin/build-sdk-entry.mjs
npm run check:builtin-catalog
node --test applications/data-governance/component-package/sync/builtin.node-test.mjs
```

构建 Workbench 镜像时会同时生成两个 SDK 组件（同步的 `--sdk` 不覆盖域组件 `component.mjs`）。
目录改动还需同步构建 Data Engine；保持工作台和目录来自兼容的代码版本。
旧域投影仅作为接口契约对照，不能作为内置资源再登记一次。

主栈服务名为 data-gov-api / sync-engine 时可叠加本目录 `compose.sync.yml`；
使用独立 DataGov 编排时沿用 `deploy/docker-compose.datagov.yml` 内的服务名与变量。
只在后端包含项目访问及域归属校验时启用。升级前核对迁移版本；不允许以关闭鉴权代替配置。
确认目标列表走治理插件代理且成功；任务摘要还需核实同步服务 active-summary 返回成功，
不能用宿主 HTTP 200 代替。验收首先只读，目标与批次为空时不自动造数据。
