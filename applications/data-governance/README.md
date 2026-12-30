# 格物（Data Governance）

格物只通过平台原生面板入口 `/metron` 加载，不再发布单独的工作台页面。

## 目录

- `packages/data-engine-core/src/main/resources/applications/app-datagov-workbench.json` 是唯一的应用声明。
- `packages/builtin-panels/governance/{datagov-workbench,gewu-data-sync}` 维护内置面板和投影。这里的 `panels/` 和 `projections/` 仅保留组件契约与对照用例，不再注册第二个应用。
- `ui/` 是原版 Vue 界面和共享建模组件的源码。
- `component-package/` 保存平台组件包源码。`modeling/` 从原版 Vue SFC 构建正式的本体建模域组件，`modeling-candidate/` 保留图谱和建模宿主无关辅助模块。

## 构建

在仓库根目录执行 `node applications/data-governance/component-package/modeling/builtin/build-sdk-entry.mjs` 构建原生建模与同步组件，执行 `pnpm check:builtin-catalog` 核对内置登记。服务端从认证用户和域解析项目；浏览器仅调用投影读取和具名操作。
