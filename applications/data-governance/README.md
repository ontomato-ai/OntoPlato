# 格物（Data Governance）

格物是 OntoPlato 内置的本体与数据治理应用。应用声明、原生面板、投影定义及原版 Vue 工作台源码均维护在本目录。

## 目录

- `application.json` 声明唯一的格物应用入口。
- `panels/` 包含工作台、数据源、本体建模、数据同步、问数语义、会话、对象详情和质量面板。
- `projections/` 包含面板使用的平台本体读取和属性编辑定义。
- `ui/` 是原版 Vue 界面和共享建模组件的源码。
- `component-package/` 保存平台组件包源码。`modeling/` 从原版 Vue SFC 构建正式的本体建模域组件，`modeling-candidate/` 保留图谱和建模宿主无关辅助模块。

## 构建

在 `ui/` 运行 `pnpm build` 构建 Vue 应用。使用现有 Vite 工具链在组件包目录构建平台组件。本体建模域组件通过 `node --import ./packages/contracts/node_modules/tsx/dist/loader.mjs applications/data-governance/component-package/modeling/build.mjs` 构建；打包生成的 bundle 和 archive 属于构建产物，不提交到源码仓库。
