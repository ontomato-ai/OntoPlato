# 格物 · 数据同步

系统内置链路：`app-datagov-workbench` → `builtin-product-datagov-workbench` 的
`syncPanel` → `builtin-product-gewu-data-sync` → `builtin-product-gewu-data-sync-state`
→ `@ontomato/sdk:GewuDataSync`。入口在格物三栏的右侧工作台，不需要安装域组件、iframe 或浏览器开关。

组件使用原 `services/sync-engine/frontend` 的列表、详情、概览、向导、API 源、编排和数据工具，在独立 Pinia 和内存路由中运行。
请求适配器只调用投影声明的读取和具名操作。授权、项目归属和写入确认由现有平台及治理服务处理，
不从浏览器获取服务凭据。不把 API 派发、流程执行缺少读取契约的情况显示成零条。
打开概览时只读已有目标和当前项目域内可写的 PostgreSQL / MySQL 连接。唯一可用的平台连接默认选中，多连接需显式选择。已绑定且测试成功的同一目标直接进入向导；首次绑定通过 `sync.targets.usePlatformTarget` 确认、测试连接和回读，不会启动发布。绑定要求项目的 `data_sync.manage` 权限。连接变更、无权限或连接测试失败时不自动换库。
同步服务需可用的 `DATA_SYNC_SOURCE_DATABASE_URL` 和 `PLATFORM_DATABASE_URL`。平台只读源、内置账本以及无受托读取通道的加密连接不提供直接绑定；不将密文当密码使用，不向浏览器传递平台连接凭据。

## 能力归属

一个内置同步面板，四个成员。概览和任务共用目标、批次及发布向导。其余三个成员分别提供独立的投影读写上下文；切换路由只切换原生视图，不复用上一个成员的授权。任务页复用 API 派发和流程记录的读法与操作，不重复注册，不在删除派发时级联删除批次。

| 成员 | 投影 | 组件 | 读 / 写绑定数（含复用） |
| --- | --- | --- | --- |
| sync | builtin-product-gewu-data-sync-state | GewuDataSync | 15 / 11 |
| api | builtin-product-gewu-sync-api | GewuSyncApiSources | 3 / 8 |
| flows | builtin-product-gewu-sync-flows | GewuSyncFlows | 5 / 9 |
| tools | builtin-product-gewu-sync-tools | GewuSyncTools | 11 / 8 |

- 读：列表和详情走既有对象读。任务页的进行中、失败历史通过 taskCounts 调用当前域的系统 MetricView「格物·同步任务状态汇总」和读 Function，参数仅为同次服务回执的四个全项目计数，不传来源行。缺指标或无权限显示待核对，不能用当前页、派发数或零补齐。指标注册随 GEWU_BUILTIN_DOMAINS 启用，未配置的域不会自动创建。
- 写：去重后 32 个 Workbench PlatformOperation（kind: action），含原有的 4 个。项目、操作者及凭据由宿主确定；平台确认后由原数据治理服务执行。相同意图的进程内并发合并不是跨进程幂等保证。它们不是 Data Engine 独立 Action；目前沙箱没有到同栈同步服务的受授权写回通道，不将空函数注册成已发布动作。流程编排是同步服务的 DAG，不是平台审批 Workflow，也不自动配置 Trigger。
- API 源实际派发需要先绑定来源表。编排运行需要已安装插件、可用执行器及权限。未授权的目标维护、SQL/归档文件下载、MQL 真执行等入口保留禁用。同步成功回执不等于目标数据校验；另按相同时间口径核对对象字段及关系端点。

## 构建和升级

从仓库根目录执行（须已安装工作区及建模前端依赖）：

```sh
(cd services/sync-engine/frontend && npm ci --legacy-peer-deps)
node applications/data-governance/component-package/modeling/builtin/build-sdk-entry.mjs
npm run check:builtin-catalog
node --test applications/data-governance/component-package/sync/builtin.node-test.mjs
# Optional: set GEWU_TEST_BROWSER to a local Chromium executable.
node applications/data-governance/component-package/sync/platform-target.browser.mjs
```

构建 Workbench 镜像时会同时生成两个 SDK 组件（同步的 `--sdk` 不覆盖域组件 `component.mjs`）。
目录改动还需同步构建 Data Engine；保持工作台和目录来自兼容的代码版本。
旧域投影仅作为接口契约对照，不能作为内置资源再登记一次。

主栈服务名为 data-gov-api / sync-engine 时可叠加本目录 `compose.sync.yml`；
使用独立 DataGov 编排时沿用 `deploy/docker-compose.datagov.yml` 内的服务名与变量。
只在后端包含项目访问及域归属校验时启用。升级前核对迁移版本；不允许以关闭鉴权代替配置。
确认目标列表走治理插件代理且成功；任务摘要还需核实同步服务 active-summary 返回成功，
不能用宿主 HTTP 200 代替。验收首先只读，目标与批次为空时不自动造数据。
