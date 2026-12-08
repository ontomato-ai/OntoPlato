# 数据同步前端（data-sync-service/frontend）

## 当前事实源

- 新版页面：`src/views/v2/`，入口 `/start`（概览）、`/api-sources`、`/runs`、`/flows`、`/tools`。
- 壳/导航：`src/views/v2/SyncV2Layout.vue`。
- 标准同步记录与失败详情：`SyncRunsV2.vue` + `BatchDetailDrawer.vue`。
- 数据工具子组件：`src/views/application/` 下 6 个内嵌组件（ManualExport / MQLImport /
  MetadataManagement / NamespaceManagement / SmartQaJsonRuleSync / SmartQaSemanticSync）。

## 已删除（2026-11-06，不要再引用）

- `views/PluginSyncHome.vue`
- `views/application/{ApplicationLayout,ReleaseBatches,ReleaseBatchDetail,ReleaseBatchesWorkspace,DataPreview,RelationalJsonRuleSync,SmartQaComingSoon}.vue`
- `views/project-workbench/WorkbenchSyncPanel.vue`
- 旧 ONN/同步历史组件：`OnnOneClickSyncModal`、`OnnSyncHistoryModal`、`SyncPreflightPanel`、
  `SyncClassScopeSelector`、`SyncDataVolumePanel`、`SyncChangePreview`、`SyncVersionSelector`、
  `TargetSyncHistoryModal`
- `stores/application.js`、`utils/syncIssueText.js`、`utils/syncClassMeta.js`

`/legacy`、`/legacy-app/*` 仅保留兼容重定向到 `/start`，不要恢复旧页面。

完整审计与保留清单见 `docs/architecture/2026-11-06-数据同步旧前端下线.md`。
