import test from 'node:test'
import assert from 'node:assert/strict'
import { existsSync, readFileSync } from 'node:fs'

const pluginHomeSource = readFileSync(new URL('../src/views/PluginSyncHome.vue', import.meta.url), 'utf8')
const syncPanelSource = readFileSync(new URL('../src/views/project-workbench/WorkbenchSyncPanel.vue', import.meta.url), 'utf8')
const apiSource = readFileSync(new URL('../src/api/index.js', import.meta.url), 'utf8')
const storeSource = readFileSync(new URL('../src/stores/application.js', import.meta.url), 'utf8')
const requestSource = readFileSync(new URL('../src/utils/request.ts', import.meta.url), 'utf8')
const metadataManagementSource = readFileSync(new URL('../src/views/application/MetadataManagement.vue', import.meta.url), 'utf8')
const dataPreviewSource = readFileSync(new URL('../src/views/application/DataPreview.vue', import.meta.url), 'utf8')
const releaseBatchesSource = readFileSync(new URL('../src/views/application/ReleaseBatches.vue', import.meta.url), 'utf8')
const releaseBatchDetailSource = readFileSync(new URL('../src/views/application/ReleaseBatchDetail.vue', import.meta.url), 'utf8')
const smartQaJsonRuleSyncSource = readFileSync(new URL('../src/views/application/SmartQaJsonRuleSync.vue', import.meta.url), 'utf8')
const smartQaSemanticSyncSource = readFileSync(new URL('../src/views/application/SmartQaSemanticSync.vue', import.meta.url), 'utf8')
const namespaceManagementSource = readFileSync(new URL('../src/views/application/NamespaceManagement.vue', import.meta.url), 'utf8')
const manualExportSource = readFileSync(new URL('../src/views/application/ManualExport.vue', import.meta.url), 'utf8')
const remotePluginPageSource = readFileSync(new URL('../../../frontend/src/views/plugins/RemotePluginPage.vue', import.meta.url), 'utf8')
const onnOneClickSyncModalUrl = new URL('../src/components/sync/OnnOneClickSyncModal.vue', import.meta.url)
const onnOneClickSyncModalSource = existsSync(onnOneClickSyncModalUrl)
  ? readFileSync(onnOneClickSyncModalUrl, 'utf8')
  : ''
const syncPreflightPanelSource = readFileSync(new URL('../src/components/sync/SyncPreflightPanel.vue', import.meta.url), 'utf8')
const syncIssueTextSource = readFileSync(new URL('../src/utils/syncIssueText.js', import.meta.url), 'utf8')

function cssRuleBody(source, selector) {
  const start = source.indexOf(selector)
  assert.notEqual(start, -1, `${selector} should exist`)
  const open = source.indexOf('{', start)
  let depth = 0
  for (let index = open; index < source.length; index += 1) {
    const char = source[index]
    if (char === '{') depth += 1
    if (char === '}') {
      depth -= 1
      if (depth === 0) return source.slice(open + 1, index)
    }
  }
  throw new Error(`${selector} body not found`)
}

test('plugin sync home derives visible targets from available capabilities and configured targets', () => {
  assert.match(pluginHomeSource, /availableTargetDefinitions/)
  assert.match(pluginHomeSource, /fetchDriverPlugins/)
  assert.doesNotMatch(pluginHomeSource, /const\s+keys\s*=\s*new Set\(\['onn'\]\)/)
  assert.doesNotMatch(pluginHomeSource, /\.\.\.targetDefinitions\.map\(target =>/)
})

test('external target plugins contribute database target definitions and generic config fields', () => {
  assert.match(pluginHomeSource, /function targetDefinitionFromPlugin/)
  assert.match(pluginHomeSource, /applicationStore\.targetPlugins/)
  assert.match(pluginHomeSource, /target_category/)
  assert.match(pluginHomeSource, /activeTargetPluginConfigFields/)
  assert.match(pluginHomeSource, /v-for="field in activeTargetPluginConfigFields"/)
  assert.match(pluginHomeSource, /pluginConfig/)
  assert.doesNotMatch(pluginHomeSource, /上传实施目标插件|插件包版本管理|下载公共模板/)
  assert.match(apiSource, /\/v1\/plugins\/target-packages\/upload/)
  assert.match(storeSource, /async function uploadTargetPlugin/)
})

test('unconfigured target interactions open the add-target modal instead of routing away', () => {
  assert.match(pluginHomeSource, /function openTargetInstall/)
  assert.match(pluginHomeSource, /@click="openTargetInstall\(\)"/)
  assert.doesNotMatch(pluginHomeSource, /message\.info\('请先添加目标系统配置'\)[\s\S]{0,160}goToApplication\('project-application-ontology-sync'\)/)
})

test('target installation persists through the plugin application API', () => {
  assert.match(pluginHomeSource, /handleSyncTargetInstallSubmit/)
  assert.match(pluginHomeSource, /buildTargetCreatePayload/)
  assert.match(pluginHomeSource, /applicationStore\.createTarget/)
  assert.match(pluginHomeSource, /applicationStore\.updateTarget/)
  assert.match(pluginHomeSource, /applicationStore\.testTarget/)
  assert.match(apiSource, /getDriverPlugins:\s*\(\)\s*=>\s*request\(\{\s*url:\s*'\/v1\/application\/driver-plugins'/s)
  assert.match(apiSource, /updateTarget:\s*\(projectId,\s*targetId,\s*data\)/)
  assert.match(apiSource, /testTarget:\s*\(projectId,\s*targetId\)/)
  assert.match(storeSource, /driverPlugins\s*=\s*ref\(\[\]\)/)
  assert.match(storeSource, /async function fetchDriverPlugins/)
  assert.match(storeSource, /async function createTarget/)
  assert.match(storeSource, /async function updateTarget/)
  assert.match(storeSource, /async function testTarget/)
  // 新增目标后按目标默认能力打开左侧栏菜单（ONN → 命名空间），而不是留在「同步数据」。
  assert.match(pluginHomeSource, /ensureActiveCapability\(syncTargetInstallForm\.targetType,\s*true\)/)
})

test('api default export does not reference removed jsonrule module', () => {
  assert.doesNotMatch(apiSource, /export default \{[\s\S]*\bjsonrule,\s*[\s\S]*\}/)
  assert.match(apiSource, /createJsonRuleReleaseBatch/)
})

test('release detail explains LLM cache reuse without a disconnected retry mode', () => {
  assert.match(releaseBatchDetailSource, /复用结果/)
  assert.match(releaseBatchDetailSource, /新生成/)
  assert.match(releaseBatchDetailSource, /节省调用/)
  assert.doesNotMatch(releaseBatchDetailSource, /force_llm_structuring_refresh/)
})

test('release detail keeps one overall progress bar and live write progress without the stage strip or object table', () => {
  const spinContainerBody = cssRuleBody(
    releaseBatchDetailSource,
    '.release-detail-page :deep(.ant-spin-container)',
  )
  const detailMetricStripBody = cssRuleBody(releaseBatchDetailSource, '.detail-metric-strip')
  const detailMetricBoxBody = cssRuleBody(releaseBatchDetailSource, '.detail-metric-strip .metric-box')
  assert.match(spinContainerBody, /padding:\s*10px/)
  assert.match(detailMetricStripBody, /display:\s*flex/)
  assert.match(detailMetricStripBody, /flex-wrap:\s*nowrap/)
  assert.match(detailMetricStripBody, /overflow-x:\s*auto/)
  assert.match(detailMetricBoxBody, /flex:\s*0\s+0\s+104px/)
  assert.match(releaseBatchDetailSource, /class="progress-summary"/)
  assert.match(releaseBatchDetailSource, /整体进度/)
  assert.match(releaseBatchDetailSource, /class="detail-panel live-progress-panel"/)
  assert.match(releaseBatchDetailSource, /实时写入进度/)
  assert.doesNotMatch(releaseBatchDetailSource, /class="stage-card"/)
  assert.doesNotMatch(releaseBatchDetailSource, /class="stage-item"/)
  assert.doesNotMatch(releaseBatchDetailSource, /releaseStageDefinitions/)
  assert.doesNotMatch(releaseBatchDetailSource, /<h3>写入对象<\/h3>/)
  assert.doesNotMatch(releaseBatchDetailSource, /objectWriteRows/)
})

test('configured target button opens an editable target configuration modal', () => {
  assert.match(pluginHomeSource, /editingTargetId/)
  assert.match(pluginHomeSource, /openTargetConfig/)
  assert.match(pluginHomeSource, /openTargetConfigModal/)
  assert.match(pluginHomeSource, /hydrateTargetInstallFormFromTarget/)
  assert.match(pluginHomeSource, /syncTargetModalTitle/)
  assert.match(pluginHomeSource, /handleTargetConnectionTest/)
  assert.doesNotMatch(pluginHomeSource, /function openTargetConfig\(\)\s*\{\s*switchTargetCapability/)
})

test('ONN target page exposes one-click sync with selectable content and live progress', () => {
  assert.match(pluginHomeSource, /import OnnOneClickSyncModal/)
  assert.match(pluginHomeSource, /class="sync-target-primary-action"/)
  assert.match(pluginHomeSource, /@click="openOnnOneClickSync"/)
  assert.match(pluginHomeSource, /<OnnOneClickSyncModal/)
  assert.match(pluginHomeSource, /steps:\s*\[\.\.\.onnOneClickSelectedSteps\.value\]/)
  assert.match(pluginHomeSource, /keepTargetPage:\s*true/)

  assert.match(onnOneClickSyncModalSource, /本体结构/)
  assert.match(onnOneClickSyncModalSource, /对象\/关系数据/)
  assert.match(onnOneClickSyncModalSource, /ontomap/)
  assert.match(onnOneClickSyncModalSource, /业务术语/)
  assert.match(onnOneClickSyncModalSource, /业务知识/)
  assert.match(onnOneClickSyncModalSource, /至少选择一项同步内容/)
  assert.match(onnOneClickSyncModalSource, /没有可用命名空间/)
  assert.match(onnOneClickSyncModalSource, /emit\('manage-namespace'\)/)
  assert.match(onnOneClickSyncModalSource, /<a-progress/)
  assert.match(onnOneClickSyncModalSource, /props\.run\?\.steps/)
  assert.match(onnOneClickSyncModalSource, /再次同步/)
  assert.match(onnOneClickSyncModalSource, /wrap-class-name="onn-one-click-modal"/)
  assert.match(onnOneClickSyncModalSource, /\n\s+centered\n/)
  assert.match(onnOneClickSyncModalSource, /max-height:\s*calc\(100vh - 32px\)/)
  assert.match(onnOneClickSyncModalSource, /\.ant-modal-body[\s\S]*flex:\s*1[\s\S]*overflow-y:\s*auto/)
  assert.match(onnOneClickSyncModalSource, /<template #footer>/)

  const primaryActionTextBody = cssRuleBody(pluginHomeSource, '.sync-target-rail-header .sync-target-primary-action span')
  assert.match(primaryActionTextBody, /color:\s*#fff/)
  const primaryActionBody = cssRuleBody(pluginHomeSource, '.sync-target-rail-header .sync-target-primary-action')
  assert.match(primaryActionBody, /border-color:\s*#1677ff/)
  assert.match(primaryActionBody, /background:\s*#1677ff/)
  const primaryActionHoverBody = cssRuleBody(pluginHomeSource, '.sync-target-rail-header .sync-target-primary-action:hover')
  assert.match(primaryActionHoverBody, /background:\s*#4096ff/)
})

test('ONN one-click entry resumes only an active run and starts completed runs from configuration', () => {
  const openFunction = pluginHomeSource.match(
    /async function openOnnOneClickSync\(\)[\s\S]*?\n}\n\nasync function handleOnnOneClickStart/,
  )?.[0] || ''

  assert.match(
    openFunction,
    /onnOneClickMode\.value\s*=\s*isOnnSyncRunning\(latestRun\)\s*&&\s*latestRun\?\.id\s*\?\s*'progress'\s*:\s*'configure'/,
  )
  assert.doesNotMatch(
    openFunction,
    /onnOneClickMode\.value\s*=\s*latestRun\?\.id\s*\?\s*'progress'\s*:\s*'configure'/,
  )
})

test('ONN one-click modal opens immediately while its remote context loads', () => {
  const openFunction = pluginHomeSource.match(
    /async function openOnnOneClickSync\(\)[\s\S]*?\n}\n\nasync function handleOnnOneClickStart/,
  )?.[0] || ''
  const modalOpenIndex = openFunction.indexOf('onnOneClickModalOpen.value = true')
  const firstRemoteAwaitIndex = openFunction.indexOf('await loadOnnNamespaces')

  assert.ok(modalOpenIndex >= 0, 'one-click modal should be made visible')
  assert.ok(firstRemoteAwaitIndex >= 0, 'one-click entry should refresh namespaces')
  assert.ok(modalOpenIndex < firstRemoteAwaitIndex, 'modal visibility must not wait for remote requests')
  assert.match(pluginHomeSource, /const onnOneClickPreparing = ref\(false\)/)
  assert.match(pluginHomeSource, /:loading="onnOneClickPreparing \|\| onnNamespaceLoading"/)
  assert.match(openFunction, /onnOneClickPreparing\.value = true/)
  assert.match(openFunction, /finally \{[\s\S]*onnOneClickPreparing\.value = false/)
  assert.match(openFunction, /applicationStore\.fetchLatestOnnSyncRun\(projectId, namespaceId\)/)
  assert.doesNotMatch(openFunction, /await queueNamespaceViewLoad/)
  assert.match(onnOneClickSyncModalSource, /class="onn-sync-preparing"/)
  assert.match(onnOneClickSyncModalSource, /正在读取命名空间和最近同步状态/)
  assert.match(onnOneClickSyncModalSource, /:closable="!submitting"/)
  assert.match(onnOneClickSyncModalSource, /:mask-closable="!submitting &&/)
  assert.match(onnOneClickSyncModalSource, /function closeModal\(\) \{[\s\S]*if \(props\.submitting\) return/)
  assert.match(pluginHomeSource, /async function handleOnnOneClickStart\(options = \{\}\) \{\s*if \(onnOneClickSubmitting\.value\) return/)
})

test('ONN preflight coalesces slow repeated requests into one in-flight call', () => {
  assert.match(pluginHomeSource, /let onnOneClickPreflightQueued = false/)
  assert.match(
    pluginHomeSource,
    /function queueOnnOneClickPreflight\(\)[\s\S]*?if \(onnOneClickPreparing\.value \|\| onnOneClickPreflightLoading\.value\) \{[\s\S]*?onnOneClickPreflightQueued = true[\s\S]*?return/,
  )
  assert.match(
    pluginHomeSource,
    /async function loadOnnOneClickPreflight\(\)[\s\S]*?if \(onnOneClickPreflightLoading\.value\) \{[\s\S]*?onnOneClickPreflightQueued = true[\s\S]*?return null/,
  )
  assert.match(
    pluginHomeSource,
    /async function loadOnnOneClickPreflight\(\)[\s\S]*?onnOneClickPreflightQueued = false[\s\S]*?const requestId = \+\+onnOneClickPreflightRequestId/,
  )
  assert.match(
    pluginHomeSource,
    /finally \{[\s\S]*?onnOneClickPreflightLoading\.value = false[\s\S]*?if \(onnOneClickPreflightQueued\)[\s\S]*?queueOnnOneClickPreflight\(\)/,
  )
})

test('ONN one-click defaults runtime identity conflicts to filtered continuation', () => {
  assert.match(onnOneClickSyncModalSource, /const excludeIdentityConflicts = ref\(true\)/)
  assert.match(
    pluginHomeSource,
    /identity_conflict_policy:\s*action\.identityConflictPolicy \|\| 'exclude_conflicting_objects'/,
  )
  assert.match(
    pluginHomeSource,
    /identityConflictPolicy:\s*options\.identityConflictPolicy \|\| 'exclude_conflicting_objects'/,
  )
  assert.match(
    pluginHomeSource,
    /identity_conflict_policy:\s*'exclude_conflicting_objects'/,
  )
})

test('ONN preflight keeps hard blockers while offering a scoped identity-conflict filter choice', () => {
  assert.match(apiSource, /preflightOnnSyncRun:[\s\S]*?onn-sync-runs\/preflight'[\s\S]*?silentError: true/)
  assert.match(storeSource, /async function preflightOnnSyncRun[\s\S]*?api\.application\.preflightOnnSyncRun/)
  assert.match(pluginHomeSource, /applicationStore\.preflightOnnSyncRun/)
  assert.match(pluginHomeSource, /:preflight-blockers="onnOneClickPreflight\?\.blockers \|\| \[\]"/)
  assert.match(pluginHomeSource, /:preflight-warnings="onnOneClickPreflight\?\.warnings \|\| \[\]"/)
  assert.match(onnOneClickSyncModalSource, /preflightWarnings/)
  // 已移除 /完整明细已显示在右侧/：该文案在 data-sync 前端不存在，检查项已由 SyncPreflightPanel.vue 承载
  assert.match(pluginHomeSource, /:blocker-summary="onnOneClickPreflight\?\.blocker_summary \|\| null"/)
  assert.match(pluginHomeSource, /:next-required-actions="onnOneClickPreflight\?\.next_required_actions \|\| \[\]"/)
  assert.match(pluginHomeSource, /:identity-conflict-filter="onnOneClickPreflight\?\.identity_conflict_filter \|\| \{\}"/)
  assert.match(
    pluginHomeSource,
    /identity_conflict_filter:\s*err\?\.apiDetail\?\.identity_conflict_filter \|\| \{\}/,
  )
  assert.match(onnOneClickSyncModalSource, /preflightBlockers/)
  assert.match(onnOneClickSyncModalSource, /blockerSummary/)
  assert.match(syncPreflightPanelSource, /summaryGroups/)
  // 已移除 /为什么会阻断/：面板改为「整改建议」分区，无此标题
  assert.match(syncPreflightPanelSource, /进入映射规则/)
  assert.match(syncIssueTextSource, /target_object/)
  assert.match(syncIssueTextSource, /mapping_type/)
  assert.match(pluginHomeSource, /openRuntimeContextBlockerDetails/)
  assert.match(syncIssueTextSource, /ontology:\s*'本体'/)
  assert.match(syncIssueTextSource, /mapping_rules:\s*'映射规则'/)
  assert.match(syncIssueTextSource, /relationship:\s*'关系'/)
  assert.match(syncIssueTextSource, /targetKindLabels\[targetKind\]/)
  // 下面三条随实现迁移改指向 utils/syncIssueText.js：检查项文案的拼装逻辑已从
  // OnnOneClickSyncModal.vue 抽出，且 targetTypeLabels 重命名为 TARGET_TYPE_LABELS。
  assert.doesNotMatch(
    syncIssueTextSource,
    /if \(targetField\) parts\.push\(`属性 \$\{targetField\}`\)/,
  )
  assert.match(
    syncIssueTextSource,
    /if \(TARGET_TYPE_LABELS\[targetType\]\) parts\.push\(`目标类型：\$\{TARGET_TYPE_LABELS\[targetType\]\}`\)/,
  )
  assert.doesNotMatch(
    syncIssueTextSource,
    /TARGET_TYPE_LABELS\[targetType\] \|\| blocker\.target_type/,
  )
  assert.match(onnOneClickSyncModalSource, /open-mapping-rules/)
  assert.match(syncPreflightPanelSource, /整改建议/)
  assert.match(onnOneClickSyncModalSource, /requiresQualityPreflight/)
  assert.match(onnOneClickSyncModalSource, /\['ontology', 'data', 'jsonrule'\]/)
  assert.doesNotMatch(onnOneClickSyncModalSource, /requiresDataPreflight/)
  assert.match(onnOneClickSyncModalSource, /excludeIdentityConflicts/)
  assert.match(syncPreflightPanelSource, /仅过滤冲突对象及引用它们的关系，保留原始数据/)
  assert.match(syncPreflightPanelSource, /执行时计算/)
  assert.match(pluginHomeSource, /identity_conflict_policy:\s*action\.identityConflictPolicy \|\| 'exclude_conflicting_objects'/)
  assert.match(pluginHomeSource, /identityConflictPolicy:\s*options\.identityConflictPolicy/)
  assert.match(onnOneClickSyncModalSource, /const excludeIdentityConflicts = ref\(true\)/)
  assert.match(pluginHomeSource, /openMappingRulesFromSync/)
  assert.match(pluginHomeSource, /view=rules/)
  assert.match(pluginHomeSource, /query:\s*\{\s*view:\s*'rules'/)
  assert.doesNotMatch(pluginHomeSource, /allow_partial_data_sync/)
  assert.doesNotMatch(onnOneClickSyncModalSource, /allowPartialDataSync|partialSyncConfirmed/)

  assert.match(releaseBatchDetailSource, /已按用户选择过滤身份冲突对象/)
  assert.match(releaseBatchDetailSource, /身份冲突过滤/)
  assert.match(releaseBatchDetailSource, /过滤原因/)
  assert.match(releaseBatchDetailSource, /过滤 \{\{ formatNumber\(progress\.bypassed_rows\) \}\}/)
  assert.doesNotMatch(releaseBatchDetailSource, /本次同步暂时绕过了问题数据|部分同步/)
  assert.doesNotMatch(releaseBatchDetailSource, /绕过原因|· 绕过 \{\{ formatNumber/)
  assert.match(releaseBatchDetailSource, /dataQualityBypass/)
  assert.match(releaseBatchDetailSource, /hasQualityFailureDetails/)
  assert.match(releaseBatchDetailSource, /发布质量问题/)
  assert.match(releaseBatchDetailSource, /qualityFindingSummary/)
  assert.match(releaseBatchDetailSource, /data-quality-bypass-table/)
  assert.match(releaseBatchDetailSource, /relationshipQualityRecords/)
  assert.match(releaseBatchDetailSource, /relationship-quality-table/)
  assert.match(releaseBatchDetailSource, /endpoint_id_failure_count/)
  assert.match(releaseBatchDetailSource, /未参与本次同步/)
  assert.match(releaseBatchDetailSource, /来源记录/)
  assert.match(releaseBatchDetailSource, /标识\/端点/)
  assert.match(releaseBatchDetailSource, /关系数据检查/)
  assert.match(releaseBatchDetailSource, /允许缺失/)
  assert.match(releaseBatchDetailSource, /已检查记录/)
  assert.match(releaseBatchDetailSource, /关联信息缺失/)
  assert.match(releaseBatchDetailSource, /未找到对应对象/)
  assert.match(releaseBatchDetailSource, /无法生成关联/)
  assert.match(releaseBatchDetailSource, /已建立关联/)
  assert.match(releaseBatchDetailSource, /headerCell/)
  assert.match(releaseBatchDetailSource, /a-tooltip/)
  assert.doesNotMatch(releaseBatchDetailSource, /关系写入预检/)
  assert.doesNotMatch(releaseBatchDetailSource, /驱动行/)
  assert.doesNotMatch(releaseBatchDetailSource, /空连接/)
  assert.doesNotMatch(releaseBatchDetailSource, /端点失败/)
  // 已移除 /源行 {{ formatNumber(progress.source_rows) }} · 写入/：该进度行已不存在，现为「实时写入进度」面板（另见本文件 release detail 进度用例）
})

test('ONN preflight renders every issue in a filterable side panel without internal ids', () => {
  assert.match(onnOneClickSyncModalSource, /:width="modalWidth"/)
  assert.match(onnOneClickSyncModalSource, /class="onn-sync-review-panel"/)
  // 已移除 /v-model:value="qualityFilter"/：面板未提供该筛选器（现为勾选式跳过交互）
  // 已移除 /:options="qualityFilterOptions"/：同上，无该筛选选项源
  // 已移除 /filteredQualityItems/：同上，无该筛选结果集合
  assert.match(syncIssueTextSource, /function issueTitle/)
  assert.match(syncIssueTextSource, /function issueContextLines/)
  // 已移除 /class="onn-sync-review-context"/：上下文改由 utils/syncIssueText.js 的 issueContextLines 生成
  assert.match(syncIssueTextSource, /details\?\.context_lines/)
  assert.match(syncIssueTextSource, /missing_used_knowledge_references:\s*'知识引用待补充'/)
  assert.match(syncIssueTextSource, /audit_relationship_overuse:\s*'审计关系需要复核'/)
  assert.match(syncIssueTextSource, /multi_source_id_mapping_needs_review:\s*'多来源 ID 口径需要复核'/)
  assert.match(syncIssueTextSource, /relationship_materialization_data_warning:\s*'关系数据无法完整连接'/)
  assert.match(syncIssueTextSource, /evidence_analysis_risks:\s*'建模阶段风险记录'/)
  assert.match(syncIssueTextSource, /mapping_source_field_all_null:\s*'源字段没有可同步数据'/)
  assert.match(syncIssueTextSource, /remote_obsolete_relationships:\s*'将清理旧关系类型'/)
  assert.match(syncIssueTextSource, /function isInternalNumericTarget/)
  // 已移除 /class="onn-sync-review-empty"/：面板无该空态元素
  // 已移除 /当前筛选下没有检查项/：同上，无该空态文案
  assert.doesNotMatch(onnOneClickSyncModalSource, /preflightWarnings\.slice\(0,\s*8\)/)
  assert.doesNotMatch(onnOneClickSyncModalSource, /preflightBlockers\.slice\(0,\s*8\)/)
  assert.doesNotMatch(onnOneClickSyncModalSource, /可在质量报告和同步结果中查看/)
})

test('sync-home blocker alert opens the existing structured preflight review without starting a sync', () => {
  assert.match(pluginHomeSource, /@click="openRuntimeContextBlockerDetails"/)
  assert.match(pluginHomeSource, /const runtimeContextBlockerDetailsOpen = ref\(false\)/)
  assert.match(pluginHomeSource, /const runtimeContextPreflight = computed\(/)
  assert.match(pluginHomeSource, /function openRuntimeContextBlockerDetails\(\)\s*\{[\s\S]*?runtimeContextBlockerDetailsOpen\.value = true/)
  assert.match(pluginHomeSource, /<OnnOneClickSyncModal[\s\S]*?:review-only="true"[\s\S]*?:preflight-blockers="runtimeContextPreflight\.blockers"[\s\S]*?:next-required-actions="runtimeContextPreflight\.nextRequiredActions"/)
  assert.match(onnOneClickSyncModalSource, /reviewOnly: \{ type: Boolean, default: false \}/)
  assert.match(onnOneClickSyncModalSource, /v-if="!reviewOnly"/)
  assert.match(onnOneClickSyncModalSource, /!props\.reviewOnly/)
  assert.match(onnOneClickSyncModalSource, /is-read-only-review/)
})

test('ONN one-click duplicate submission resumes the active namespace run', () => {
  const startFunction = pluginHomeSource.match(
    /async function startOnnSyncAction\(action = \{\}, namespaceId\)[\s\S]*?\n}\n\nfunction stopOnnSyncPolling/,
  )?.[0] || ''

  assert.match(startFunction, /err\?\.apiDetail\?\.code === 'onn_sync_run_already_active'/)
  assert.match(startFunction, /applicationStore\.fetchOnnSyncRunProgress\(currentProjectId\.value, activeRunId\)/)
  assert.match(startFunction, /startOnnSyncPolling\(activeRunId, messageKey\)/)
  assert.match(startFunction, /已切换到该运行进度/)
})

test('ONN home one-click opens the shared selector while child steps keep direct execution', () => {
  const handler = pluginHomeSource.match(
    /function handleSyncAction\(action = \{}\)[\s\S]*?\n}\n\nasync function handleOnnSyncAction/,
  )?.[0] || ''

  assert.match(
    handler,
    /if \(type === 'onn-sync-run'\)[\s\S]*?openOnnOneClickSync\(\)[\s\S]*?return/,
  )
  assert.match(
    handler,
    /if \(type === 'onn-sync-step'\)[\s\S]*?handleOnnSyncAction\(action\)[\s\S]*?return/,
  )
  assert.doesNotMatch(handler, /type === 'onn-sync-run' \|\| type === 'onn-sync-step'/)
})

test('sync canvas does not invent static targets or fake source metrics', () => {
  assert.doesNotMatch(syncPanelSource, /fallbackSources/)
  assert.doesNotMatch(syncPanelSource, /MySQLCRMDemo|CRM演示数据集|订单接口采样/)
  assert.doesNotMatch(syncPanelSource, /return normalized\.length \? mergeTargets\(normalized, fallback\) : fallback/)
  assert.doesNotMatch(syncPanelSource, /\|\|\s*170/)
})

test('top-level sync targets expose ONN and registered relational targets', () => {
  assert.match(pluginHomeSource, /key:\s*'onn'/)
  assert.doesNotMatch(pluginHomeSource, /key:\s*'wen-shu'/)
  assert.match(pluginHomeSource, /key:\s*'mysql'/)
  assert.match(pluginHomeSource, /key:\s*'postgresql'/)
  assert.doesNotMatch(pluginHomeSource, /key:\s*'dameng'/)
  assert.match(pluginHomeSource, /backendTargetType:\s*'mysql'/)
  assert.match(pluginHomeSource, /backendTargetType:\s*'postgresql'/)
  assert.doesNotMatch(pluginHomeSource, /backendTargetType:\s*'dameng'/)
  assert.match(pluginHomeSource, /target_type:\s*'smart_qa'/)
  // 问数目标固定以 primary_smart_qa 为 key；项目已有该目标时沿用其 key（见复用逻辑）。
  assert.match(pluginHomeSource, /target_key: existing\?\.target_key \|\| 'primary_smart_qa'/)
})

test('ONN target configuration also saves its bound smart qa connection', () => {
  assert.match(pluginHomeSource, /import SmartQaJsonRuleSync from '\.\/application\/SmartQaJsonRuleSync\.vue'/)
  assert.match(pluginHomeSource, /import SmartQaSemanticSync from '\.\/application\/SmartQaSemanticSync\.vue'/)
  // 小节标题口径（2026-10-16 用户拍板）：叫「问数系统信息」，不叫「连接」；ONN 那节也不再带 M3。
  assert.match(pluginHomeSource, /问数系统信息/)
  assert.match(pluginHomeSource, /ONN 信息/)
  assert.doesNotMatch(pluginHomeSource, /ONN \/ M3 连接/)
  assert.match(pluginHomeSource, /syncTargetInstallForm\.smartqaHost/)
  assert.match(pluginHomeSource, /syncTargetInstallForm\.smartqaBackendUrl/)
  assert.match(pluginHomeSource, /syncTargetInstallForm\.smartqaAccessMode/)
  // 2026-10-16 用户拍板：业务访问方式不再让用户三选一，统一走 auto（填了后端地址先直连、失败回退代理）。
  assert.doesNotMatch(pluginHomeSource, /smartqaAccessModeOptions/)
  assert.doesNotMatch(pluginHomeSource, /label="业务访问方式"/)
  assert.doesNotMatch(pluginHomeSource, /<a-segmented/)
  assert.match(pluginHomeSource, /business_access_mode:\s*'auto'/)
  assert.match(pluginHomeSource, /smartqaAccessMode\s*=\s*'auto'/)
  assert.match(pluginHomeSource, /\.field-span-12\s*\{[^}]*grid-column:\s*1\s*\/\s*-1/s)
  assert.match(pluginHomeSource, /label="问数后端地址（选填）"/)
  assert.match(pluginHomeSource, /backend_url:\s*syncTargetInstallForm\.smartqaBackendUrl/)
  assert.match(pluginHomeSource, /smartqaConfig\.backend_url/)
  assert.doesNotMatch(pluginHomeSource, /smartqaConfig\.backend_url\s*\|\|\s*smartqaConfig\.business_backend_url/)
  assert.doesNotMatch(pluginHomeSource, /业务接口由系统自动探测/)
  assert.doesNotMatch(pluginHomeSource, /syncTargetInstallForm\.smartqaPostId/)
  assert.match(pluginHomeSource, /smartqaConfigExtras/)
  assert.match(pluginHomeSource, /\.\.\.syncTargetInstallForm\.smartqaConfigExtras/)
  assert.match(pluginHomeSource, /syncTargetInstallForm\.smartqaUsername/)
  assert.match(pluginHomeSource, /editingSmartqaTargetId/)
  assert.match(pluginHomeSource, /buildSmartqaTargetPayload/)
  assert.match(pluginHomeSource, /findOnnSmartqaTarget/)
  assert.match(pluginHomeSource, /applicationStore\.testTarget\(currentProjectId\.value,\s*savedTarget\.id\)/)
  assert.match(pluginHomeSource, /问数系统连接测试通过/)
  assert.match(pluginHomeSource, /const connectionTestMessageKey = 'sync-target-connection-test'/)
  assert.match(pluginHomeSource, /message\.loading\(\{\s*content:\s*getTargetConnectionTestingText\(\)/)
  assert.match(pluginHomeSource, /function assertTargetTestSuccess/)
  assert.match(pluginHomeSource, /问数系统地址或登录账户未填完整，本次只测了目标系统/)
  assert.match(pluginHomeSource, /rawType\.includes\('wen-shu'\)/)
  assert.match(pluginHomeSource, /ensureActiveCapability\(tab\.key,\s*true\)/)
  assert.match(pluginHomeSource, /onn:\s*\[[\s\S]*key:\s*'jsonrule_sync'[\s\S]*label:\s*'ontomap 同步'[\s\S]*component:\s*SmartQaJsonRuleSync/)
  assert.match(pluginHomeSource, /onn:\s*\[[\s\S]*key:\s*'terminology_sync'[\s\S]*label:\s*'业务术语'[\s\S]*component:\s*SmartQaSemanticSync/)
  assert.match(pluginHomeSource, /onn:\s*\[[\s\S]*key:\s*'knowledge_sync'[\s\S]*label:\s*'业务知识'[\s\S]*component:\s*SmartQaSemanticSync/)
  assert.doesNotMatch(metadataManagementSource, /同步 ontomap/)
  assert.doesNotMatch(metadataManagementSource, /ontology-sync\/jsonrule\/run/)
  assert.doesNotMatch(metadataManagementSource, /ontology-sync\/jsonrule\/preview/)
})

test('adding a second target reuses the project smart qa target instead of recreating it', () => {
  // 真机 BUG：项目已有 primary_smart_qa 后再添加目标，保存会再 POST 一次 create，
  // 撞 (project_id, target_key) 唯一键 → 400「目标 key 已存在」，且此时新目标其实已建好。
  const reusableBlock = pluginHomeSource.match(/function findReusableSmartqaTarget[\s\S]*?\n}/)?.[0] || ''
  assert.match(reusableBlock, /target_key \|\| ''\)\.trim\(\)\.toLowerCase\(\) === 'primary_smart_qa'/)
  assert.match(pluginHomeSource, /const existingSmartqa = findReusableSmartqaTarget\(\)/)
  assert.match(pluginHomeSource, /editingSmartqaTargetId\.value = existingSmartqa\?\.id \|\| null/)
  assert.match(pluginHomeSource, /if \(existingSmartqa\) applySmartqaTargetToInstallForm\(existingSmartqa\)/)
  const submitBlock = pluginHomeSource.match(/async function handleSyncTargetInstallSubmit[\s\S]*?\n}/)?.[0] || ''
  assert.match(submitBlock, /: findReusableSmartqaTarget\(\)/)
  assert.match(submitBlock, /await applicationStore\.updateTarget\(currentProjectId\.value, existingSmartqa\.id, buildSmartqaTargetPayload\(existingSmartqa\)\)/)
  assert.match(submitBlock, /await applicationStore\.createTarget\(currentProjectId\.value, buildSmartqaTargetPayload\(\)\)/)
  assert.match(pluginHomeSource, /target_key: existing\?\.target_key \|\| 'primary_smart_qa'/)
})

test('target connection test works before saving and covers the bound smart qa connection', () => {
  // 用户口径（2026-09-23）：新增目标也要能先「测试连接」，不能保存完才能测；
  // 且测试只要求目标自身的连接字段（问数区块没填也能先测目标本身）。
  const testButton = pluginHomeSource.match(/<a-button\s*\n\s*:loading="testingTargetConnection"[\s\S]{0,200}?<\/a-button>/)?.[0] || ''
  assert.match(testButton, /测试连接/)
  assert.doesNotMatch(testButton, /v-if=/)
  assert.match(pluginHomeSource, /function validateTargetConnectionFields\(\)/)
  assert.match(pluginHomeSource, /if \(!validateTargetConnectionFields\(\)\) return\b/)
  // 保存路径仍要求问数区块填完整
  assert.match(pluginHomeSource, /if \(!validateTargetConnectionFields\(\)\) return false/)
  assert.match(pluginHomeSource, /请填写问数系统地址和登录账户/)
  // 数据库目标也要连问数一起测（不再只在 ONN 分支里测）
  assert.match(pluginHomeSource, /function canTestSmartqaConnection\(\)/)
  assert.match(pluginHomeSource, /const smartqaTestable = canTestSmartqaConnection\(\)/)
  assert.doesNotMatch(pluginHomeSource, /if \(syncTargetInstallForm\.targetType === 'onn'\) \{\n\s*const smartqaPayload/)
  // 口令留空的提示与「沿用已保存密钥」说明要有落点
  assert.match(pluginHomeSource, /credentials_note/)
})

test('ONN target detection prioritizes explicit M3 target type before smart qa name text', () => {
  const targetDetectionBlock = pluginHomeSource.match(/function isOnnM3Target[\s\S]*?function findOnnM3Target/)?.[0] || ''
  assert.match(targetDetectionBlock, /const targetType = String\(target\.target_type \|\| ''\)\.toLowerCase\(\)/)
  assert.match(targetDetectionBlock, /const explicitM3Target = targetType === 'm3'/)
  assert.match(targetDetectionBlock, /if \(explicitM3Target\) return true/)
  assert.doesNotMatch(targetDetectionBlock, /if \(isOnnSmartqaTarget\(target\)\) return false\s*\n\s*return targetType === 'm3'/)
})

test('smart qa detection keys on target identity, not the 问数 word in database target names', () => {
  const smartqaDetection = pluginHomeSource.match(/function isOnnSmartqaTarget[\s\S]*?\n}/)?.[0] || ''
  assert.match(smartqaDetection, /const targetKey = String\(target\.target_key \|\| ''\)\.trim\(\)\.toLowerCase\(\)/)
  assert.match(smartqaDetection, /const targetType = String\(target\.target_type \|\| ''\)\.trim\(\)\.toLowerCase\(\)/)
  assert.match(smartqaDetection, /targetType === 'smart_qa'/)
  assert.match(smartqaDetection, /targetKey === 'primary_smart_qa'/)
  assert.match(smartqaDetection, /if \(targetType \|\| targetKey\) return false/)
  assert.doesNotMatch(smartqaDetection, /haystack\.includes\('问数'\)/)
})

test('target sync policy panel surfaces the project baseline and narrowing violations', () => {
  assert.match(pluginHomeSource, /loadProjectSyncPolicy/)
  assert.match(pluginHomeSource, /\/v1\/projects\/\$\{projectId\}\/sync-execution-policy/)
  assert.match(pluginHomeSource, /projectSyncPolicyBaseline/)
  assert.match(pluginHomeSource, /targetPolicyViolations/)
  assert.match(pluginHomeSource, /project_policy: \{ \.\.\.projectSyncPolicy\.value \}/)
  assert.match(pluginHomeSource, /项目级策略基线/)
  assert.match(pluginHomeSource, /正在编辑目标系统「/)
  assert.match(pluginHomeSource, /覆盖后只能比项目策略更严格/)
  assert.match(pluginHomeSource, /当前配置与项目级策略冲突，保存将被拒绝/)
})

test('target install modal picks the target type from cards stacked in the left column', () => {
  assert.match(pluginHomeSource, /width="960px"/)
  assert.match(pluginHomeSource, /sync-target-install-layout--tabs/)
  assert.match(pluginHomeSource, /class="sync-target-install-aside"/)
  assert.match(pluginHomeSource, /class="sync-target-install-main"/)
  // 左右分栏：左栏竖排三张目标类型卡片（替代原来的下拉框），卡片不放到弹框顶部。
  assert.match(pluginHomeSource, /sync-target-type-cards/)
  assert.match(pluginHomeSource, /v-for="option in syncTargetInstallTypeCards"/)
  assert.match(pluginHomeSource, /class="sync-target-type-card"/)
  assert.match(pluginHomeSource, /@click="selectSyncTargetType\(option\.key\)"/)
  assert.match(pluginHomeSource, /const syncTargetInstallTypeCards = computed/)
  assert.match(pluginHomeSource, /function selectSyncTargetType\(targetKey\)/)
  assert.doesNotMatch(pluginHomeSource, /syncTargetInstallTypeOptions/)
  assert.doesNotMatch(pluginHomeSource, /sync-target-definition-panel/)
  // 卡片容器单列（竖排）+ 布局恢复两列
  assert.match(pluginHomeSource, /\.sync-target-type-cards\s*\{[\s\S]*?grid-template-columns:\s*1fr;/)
  assert.match(pluginHomeSource, /\.sync-target-install-layout--tabs\s*\{\s*grid-template-columns:\s*minmax\(220px,\s*260px\)\s*minmax\(0,\s*1fr\)/)
  assert.match(pluginHomeSource, /sync-policy-column-grid/)
  assert.match(pluginHomeSource, /同步策略[\s\S]*?覆盖式配置：未覆盖的字段自动跟随项目策略/)
  assert.doesNotMatch(pluginHomeSource, /targetAdvancedKeys/)
  assert.doesNotMatch(pluginHomeSource, /a-collapse-panel[\s\S]*?header="同步策略"/)
})

test('target sync policy follows the project baseline unless explicitly overridden', () => {
  assert.match(pluginHomeSource, /sync-policy-follow-hint/)
  assert.match(pluginHomeSource, /const syncOverrides = ref\(new Set\(\)\)/)
  assert.match(pluginHomeSource, /function policySelectValue/)
  assert.match(pluginHomeSource, /function policySelectOptions/)
  assert.match(pluginHomeSource, /function onPolicySelectChange/)
  assert.match(pluginHomeSource, /function toggleNumberOverride/)
  assert.match(pluginHomeSource, /function applyBaselineToFollowFields/)
  assert.match(pluginHomeSource, /function rebuildSyncOverridesFromForm/)
  assert.match(pluginHomeSource, /__follow__/)
  assert.match(pluginHomeSource, /跟随项目（当前：/)
  assert.match(pluginHomeSource, /幂等键策略必须与项目策略一致，不能单独修改/)
})

test('smart qa semantic page is a bidirectional diff and sync workspace', () => {
  assert.match(smartQaSemanticSyncSource, /smartqa\/diff/)
  assert.match(smartQaSemanticSyncSource, /sync-from-smartqa/)
  assert.match(smartQaSemanticSyncSource, /publish-to-smartqa/)
  assert.match(smartQaSemanticSyncSource, /delete_remote:\s*true/)
  assert.match(smartQaSemanticSyncSource, /const externalId = row\.remote\?\.external_id \|\| row\.local\?\.external_id/)
  assert.match(smartQaSemanticSyncSource, /external_id:\s*externalId/)
  assert.doesNotMatch(smartQaSemanticSyncSource, /if \(!projectId \|\| !row\.asset_id\) return/)
  assert.match(smartQaSemanticSyncSource, /asset_type:\s*props\.assetType/)
  assert.match(smartQaSemanticSyncSource, /stateFilterOptions/)
  assert.match(smartQaSemanticSyncSource, /filteredRows/)
  assert.match(smartQaSemanticSyncSource, /row\.sync_state === 'remote_only'/)
  assert.match(smartQaSemanticSyncSource, /远端 ID/)
  assert.match(smartQaSemanticSyncSource, /本系统/)
  assert.match(smartQaSemanticSyncSource, /问数系统/)
  assert.match(smartQaSemanticSyncSource, /从问数系统更新/)
  assert.match(smartQaSemanticSyncSource, /发布到问数/)
  assert.match(smartQaSemanticSyncSource, /删除问数端/)
  assert.match(smartQaSemanticSyncSource, /unbound_remote_match/)
  assert.match(smartQaSemanticSyncSource, /semanticSummaryItems/)
  assert.match(smartQaSemanticSyncSource, /绑定并更新/)
  assert.match(smartQaSemanticSyncSource, /identity_conflict/)
  assert.match(smartQaSemanticSyncSource, /ambiguous_name/)
  assert.match(smartQaSemanticSyncSource, /ID 精确匹配/)
  assert.match(smartQaSemanticSyncSource, /名称兼容匹配/)
  assert.match(smartQaSemanticSyncSource, /candidate_ids/)
  assert.match(smartQaSemanticSyncSource, /completed_with_conflicts/)
  assert.match(smartQaSemanticSyncSource, /conflict_count/)
  assert.match(smartQaSemanticSyncSource, /ignoredDiffFields/)
  assert.match(smartQaSemanticSyncSource, /visible_diffs/)
  assert.match(smartQaSemanticSyncSource, /smartqa-semantic-summary article/)
  assert.doesNotMatch(smartQaSemanticSyncSource, /grid-template-columns:\s*repeat\(5/)
  assert.doesNotMatch(smartQaSemanticSyncSource, /\['status', '状态'\]/)
  assert.doesNotMatch(smartQaSemanticSyncSource, /if \(value === 1\) return '启用'/)
  assert.doesNotMatch(smartQaSemanticSyncSource, /if \(value === 0\) return '停用'/)
  assert.doesNotMatch(smartQaSemanticSyncSource, /v-if="row\.diffs\?\.length"/)
  assert.doesNotMatch(smartQaSemanticSyncSource, /<pre class="smartqa-semantic-result">/)
})

test('ontomap sync lets users choose namespace and passes namespace id to preview and run', () => {
  assert.match(smartQaJsonRuleSyncSource, /selectedNamespaceId\s*=\s*ref/)
  assert.match(smartQaJsonRuleSyncSource, /fetchNamespaces/)
  assert.match(smartQaJsonRuleSyncSource, /v-model:value="selectedNamespaceId"/)
  assert.match(smartQaJsonRuleSyncSource, /<a-select-option/)
  assert.match(smartQaJsonRuleSyncSource, /function buildJsonRuleRequestParams/)
  assert.match(smartQaJsonRuleSyncSource, /namespace_id:\s*selectedNamespaceId\.value/)
  assert.match(smartQaJsonRuleSyncSource, /@change="loadPreview"/)
  assert.match(smartQaJsonRuleSyncSource, /data_permission_report/)
  assert.match(smartQaJsonRuleSyncSource, /新增授权/)
  assert.match(smartQaJsonRuleSyncSource, /更新授权/)
  assert.match(smartQaJsonRuleSyncSource, /无需变更/)
  assert.match(smartQaJsonRuleSyncSource, /授权失败/)
  assert.doesNotMatch(smartQaJsonRuleSyncSource, /<span>命名空间<\/span>\s*<strong>\{\{ preview\.namespace/)
})

test('ontomap preview can copy the complete rule content', () => {
  assert.match(smartQaJsonRuleSyncSource, /CopyOutlined/)
  assert.match(smartQaJsonRuleSyncSource, /复制全部 ontomap/)
  assert.match(smartQaJsonRuleSyncSource, /:disabled="!jsonruleContent"/)
  assert.match(smartQaJsonRuleSyncSource, /@click="copyJsonRule"/)
  assert.match(smartQaJsonRuleSyncSource, /navigator\.clipboard\.writeText\(jsonruleContent\.value\)/)
  assert.match(smartQaJsonRuleSyncSource, /document\.execCommand\('copy'\)/)
})

test('ontomap sync displays the verified SmartQA readback result', () => {
  assert.match(smartQaJsonRuleSyncSource, /readback_report/)
  assert.match(smartQaJsonRuleSyncSource, /问数端回读校验通过/)
  assert.match(smartQaJsonRuleSyncSource, /已核对.*个对象.*个属性.*个关系/)
})

test('release detail surfaces executed AI structuring status', () => {
  assert.match(releaseBatchDetailSource, /const aiStructuringSummary = computed/)
  assert.match(releaseBatchDetailSource, /detail\.value\?\.ai_structuring_summary/)
  assert.match(releaseBatchDetailSource, /summary\.max_concurrency/)
  assert.match(releaseBatchDetailSource, /summary\.chunk_count/)
  assert.doesNotMatch(releaseBatchDetailSource, /调用次数/)
  assert.doesNotMatch(releaseBatchDetailSource, /兜底行数/)
  assert.doesNotMatch(releaseBatchDetailSource, /预计成本/)
  assert.match(releaseBatchDetailSource, /completed_with_row_failures:\s*'完成，有行失败'/)
})

test('ontomap release detail uses rule-specific metrics without a stage strip', () => {
  assert.match(releaseBatchDetailSource, /const effectiveBatchKind = computed/)
  assert.match(releaseBatchDetailSource, /const isJsonRuleRelease = computed/)
  assert.match(releaseBatchDetailSource, /effectiveBatchKind\.value === 'jsonrule_release'/)
  assert.match(releaseBatchDetailSource, /const permissionCounts = computed/)
  assert.match(releaseBatchDetailSource, /发布 ontomap，并自动补齐管理员岗位的数据权限/)
  assert.match(releaseBatchDetailSource, /v-if="!isJsonRuleRelease"/)
  assert.match(releaseBatchDetailSource, /v-if="isStructureRelease"/)
  assert.doesNotMatch(releaseBatchDetailSource, /isStructureRelease \|\| isJsonRuleRelease/)
  assert.doesNotMatch(releaseBatchDetailSource, /releaseStageDefinitions/)
})

test('namespace clear dialog renders clear preview metrics and empty-state fallback', () => {
  assert.match(namespaceManagementSource, /clear-preview/)
  assert.match(namespaceManagementSource, /clear-data/)
  assert.match(namespaceManagementSource, /formatPreviewMetric\(clearPreview\.class_count\)/)
  assert.match(namespaceManagementSource, /formatPreviewMetric\(clearPreview\.edge_type_count \?\? clearPreview\.relation_type_count\)/)
  assert.match(namespaceManagementSource, /formatPreviewMetric\(clearPreview\.total_data_rows\)/)
  assert.match(namespaceManagementSource, /当前命名空间没有查询到可清空的类、关系类型或数据行/)
})

test('ontology sync page uses the compact ONN module layout without redundant notice strips', () => {
  assert.match(metadataManagementSource, /class="ontology-sync-page"/)
  assert.match(metadataManagementSource, /class="ontology-sync-header"/)
  assert.match(metadataManagementSource, /class="ontology-sync-summary"/)
  assert.match(metadataManagementSource, /class="ontology-sync-namespace-compact"/)
  assert.match(metadataManagementSource, /class="ontology-sync-metrics-compact"/)
  assert.match(metadataManagementSource, /class="ontology-sync-metric-chip"/)
  assert.match(metadataManagementSource, /class="ontology-sync-card"/)
  assert.match(metadataManagementSource, /class="ontology-sync-namespace-select"/)
  assert.match(metadataManagementSource, /class="ontology-sync-actions"/)
  assert.doesNotMatch(metadataManagementSource, /grid-template-columns:repeat\(5/)
  assert.doesNotMatch(metadataManagementSource, /class="diff-bar"/)
  assert.doesNotMatch(metadataManagementSource, /class="remote-summary-bar"/)
  assert.doesNotMatch(metadataManagementSource, />\s*更多\s*</)
  assert.doesNotMatch(metadataManagementSource, /请预览 M3 MQL 后同步结构/)
})

test('ontology structure sync uses the tracked ONN run instead of the removed blocking endpoint', () => {
  assert.match(metadataManagementSource, /url:\s*'\/v1\/application\/onn-sync-runs'/)
  assert.match(metadataManagementSource, /steps:\s*\['ontology'\]/)
  assert.match(metadataManagementSource, /\/v1\/application\/onn-sync-runs\/\$\{runId\}\/progress/)
  assert.match(metadataManagementSource, /离开当前页面不会中断任务/)
  assert.doesNotMatch(metadataManagementSource, /ontology-sync\/run/)
  assert.doesNotMatch(apiSource, /runOntologySync/)
  assert.doesNotMatch(storeSource, /pushOntologySync/)
})

test('sync canvas reads real datasource overview from plugin context shapes', () => {
  assert.match(syncPanelSource, /const datasourceOverview = props\.summary\?\.datasource_sync_overview \|\| \{\}/)
  assert.match(syncPanelSource, /datasourceOverview\.sources/)
  assert.match(syncPanelSource, /datasourceOverview\.items/)
  assert.match(syncPanelSource, /datasourceOverview\.datasources/)
  assert.match(syncPanelSource, /const fallbackRows = buildFallbackDatasourceRows\(props\.summary \|\| \{\}\)/)
  assert.match(syncPanelSource, /rows\.length \? rows : fallbackRows/)
  assert.match(syncPanelSource, /total_table_count/)
  assert.match(syncPanelSource, /expected_sync_row_count/)
})

test('store uses one backend-owned runtime context request and exposes upstream errors', () => {
  assert.match(storeSource, /const res = await api\.application\.getOverview\(projectId, params\)/)
  assert.match(storeSource, /runtimeContextError\.value = overview\.value\?\.plugin_context\?\.error \|\| null/)
  assert.match(storeSource, /runtimeContextErrorMessage = computed/)
  assert.doesNotMatch(storeSource, /syncHostRuntimeContext/)
  assert.doesNotMatch(storeSource, /AbortSignal\.timeout/)
  assert.doesNotMatch(storeSource, /HOST_CONTEXT_TIMEOUT_MS/)
  assert.match(pluginHomeSource, /v-if="applicationStore\.runtimeContextErrorMessage"/)
  assert.match(requestSource, /function formatApiErrorDetail/)
  assert.match(requestSource, /payload\.blocker_summary\?\.user_message/)
  assert.match(requestSource, /compactMessage/)
  assert.match(requestSource, /payload\.blockers/)
  assert.match(requestSource, /error\.apiDetail = error\.response\?\.data\?\.detail \|\| null/)
  assert.match(requestSource, /error\.code === 'ECONNABORTED'/)
  assert.match(requestSource, /请求处理超时，服务器可能仍在执行/)
  assert.match(requestSource, /if \(!config\.silentError\) \{\s*console\.error\('响应错误:', error\)/)
  assert.match(apiSource, /createOnnSyncRun:[\s\S]*?silentError: true/)
  assert.match(apiSource, /manualExportGenerate:[\s\S]*?silentError: true[\s\S]*?timeout: EXECUTION_REQUEST_TIMEOUT_MS/)
  assert.match(apiSource, /const EXECUTION_REQUEST_TIMEOUT_MS = 345000/)
  for (const method of [
    'preflightOnnSyncRun',
    'createOnnSyncRun',
    'runReleaseBatch',
    'retryReleaseBatch',
    'createJsonRuleReleaseBatch',
    'manualExportGenerate',
  ]) {
    assert.match(apiSource, new RegExp(`${method}:[\\s\\S]*?timeout: EXECUTION_REQUEST_TIMEOUT_MS`))
  }
  assert.match(manualExportSource, /api\.application\.manualExportGenerate\(projectId/)
  assert.match(apiSource, /cancelManualExport:[\s\S]*?manual-export\/\$\{recordId\}\/cancel/)
  assert.match(manualExportSource, /api\.application\.getManualExportHistory\(projectId\)/)
  assert.match(manualExportSource, /api\.application\.cancelManualExport\(projectId, recordId\)/)
  assert.match(manualExportSource, /manual-export\/\$\{recordId\}\/download\/\$\{fileKey\}\?project_id=\$\{projectId\}/)
  assert.match(manualExportSource, /manual-export\/\$\{record\.id\}\/archive\?project_id=\$\{projectId\}/)
  assert.match(manualExportSource, /function downloadArchive\(record\)/)
  assert.match(manualExportSource, /fetch\(url,\s*\{\s*method:\s*'HEAD'/)
  assert.match(manualExportSource, /const archiveDownloadNotice = ref\(null\)/)
  assert.match(manualExportSource, /phase:\s*'preparing'/)
  assert.match(manualExportSource, /await nextTick\(\)/)
  assert.match(manualExportSource, /正在准备打包文件，请稍候/)
  assert.match(manualExportSource, /正在启动浏览器下载/)
  assert.match(manualExportSource, /归档已准备，下载已开始/)
  assert.doesNotMatch(manualExportSource, /function downloadAllFiles\(record\)/)
  assert.doesNotMatch(manualExportSource, /artifacts\.forEach\(/)
  assert.match(manualExportSource, /归档已准备，下载已开始/)
  assert.match(manualExportSource, /e\?\.apiDetail/)
  assert.match(manualExportSource, /MQL 导出未生成/)
  assert.doesNotMatch(manualExportSource, /allow_partial_data_sync/)
  assert.match(manualExportSource, /identity_conflict_policy:\s*excludeIdentityConflicts\.value/)
  assert.match(manualExportSource, /仅过滤身份冲突对象及关联关系，保留原始数据/)
  assert.match(manualExportSource, /quality_filter/)
  assert.match(manualExportSource, /m3_object_data_mql:\s*'对象数据 INSERT'/)
  assert.match(manualExportSource, /m3_relation_data_mql:\s*'关系数据 INSERT'/)
  assert.match(manualExportSource, /fileLabelMap\[f\.type\]/)
  assert.doesNotMatch(apiSource, /confirmManualExport/)
  assert.doesNotMatch(manualExportSource, /awaiting_confirmation/)
  assert.doesNotMatch(manualExportSource, /partialSync/)
  assert.doesNotMatch(manualExportSource, /确认部分数据导出/)
  assert.doesNotMatch(manualExportSource, /url:\s*'\/v1\/application\/manual-export\/generate'/)
  assert.match(storeSource, /async function createOnnSyncRun[\s\S]*?runtimeContextError\.value = null/)
  assert.doesNotMatch(storeSource, /api\.application\.upsertPluginContext/)
  assert.doesNotMatch(apiSource, /\/v1\/plugin\/context/)
})

test('target quick actions render as compact icon buttons below the node', () => {
  assert.match(syncPanelSource, /\{\s*'has-actions':\s*data\.actions\?\.length\s*\}/)
  assert.match(syncPanelSource, /class="sync-flow-node-action-button"/)
  assert.match(syncPanelSource, /v-for="action in data\.actions"/)
  assert.match(syncPanelSource, /:aria-label="action\.label"/)
  assert.match(syncPanelSource, /<component[\s\S]*:is="actionIconComponent\(action\)"/)
  assert.match(syncPanelSource, /class="sync-flow-node-action-tip"/)
  assert.doesNotMatch(syncPanelSource, /sync-flow-node-action-dots/)
  assert.doesNotMatch(syncPanelSource, /sync-flow-node-action-menu/)
  assert.doesNotMatch(syncPanelSource, /:title="action\.label"/)
  assert.doesNotMatch(syncPanelSource, />\s*···\s*<\/button>/)
  const actionsBody = cssRuleBody(syncPanelSource, '.sync-flow-node-actions')
  const buttonBody = cssRuleBody(syncPanelSource, '.sync-flow-node-action-button')
  const tipBody = cssRuleBody(syncPanelSource, '.sync-flow-node-action-tip')
  const hasActionsBody = cssRuleBody(syncPanelSource, '.sync-flow-node.has-actions')
  assert.match(hasActionsBody, /padding-bottom:\s*42px/)
  assert.match(actionsBody, /bottom:\s*7px/)
  assert.match(actionsBody, /border-radius:\s*999px/)
  assert.match(actionsBody, /opacity:\s*1/)
  assert.match(actionsBody, /pointer-events:\s*auto/)
  assert.match(buttonBody, /display:\s*inline-flex/)
  assert.match(buttonBody, /border-radius:\s*999px/)
  assert.match(tipBody, /position:\s*absolute/)
  assert.match(tipBody, /opacity:\s*0/)
})

test('target tab layout matches the pre-plugin sync workbench shell', () => {
  assert.match(pluginHomeSource, /class="sync-target-content-area"/)
  assert.match(pluginHomeSource, /syncActiveTargetCapabilityConfig/)
  assert.match(pluginHomeSource, /class="sync-target-capability-empty"/)
  assert.match(pluginHomeSource, /<component\s+:is="syncActiveTargetCapabilityConfig\.component"/)

  const contentBody = cssRuleBody(pluginHomeSource, '.sync-workbench-content')
  const pageBody = cssRuleBody(pluginHomeSource, '.sync-target-page')
  const shellBody = cssRuleBody(pluginHomeSource, '.sync-target-component-shell')
  const railTabsBody = cssRuleBody(pluginHomeSource, '.sync-target-rail-tabs button')

  assert.match(contentBody, /display:\s*flex/)
  assert.match(contentBody, /align-items:\s*stretch/)
  assert.match(pageBody, /grid-template-columns:\s*204px minmax\(0, 1fr\)/)
  assert.match(pageBody, /min-height:\s*100%/)
  assert.match(shellBody, /border:\s*1px solid #e2e8f0/)
  assert.match(shellBody, /border-radius:\s*8px/)
  assert.match(railTabsBody, /min-height:\s*38px/)
  assert.doesNotMatch(pluginHomeSource, /\.sync-target-component-shell\s+:deep\(\.application-layout\)\s*\{[\s\S]*?min-height:\s*calc\(100vh - 66px\)/)
})

test('target capability sidebar uses compact card header and quiet navigation rows', () => {
  const pageBody = cssRuleBody(pluginHomeSource, '.sync-target-page')
  const railBody = cssRuleBody(pluginHomeSource, '.sync-target-side-rail')
  const headerBody = cssRuleBody(pluginHomeSource, '.sync-target-rail-header')
  const headerButtonBody = cssRuleBody(pluginHomeSource, '.sync-target-rail-header button')
  const tabBody = cssRuleBody(pluginHomeSource, '.sync-target-rail-tabs button')
  const tabBeforeBody = cssRuleBody(pluginHomeSource, '.sync-target-rail-tabs button::before')
  const activeTabBody = cssRuleBody(pluginHomeSource, '.sync-target-rail-tabs button.active')

  assert.match(pageBody, /border-radius:\s*10px/)
  assert.match(railBody, /background:\s*linear-gradient\(180deg,\s*#ffffff 0%,\s*#f8fafc 100%\)/)
  assert.match(headerBody, /margin:\s*12px/)
  assert.match(headerBody, /border-radius:\s*10px/)
  assert.match(headerBody, /box-shadow:\s*0 10px 24px rgba\(15, 23, 42, 0\.04\)/)
  assert.match(headerButtonBody, /border-radius:\s*999px/)
  assert.match(tabBody, /display:\s*flex/)
  assert.match(tabBody, /min-height:\s*38px/)
  assert.match(tabBody, /border:\s*1px solid transparent/)
  assert.match(tabBeforeBody, /width:\s*6px/)
  assert.match(activeTabBody, /border-color:\s*#c7d2fe/)
  assert.match(pluginHomeSource, /\.sync-target-rail-tabs button:nth-child\(7\),[\s\S]*?margin-top:\s*8px;/)
})

test('ONN target capability order keeps namespace first as the M3 prerequisite', () => {
  const targetPages = pluginHomeSource.match(/const targetCapabilityPages = \{[\s\S]*?const targetDefaultCapability/)?.[0] || ''
  const onnBlock = targetPages.match(/onn:\s*\[[\s\S]*?\n\s*\],/)?.[0] || ''

  assert.match(onnBlock, /key:\s*'namespace'[\s\S]*key:\s*'batches'[\s\S]*key:\s*'ontology_publish'[\s\S]*key:\s*'jsonrule_sync'[\s\S]*key:\s*'terminology_sync'[\s\S]*key:\s*'knowledge_sync'[\s\S]*key:\s*'target_data'[\s\S]*key:\s*'mql_export'/)
  assert.doesNotMatch(onnBlock, /key:\s*'history'/)
  assert.match(pluginHomeSource, /onn:\s*'namespace'/)
  assert.match(pluginHomeSource, /\.sync-target-component-shell :deep\(\.sync-log-page\)/)
  assert.match(pluginHomeSource, /\.sync-target-component-shell :deep\(\.pv-page\)/)
  assert.match(pluginHomeSource, /\.sync-target-component-shell :deep\(\.ns-page\)/)
  assert.match(pluginHomeSource, /\.sync-target-component-shell :deep\(\.page\)/)
  assert.match(pluginHomeSource, /\.sync-target-component-shell :deep\(\.manual-export\)[\s\S]*padding:\s*18px/)
})

test('data sync frontend does not expose placeholder approval or fake data-service APIs', () => {
  const removedApiNames = [
    'getChanges',
    'getPendingChanges',
    'createChangeProposal',
    'confirmPendingChange',
    'rejectPendingChange',
    'getCdcEvents',
    'getDataPreview',
    'exportData',
    'getApiList',
    'getExportList',
    'getSubscriptionList',
    'getApplicationList',
    'getArtifactStatus',
    'getSchemaChangesAffectedClasses',
    'previewSyncSql',
    'confirmManualExport',
    'getManualExportRecord',
    'downloadManualExportFile',
  ]
  for (const name of removedApiNames) {
    assert.doesNotMatch(apiSource, new RegExp(`\\b${name}\\b`))
    assert.doesNotMatch(storeSource, new RegExp(`\\b${name}\\b`))
  }
  assert.doesNotMatch(pluginHomeSource, /ChangeManagement/)
  assert.doesNotMatch(releaseBatchesSource, /data_release_incremental/)
  assert.doesNotMatch(releaseBatchDetailSource, /data_release_incremental/)
  assert.doesNotMatch(releaseBatchesSource, /fetchChanges/)
  assert.doesNotMatch(releaseBatchDetailSource, /artifactStatus|loadArtifactStatus/)
})

test('data sync plugin does not connect to the host AI panel or expose AI runtime APIs', () => {
  assert.doesNotMatch(pluginHomeSource, /notifyHostCollapseAi/)
  assert.doesNotMatch(pluginHomeSource, /data-sync:collapse-ai/)
  assert.doesNotMatch(remotePluginPageSource, /data-sync:collapse-ai/)
  assert.doesNotMatch(remotePluginPageSource, /<WorkbenchRightPanel[\s\S]*empty-variant="sync"/)
  assert.doesNotMatch(apiSource, /export const aiRuntime/)
  assert.doesNotMatch(apiSource, /\/v1\/ai\/conversations/)
  assert.doesNotMatch(apiSource, /aiRuntime,/)
  assert.match(pluginHomeSource, /if \(capabilityKey\) \{\s*\n\s*switchTargetCapability\(String\(capabilityKey\)\)\s*\n\s*\} else \{\s*\n\s*ensureActiveCapability\(targetTab\.key,\s*true\)/)
  assert.match(pluginHomeSource, /route\.query\.target/)
  assert.match(pluginHomeSource, /route\.query\.capability/)
})

test('sync home exposes ONN orchestration from the canvas instead of a separate page', () => {
  assert.match(syncPanelSource, /onnCapabilityNodes/)
  assert.match(syncPanelSource, /ontology/)
  assert.match(syncPanelSource, /data/)
  assert.match(syncPanelSource, /jsonrule/)
  assert.match(syncPanelSource, /term/)
  assert.match(syncPanelSource, /knowledge/)
  assert.match(syncPanelSource, /一键同步/)
  assert.match(syncPanelSource, /同步进度/)
  assert.match(syncPanelSource, /class="onn-sync-side-panel"/)
  assert.match(syncPanelSource, /sync-flow-node-status-badge/)
  assert.match(syncPanelSource, /selectedOnnProgressRows/)
  assert.match(syncPanelSource, /type:\s*'onn-sync-run'/)
  assert.match(syncPanelSource, /type:\s*'onn-sync-step'/)
  assert.match(pluginHomeSource, /handleOnnSyncAction/)
  assert.match(pluginHomeSource, /applicationStore\.createOnnSyncRun/)
  assert.match(pluginHomeSource, /applicationStore\.fetchOnnSyncRunProgress/)
  assert.match(pluginHomeSource, /startOnnSyncPolling/)
  assert.match(pluginHomeSource, /pollOnnSyncRun/)
  assert.match(apiSource, /createOnnSyncRun:\s*\(projectId,\s*data/)
  assert.match(apiSource, /getOnnSyncRunProgress:\s*\(projectId,\s*runId/)
  assert.match(apiSource, /getLatestOnnSyncRun:\s*\(projectId,\s*params = \{}\)/)
  assert.match(storeSource, /const onnSyncRun = ref/)
  assert.match(storeSource, /async function createOnnSyncRun/)
  assert.match(storeSource, /async function fetchOnnSyncRunProgress/)
  assert.match(storeSource, /async function fetchLatestOnnSyncRun/)
  assert.match(pluginHomeSource, /latestRun = await applicationStore\.fetchLatestOnnSyncRun\(projectId, namespaceId\)/)
  assert.match(pluginHomeSource, /isOnnSyncRunning\(latestRun\)[\s\S]*startOnnSyncPolling\(latestRun\.id/)
  assert.match(pluginHomeSource, /latestRun\?\.id \? 'progress' : 'configure'/)
  assert.match(pluginHomeSource, /target_id:\s*actionTargetId/)
})

test('database sync progress removes duplicate table section and timeout recovery accepts completed runs', () => {
  // 数据库目标顶部已经给出总体与当前表摘要，重复的「表进度」区不再展示。
  assert.match(
    releaseBatchDetailSource,
    /v-if="!isDatabaseTarget && \(progressObjects\.length \|\| progressRelations\.length \|\| isSourceReading\)"/,
  )
  // 单表计数必须使用当前表的 source_processed_rows/source_total_rows，而非批次累计值。
  assert.match(releaseBatchDetailSource, /const sourceTableMaterializationPercent = computed/)
  assert.match(releaseBatchDetailSource, /sourceMaterializationProgress\.source_processed_rows/)
  assert.match(releaseBatchDetailSource, /{{ sourceTableMaterializationPercent }}%/)
  // 计划总行数可用时，顶部进度应按已读取/计划总行数推进，而不是长时间停在阶段 15%。
  assert.match(releaseBatchDetailSource, /Number\(detail\.value\?\.planned_source_rows \|\| 0\)/)
  assert.match(releaseBatchDetailSource, /if \(isSourceReading\.value && sourceProcessed > 0\)/)
  assert.match(releaseBatchDetailSource, /正在统计源数据行数/)
  // 进度轮询必须静默且串行，不能因慢请求叠加出多条超时 toast。
  assert.match(releaseBatchDetailSource, /let pollingActive = false/)
  assert.match(releaseBatchDetailSource, /async function fetchDetail\(\{ silent = false \} = \{\}\)/)
  assert.match(releaseBatchDetailSource, /pollingTimer = window\.setTimeout\(poll, 1500\)/)
  assert.doesNotMatch(releaseBatchDetailSource, /setInterval\(async \(\) =>/)
  assert.match(releaseBatchDetailSource, /if \(!silent && !detail\.value\?\.id\)/)
  assert.match(apiSource, /getReleaseBatch:[\s\S]*?silentError: true[\s\S]*?EXECUTION_REQUEST_TIMEOUT_MS/)
  assert.match(apiSource, /getReleaseBatchProgress:[\s\S]*?silentError: true/)
  // 建 run 请求超时后，本次刚创建且已完成的运行也要被找回，不能继续弹“请求超时”。
  assert.match(pluginHomeSource, /const attemptStartedAt = Date\.now\(\)/)
  assert.match(pluginHomeSource, /const recentAttempt = Number\.isFinite\(createdAt\) && createdAt >= attemptStartedAt - 5000/)
  assert.match(pluginHomeSource, /同步已在后台执行完成，正在读取最终结果/)
  // 新 ONN 运行创建后，目标页同步记录会自动补拉，不需要用户手动切页刷新。
  assert.match(pluginHomeSource, /scheduleActiveTargetHistoryRefresh\(\)/)
  assert.match(pluginHomeSource, /function scheduleActiveTargetHistoryRefresh\(\)/)
  assert.match(pluginHomeSource, /for \(const delay of \[500, 2000, 5000\]\)/)
  assert.match(pluginHomeSource, /applicationStore\.fetchReleaseBatches\(projectId\)/)
})

test('sync home canvas vertically centers the pipeline and target detail fanout', () => {
  assert.match(syncPanelSource, /const SYNC_FLOW_CANVAS_HEIGHT = 760/)
  assert.match(syncPanelSource, /const flowCenterY = SYNC_FLOW_CANVAS_HEIGHT \/ 2 - nodeHeight \/ 2/)
  assert.match(syncPanelSource, /const sourceStartY = centeredLaneStartY\(sources\.length, laneHeight, flowCenterY\)/)
  assert.match(syncPanelSource, /const targetStartY = centeredLaneStartY\(targetsForFlow\.length, laneHeight, flowCenterY\)/)
  assert.match(syncPanelSource, /y: flowCenterY,[\s\S]*title: '同步通道'/)
  assert.match(syncPanelSource, /const onnChildStartY = centeredLaneStartY\(onnCapabilityNodes\.length, ONN_CHILD_GAP, onnTargetY\)/)
  assert.match(syncPanelSource, /function centeredLaneStartY\(count, gap, centerY\)/)
  assert.doesNotMatch(syncPanelSource, /flowTopPadding/)
  assert.doesNotMatch(syncPanelSource, /ONN_CHILD_MIN_Y/)
})

test('sync home canvas presents real ONN readiness and step status without invented progress', () => {
  assert.match(pluginHomeSource, /:onn-namespaces="onnNamespaceOptions"/)
  assert.match(pluginHomeSource, /v-model:selected-namespace-id="selectedOnnNamespaceId"/)
  assert.match(pluginHomeSource, /loadOnnNamespaces\(projectId\)\.catch/)
  assert.match(pluginHomeSource, /applicationStore\.fetchLatestOnnSyncRun\(projectId, namespaceId\)\.catch/)
  assert.match(syncPanelSource, /onnNamespaces:\s*\{/)
  assert.doesNotMatch(syncPanelSource, /class="sync-readiness-strip"/)
  assert.match(syncPanelSource, /syncReadinessItems/)
  assert.match(syncPanelSource, /defaultNamespace/)
  assert.match(syncPanelSource, /onnSyncReadyState/)
  assert.match(syncPanelSource, /getOnnStepSubtitle/)
  assert.match(syncPanelSource, /stepResultMetricText/)
  assert.match(syncPanelSource, /props\.onnSyncRun\?\.latest_steps/)
  assert.match(syncPanelSource, /执行状态/)
  assert.doesNotMatch(syncPanelSource, /待执行 0%/)
})

test('ONN sync progress panel is a closable right floating dialog, not an embedded page column', () => {
  assert.match(syncPanelSource, /onnProgressPanelOpen\s*=\s*ref\(false\)/)
  assert.match(syncPanelSource, /v-if="onnProgressPanelOpen && \(onnTargetSystem \|\| props\.onnSyncRun\)"/)
  assert.match(syncPanelSource, /class="onn-sync-status-fab"/)
  assert.match(syncPanelSource, /class="onn-sync-close"/)
  assert.match(syncPanelSource, /@click="closeOnnProgressPanel"/)
  assert.match(syncPanelSource, /function openOnnProgressPanel/)
  assert.match(syncPanelSource, /function closeOnnProgressPanel/)
  assert.match(syncPanelSource, /handleFlowActionClick\(action = \{\}, data = \{\}\)[\s\S]*openOnnProgressPanel\(\)/)
  const stageBody = cssRuleBody(syncPanelSource, '.sync-pipeline-stage')
  const panelBody = cssRuleBody(syncPanelSource, '.onn-sync-side-panel {')
  const closeBody = cssRuleBody(syncPanelSource, '.onn-sync-close {')
  assert.doesNotMatch(stageBody, /grid-template-columns:\s*minmax\(0,\s*1fr\)\s+3\d+px/)
  assert.match(panelBody, /position:\s*fixed/)
  assert.match(panelBody, /right:\s*16px/)
  assert.match(panelBody, /z-index:\s*60/)
  assert.match(panelBody, /box-shadow:\s*0 20px 48px rgba\(15, 23, 42, 0\.16\)/)
  assert.match(closeBody, /position:\s*absolute/)
  assert.match(closeBody, /top:\s*10px/)
  assert.match(closeBody, /right:\s*10px/)
})

test('ONN sync home keeps node action buttons clickable without dropdown menus', () => {
  assert.match(syncPanelSource, /@pointerdown\.stop\.prevent="handleFlowActionPointerDown"/)
  assert.match(syncPanelSource, /@mousedown\.stop\.prevent="handleFlowActionPointerDown"/)
  assert.match(syncPanelSource, /function handleFlowActionPointerDown/)
  assert.match(syncPanelSource, /:aria-label="flowNodeAriaLabel\(data\)"/)
  assert.match(syncPanelSource, /class="sync-flow-node-action-tip"[\s\S]*aria-hidden="true"/)
  const actionsBody = cssRuleBody(syncPanelSource, '.sync-flow-node-actions')
  assert.match(actionsBody, /pointer-events:\s*auto/)
  assert.match(actionsBody, /bottom:\s*7px/)
  assert.match(cssRuleBody(syncPanelSource, '.sync-flow-node.has-actions'), /padding-bottom:\s*42px/)
  assert.match(syncPanelSource, /actionIconComponent/)
  assert.match(syncPanelSource, /\.sync-flow-node-action-button[\s\S]*pointer-events:\s*auto/)
  assert.doesNotMatch(syncPanelSource, /role="menu"/)
})

test('ONN sync home explains readiness for the selected namespace', () => {
  assert.match(syncPanelSource, /label:\s*'当前命名空间'/)
  assert.match(syncPanelSource, /请在画布右上角选择本次查看和同步的命名空间/)
  assert.match(syncPanelSource, /\$\{prefix \|\| '命名空间'\} · 云端已存在/)
  assert.doesNotMatch(syncPanelSource, /return '云端已存在'/)
})

test('ONN sync home no longer renders the summary statistics bar or overview header', () => {
  assert.doesNotMatch(syncPanelSource, /sync-compact-metrics/)
  assert.doesNotMatch(syncPanelSource, /statCards/)
  assert.doesNotMatch(syncPanelSource, /label:\s*'数据完成率'/)
  assert.doesNotMatch(syncPanelSource, /统计与编排状态均按该命名空间展示/)
  assert.doesNotMatch(syncPanelSource, /sync-compact-overview/)
  assert.doesNotMatch(syncPanelSource, /sync-head-summary/)
})

test('ONN sync home surfaces latest run load failures instead of showing no record', () => {
  assert.match(storeSource, /const onnSyncRunLoadError = ref\(''\)/)
  assert.match(storeSource, /onnSyncRunLoadError\.value = ''/)
  assert.match(storeSource, /onnSyncRunLoadError\.value = err\.message \|\| '同步状态读取失败'/)
  assert.match(pluginHomeSource, /:onn-sync-run-error="applicationStore\.onnSyncRunLoadError"/)
  assert.match(syncPanelSource, /onnSyncRunError/)
  assert.match(syncPanelSource, /同步状态读取失败/)
})

test('ONN sync home passes configured target keys as a plain array to the canvas', () => {
  assert.match(pluginHomeSource, /const configuredTargetKeyList = computed\(\(\) => Array\.from\(configuredTargetKeys\.value\)\)/)
  assert.match(pluginHomeSource, /:configured-target-keys="configuredTargetKeyList"/)
  assert.doesNotMatch(pluginHomeSource, /:configured-target-keys="configuredTargetKeys"/)
})

test('sync overview keeps configured target instances for the flow canvas', () => {
  assert.match(syncPanelSource, /const configuredTargetSystems = computed\(\(\) => targetSystems\.value\.filter\(target => target\.enabled !== false\)\)/)
})

test('ONN sync polling retries transient progress query failures instead of stopping immediately', () => {
  assert.match(pluginHomeSource, /const onnSyncPollingErrorCount = ref\(0\)/)
  assert.match(pluginHomeSource, /const ONN_SYNC_POLLING_MAX_ERRORS = 10/)
  assert.match(pluginHomeSource, /function scheduleOnnSyncPollRetry\(runId, messageKey, delay = 1200\)/)
  assert.match(pluginHomeSource, /onnSyncPollingErrorCount\.value = 0/)
  assert.match(pluginHomeSource, /onnSyncPollingErrorCount\.value \+= 1/)
  assert.match(pluginHomeSource, /onnSyncPollingErrorCount\.value <= ONN_SYNC_POLLING_MAX_ERRORS/)
  assert.match(pluginHomeSource, /ONN 同步仍在执行，进度读取重试中/)
  assert.match(pluginHomeSource, /scheduleOnnSyncPollRetry\(runId, messageKey, 2500\)/)
  assert.match(pluginHomeSource, /ONN 同步进度连续读取失败/)
})

test('ONN sync treats partial permission completion as a terminal user-visible state', () => {
  assert.match(pluginHomeSource, /\['completed', 'partially_completed'\]\.includes\(status\)/)
  assert.match(pluginHomeSource, /ONN 同步部分完成/)
  assert.match(syncPanelSource, /partially_completed:\s*'部分完成'/)
  assert.match(syncPanelSource, /\['partially_completed', 'completed_with_failures', 'partial'\]\.includes\(value\)/)
})

test('ONN child node click selects progress while detail navigation remains explicit', () => {
  assert.match(syncPanelSource, /if \(data\.onnStepKey\) \{[\s\S]*selectedOnnStepKey\.value = data\.onnStepKey[\s\S]*openOnnProgressPanel\(\)[\s\S]*return[\s\S]*\}/)
  assert.match(syncPanelSource, /label:\s*'打开详情'[\s\S]{0,180}type:\s*'capability'/)
  assert.match(pluginHomeSource, /if \(type === 'capability' && action\.capabilityKey\) \{[\s\S]*switchTargetCapability\(action\.capabilityKey\)/)
})

test('ONN child nodes are wide enough for readable capability labels', () => {
  assert.match(syncPanelSource, /const ONN_CHILD_X = 1118/)
  assert.match(syncPanelSource, /const ONN_CHILD_GAP = 116/)
  assert.match(syncPanelSource, /const onnChildStartY = centeredLaneStartY\(onnCapabilityNodes\.length, ONN_CHILD_GAP, onnTargetY\)/)
  assert.match(syncPanelSource, /kind:\s*'onn-step'[\s\S]{0,900}width:\s*320/)
  assert.match(syncPanelSource, /\.sync-pipeline-canvas\s*\{[\s\S]*?height:\s*760px/)
  assert.match(syncPanelSource, /:fit-view-options="\{ padding: 0\.03, maxZoom: 0\.92 \}"/)
  const onnStepBody = cssRuleBody(syncPanelSource, '.sync-flow-node--onn-step')
  assert.match(onnStepBody, /grid-template-columns:\s*32px minmax\(0,\s*1fr\)/)
  assert.match(onnStepBody, /padding-right:\s*42px/)
})

test('sync canvas deduplicates repeated datasource rows before rendering source nodes', () => {
  assert.match(syncPanelSource, /function dedupeDataSources/)
  assert.match(syncPanelSource, /dedupeDataSources\(rows\)/)
  assert.match(syncPanelSource, /seen\.has\(key\)/)
})

test('ONN capability edges anchor to the ONN target node id instead of a hardcoded key', () => {
  assert.doesNotMatch(syncPanelSource, /source:\s*'target-onn'/)
  assert.match(syncPanelSource, /function targetFlowNodeId/)
  assert.match(syncPanelSource, /target:\s*targetFlowNodeId\(target\)/)
  assert.match(syncPanelSource, /source:\s*onnFlowNodeId/)
})

test('ONN sync progress panel uses compact typography consistent with the data sync module', () => {
  const panelBody = cssRuleBody(syncPanelSource, '.onn-sync-side-panel {')
  const panelHeaderBody = cssRuleBody(syncPanelSource, '.onn-sync-side-panel header {')
  const panelTitleBody = cssRuleBody(syncPanelSource, '.onn-sync-side-panel header strong {')
  const closeBody = cssRuleBody(syncPanelSource, '.onn-sync-close {')
  const fabBody = cssRuleBody(syncPanelSource, '.onn-sync-status-fab {')
  const summaryPercentBody = cssRuleBody(syncPanelSource, '.onn-sync-run-summary em {')
  assert.match(panelBody, /width:\s*min\(340px, calc\(100vw - 32px\)\)/)
  assert.match(panelHeaderBody, /padding:\s*10px 12px/)
  assert.match(panelTitleBody, /font-size:\s*14px/)
  assert.match(closeBody, /width:\s*26px/)
  assert.match(closeBody, /height:\s*26px/)
  assert.match(fabBody, /position:\s*fixed/)
  assert.match(fabBody, /right:\s*16px/)
  assert.match(fabBody, /border-radius:\s*999px/)
  assert.match(summaryPercentBody, /font-size:\s*15px/)
  assert.match(syncPanelSource, /onn-sync-step-status-dot/)
  assert.match(syncPanelSource, /onn-sync-step-progress/)
  assert.doesNotMatch(syncPanelSource, /\.onn-sync-step-card\.status-completed\s*\{[\s\S]*?background:\s*#f0fdf4/)
})

test('ONN home one-click sync runs user-facing steps and keeps namespace as internal prerequisite', () => {
  assert.match(pluginHomeSource, /const ONN_SERVICE_SYNC_STEPS = \['ontology', 'data', 'jsonrule', 'term', 'knowledge'\]/)
  assert.match(pluginHomeSource, /const activeSyncStepKeys = computed/)
  assert.match(pluginHomeSource, /const SYNC_STEP_OPTIONS = \{/)
  assert.doesNotMatch(syncPanelSource, /key:\s*'namespace',\s*title:\s*'命名空间'/)
  assert.doesNotMatch(syncPanelSource, /semanticManaged:\s*true/)
  assert.match(syncPanelSource, /key:\s*`sync-\$\{item\.key\}`[\s\S]{0,220}type:\s*'onn-sync-step'/)
  assert.match(syncPanelSource, /label:\s*'打开详情'/)
  assert.match(syncPanelSource, /data\.targetKey === 'onn'[\s\S]*selectedTargetKey\.value = 'onn'[\s\S]*selectedOnnStepKey\.value = ''/)
})

test('database targets expose ask-side sync capabilities and one-click step selection', () => {
  // 用户拍板：数据库目标（MySQL/PostgreSQL）除数据写库外，还要能推问数内容——
  // ontomap / 业务术语 / 业务知识推送到该目标绑定的问数系统。
  // 结构步骤（namespace/ontology）仍只属于 ONN/M3 目标（后端同口径拦截）。
  assert.match(pluginHomeSource, /const SQL_SERVICE_SYNC_STEPS = \['data', 'jsonrule', 'term', 'knowledge'\]/)
  assert.match(pluginHomeSource, /const SQL_SERVICE_SYNC_STEP_OPTIONS = \[[\s\S]*?key: 'data'[\s\S]*?key: 'jsonrule'[\s\S]*?key: 'term'[\s\S]*?key: 'knowledge'/)
  assert.match(pluginHomeSource, /mysql: SQL_SERVICE_SYNC_STEP_OPTIONS/)
  assert.match(pluginHomeSource, /postgresql: SQL_SERVICE_SYNC_STEP_OPTIONS/)
  assert.match(pluginHomeSource, /:step-options="activeSyncStepOptions"/)
  assert.match(pluginHomeSource, /:target-label="activeSyncTargetLabel"/)
  assert.match(pluginHomeSource, /function resolveActiveSyncTarget/)
  assert.match(pluginHomeSource, /activeTargetType === 'onn' \|\| findTargetPlugin\(activeTargetType\)\?\.target_category === 'database'/)
})

test('database targets can bind a smartqa target so ontomap can be pushed', () => {
  // 用户拍板：数据库目标与 ONN 共用项目级主问数系统——目标表单显示「问数系统信息」，
  // 提交时创建/更新 primary_smart_qa；一键同步与直连 ontomap 都据此推送。
  assert.match(pluginHomeSource, /const showSmartqaConnectionSection = computed/)
  assert.match(pluginHomeSource, /definition\.category === 'database' \|\| definition\.key === 'onn'/)
  assert.match(pluginHomeSource, /v-if="showSmartqaConnectionSection"/)
  assert.match(pluginHomeSource, /问数系统信息/)
  assert.match(pluginHomeSource, /if \(showSmartqaConnectionSection\.value\) \{[\s\S]*?buildSmartqaTargetPayload\(/)
  assert.match(pluginHomeSource, /target_key: existing\?\.target_key \|\| 'primary_smart_qa'/)
  // 数据库目标编辑时也要回填已绑定的问数系统配置（新增时同样回填并复用，见复用逻辑）。
  assert.match(pluginHomeSource, /if \(definition\.category === 'database' \|\| definition\.key === 'onn'\) \{[\s\S]*?findOnnSmartqaTarget\(\)/)
})

test('one click sync modal renders target-specific steps and titles', () => {
  const modalSource = readFileSync(onnOneClickSyncModalUrl, 'utf8')
  assert.match(modalSource, /stepOptions: \{ type: Array, default: \(\) => \[\] \}/)
  assert.match(modalSource, /targetLabel: \{ type: String, default: 'ONN' \}/)
  assert.match(modalSource, /const syncOptions = computed\(/)
  assert.match(modalSource, /`\$\{props\.targetLabel\} 同步进度`/)
  assert.match(modalSource, /`一键同步到 \$\{props\.targetLabel\}`/)
  assert.match(modalSource, /syncOptions\.value\.map\(option => option\.key\)/)
})

test('ONN home uses the canvas namespace selection for viewing and orchestration', () => {
  assert.match(pluginHomeSource, /onnNamespaceOptions\s*=\s*ref\(\[\]\)/)
  assert.match(pluginHomeSource, /function normalizeNamespaceList/)
  assert.match(pluginHomeSource, /function getConfiguredOnnNamespaceName/)
  assert.match(pluginHomeSource, /async function createConfiguredOnnNamespace/)
  assert.match(pluginHomeSource, /async function loadOnnNamespaces/)
  assert.match(pluginHomeSource, /async function resolveOnnSyncNamespace/)
  assert.match(pluginHomeSource, /function ensureSelectedOnnNamespace/)
  assert.match(pluginHomeSource, /function queueNamespaceViewLoad/)
  assert.match(pluginHomeSource, /applicationStore\.fetchOverview\(projectId, params\)/)
  assert.match(pluginHomeSource, /applicationStore\.fetchReleaseBatches\(projectId, params\)/)
  assert.match(pluginHomeSource, /applicationStore\.fetchLatestOnnSyncRun\(projectId, namespaceId\)/)
  assert.match(pluginHomeSource, /url:\s*`\/v1\/projects\/\$\{projectId\}\/namespaces`/)
  assert.match(pluginHomeSource, /const configuredNamespace = await createConfiguredOnnNamespace\(\)/)
  assert.match(pluginHomeSource, /name:\s*namespaceName/)
  assert.match(pluginHomeSource, /is_default:\s*true/)
  assert.match(pluginHomeSource, /source:\s*'target_config'/)
  assert.match(pluginHomeSource, /const namespaceId = await resolveOnnSyncNamespace\(\)/)
  assert.match(pluginHomeSource, /namespace_id:\s*namespaceId/)
  assert.doesNotMatch(pluginHomeSource, /onnNamespaceModalOpen/)
  assert.match(syncPanelSource, /class="sync-canvas-namespace-control"/)
  assert.match(syncPanelSource, /v-model:value="selectedNamespaceValue"/)
  assert.match(syncPanelSource, /目标命名空间/)
  assert.match(syncPanelSource, /update:selectedNamespaceId/)
  assert.match(syncPanelSource, /const selectedNamespace = computed/)
  assert.match(syncPanelSource, /当前命名空间/)
  const namespaceControlBody = cssRuleBody(syncPanelSource, '.sync-canvas-namespace-control')
  assert.match(namespaceControlBody, /position:\s*absolute/)
  assert.match(namespaceControlBody, /top:\s*14px/)
  assert.match(namespaceControlBody, /right:\s*14px/)
})

test('embedded ONN pages resolve project context from route query before loading namespaces and M3 data', () => {
  assert.match(metadataManagementSource, /useRoute\(\)/)
  assert.match(metadataManagementSource, /const currentProjectId = computed\(\(\) => Number\(route\.query\.projectId \|\| route\.query\.project_id \|\| projectStore\.currentProjectId \|\| 0\)/)
  assert.doesNotMatch(metadataManagementSource, /const projectId = projectStore\.currentProjectId/)
  assert.match(metadataManagementSource, /params:\s*\{\s*namespace_id:\s*selectedNamespaceId\.value\s*\}/)

  assert.match(dataPreviewSource, /useRoute\(\)/)
  assert.match(dataPreviewSource, /const projectId = computed\(\(\) => Number\(route\.query\.projectId \|\| route\.query\.project_id \|\| projectStore\.currentProjectId \|\| 0\)/)
  assert.match(dataPreviewSource, /params:\s*\{\s*namespace_id:\s*selectedNsId\.value\s*\}/)
})

test('target data preview uses business labels and compact object summary instead of field tag wall', () => {
  assert.match(dataPreviewSource, /function getClassDisplayName/)
  assert.match(dataPreviewSource, /function getFieldDisplayName/)
  assert.match(dataPreviewSource, /function openFieldModal/)
  assert.match(dataPreviewSource, /function isHiddenSystemColumn/)
  assert.match(dataPreviewSource, /'class', 'day', 'tags', 'vtime'/)
  assert.match(dataPreviewSource, /class="object-summary-card"/)
  assert.match(dataPreviewSource, /class="class-technical-name"/)
  assert.match(dataPreviewSource, /class="class-fields-button"/)
  assert.match(dataPreviewSource, /class="field-modal"/)
  assert.match(dataPreviewSource, /中文名/)
  assert.match(dataPreviewSource, /英文名/)
  assert.match(dataPreviewSource, /类型/)
  assert.doesNotMatch(dataPreviewSource, /class="field-overview-panel"/)
  assert.doesNotMatch(dataPreviewSource, /class="fields-bar"/)
  assert.doesNotMatch(dataPreviewSource, /class="field-tag"/)
})

test('target data preview supports object and relation data tabs', () => {
  assert.match(dataPreviewSource, /activePreviewTab/)
  assert.match(dataPreviewSource, /tab="对象数据"/)
  assert.match(dataPreviewSource, /tab="关系数据"/)
  assert.match(dataPreviewSource, /loadRelations/)
  assert.match(dataPreviewSource, /\/m3\/preview\/relation-types/)
  assert.match(dataPreviewSource, /loadRelationData/)
  assert.match(dataPreviewSource, /\/m3\/preview\/relations/)
  assert.match(dataPreviewSource, /relation-query-controls/)
  assert.match(dataPreviewSource, /当前命名空间暂无可查询的关系数据/)
  assert.match(dataPreviewSource, /关系边/)
  assert.match(dataPreviewSource, /关联节点/)
})

test('embedded release batches keep details inside the target capability shell', () => {
  assert.match(pluginHomeSource, /import ReleaseBatchesWorkspace from '\.\/application\/ReleaseBatchesWorkspace\.vue'/)
  assert.doesNotMatch(pluginHomeSource, /component:\s*ReleaseBatches,/)
  assert.match(pluginHomeSource, /component:\s*ReleaseBatchesWorkspace/)

  assert.match(releaseBatchesSource, /defineProps\(\{\s*embedded:/)
  assert.match(releaseBatchesSource, /defineEmits\(\[\s*'open-detail'\s*\]\)/)
  assert.match(releaseBatchesSource, /if \(props\.embedded\) \{[\s\S]*emit\('open-detail', record\)/)

  assert.match(releaseBatchDetailSource, /defineProps\(\{\s*embedded:/)
  assert.match(releaseBatchDetailSource, /defineEmits\(\[\s*'back'\s*\]\)/)
  assert.match(releaseBatchDetailSource, /if \(props\.embedded\) \{[\s\S]*emit\('back'\)/)
})

test('embedded batch list and detail use the optimized user-facing batch layout', () => {
  assert.match(releaseBatchesSource, /class="release-hero"/)
  assert.match(releaseBatchesSource, /class="batch-overview"/)
  assert.match(releaseBatchesSource, /class="batch-toolbar"/)
  assert.match(releaseBatchesSource, /class="batch-card"/)
  assert.match(releaseBatchesSource, /const batchKeyword = ref\(''\)/)
  assert.match(releaseBatchesSource, /statusSegmentOptions/)
  assert.match(releaseBatchesSource, /handleStatusSegmentChange/)
  assert.match(releaseBatchesSource, /getBatchTitle/)
  assert.match(releaseBatchesSource, /const batchPage = ref\(1\)/)
  assert.match(releaseBatchesSource, /const pagedBatches = computed/)
  assert.match(releaseBatchesSource, /v-for="record in pagedBatches"/)
  assert.match(releaseBatchesSource, /<a-pagination/)
  assert.match(releaseBatchesSource, /handleBatchPageChange/)
  assert.doesNotMatch(releaseBatchesSource, /label="批次名称"/)
  assert.doesNotMatch(releaseBatchesSource, /placeholder="留空自动生成"/)
  assert.doesNotMatch(releaseBatchesSource, /shortLabel:\s*'全链路发布'/)
  assert.doesNotMatch(releaseBatchesSource, /label:\s*'创建全链路发布'/)
  assert.match(pluginHomeSource, /label:\s*'同步数据'/)
  assert.match(pluginHomeSource, /description:\s*'同步对象、关系和实例数据到该目标系统'/)
  assert.doesNotMatch(pluginHomeSource, /label:\s*'同步任务'/)
  assert.match(releaseBatchesSource, /<h2>同步数据<\/h2>/)
  // 发起同步已收敛到一键同步：批次页只保留列表/进度/重试，不再有创建入口。
  assert.doesNotMatch(releaseBatchesSource, />\s*开始同步\s*</)
  assert.doesNotMatch(releaseBatchesSource, /openCreateModal/)
  assert.doesNotMatch(releaseBatchesSource, /create_batch/)
  assert.match(releaseBatchesSource, /全量与增量由平台按源侧变更自动判定/)
  assert.match(releaseBatchesSource, />\s*全部记录\s*</)
  assert.doesNotMatch(releaseBatchesSource, />\s*新建批次\s*</)
  assert.doesNotMatch(releaseBatchesSource, />\s*全部批次\s*</)
  assert.doesNotMatch(releaseBatchesSource, /搜索批次、目标、状态/)
  assert.doesNotMatch(releaseBatchesSource, /同步批次/)
  assert.doesNotMatch(releaseBatchesSource, /const columns = \[/)
  assert.doesNotMatch(releaseBatchesSource, /title:\s*'批次ID'/)

  assert.match(releaseBatchDetailSource, /detailSummaryCards/)
  assert.match(releaseBatchDetailSource, /<h2>同步记录/)
  assert.doesNotMatch(releaseBatchDetailSource, /tab="同步概览"/)
  assert.doesNotMatch(releaseBatchDetailSource, /tab="对象\/关系进度"/)
  assert.match(releaseBatchDetailSource, /实时写入进度/)
  assert.match(releaseBatchDetailSource, /overallProgressPercent/)
  assert.match(releaseBatchDetailSource, /progress_percent:\s*data\.progress_percent \?\? detail\.value\.progress_percent/)
  assert.doesNotMatch(releaseBatchDetailSource, /tab="执行记录"/)
  assert.doesNotMatch(releaseBatchDetailSource, /同步批次 #/)
  assert.match(releaseBatchDetailSource, /relationWriteRows/)
  assert.doesNotMatch(releaseBatchDetailSource, /function getStageVisualState\(step\)/)
  assert.doesNotMatch(releaseBatchDetailSource, /class="stage-card"/)
  assert.doesNotMatch(releaseBatchDetailSource, /class="stage-item"/)
  // 同步产物 block 与预览/下载已移除；进度卡片改为扁平结构，讲清对象中文注释与关系「从 → 到」。
  assert.doesNotMatch(releaseBatchDetailSource, /同步产物/)
  assert.doesNotMatch(releaseBatchDetailSource, /downloadArtifact\(item\)/)
  assert.doesNotMatch(releaseBatchDetailSource, /previewReleaseArtifact/)
  assert.match(releaseBatchDetailSource, /objectProgressComment/)
  assert.match(releaseBatchDetailSource, /relationProgressText/)
  assert.match(releaseBatchDetailSource, /progress-card-title/)
  assert.match(releaseBatchDetailSource, /writeConcurrencyInfo/)
  assert.match(releaseBatchDetailSource, /写入并发/)
})

test('release detail exposes the active execution stage and write concurrency', () => {
  assert.match(releaseBatchDetailSource, /execution-progress-panel/)
  assert.match(releaseBatchDetailSource, /progressStages/)
  assert.match(releaseBatchDetailSource, /currentStageDetail/)
  assert.match(releaseBatchDetailSource, /progress_stage/)
  assert.match(releaseBatchDetailSource, /执行阶段/)
  assert.match(releaseBatchDetailSource, /execution-stage-list/)
  assert.match(releaseBatchDetailSource, /writeConcurrencyInfo/)
  assert.match(releaseBatchDetailSource, /execution-concurrency/)
  // 「最近活动」与执行阶段重复，已移除。
  assert.doesNotMatch(releaseBatchDetailSource, /最近活动/)
  assert.doesNotMatch(releaseBatchDetailSource, /const recentActivity = computed/)
})

test('release detail keeps stage context readable in the narrow header layout', () => {
  assert.match(releaseBatchDetailSource, /@media\s*\(max-width:\s*680px\)[\s\S]*?\.detail-header-card\s*\{[\s\S]*?flex-direction:\s*column/)
  assert.match(releaseBatchDetailSource, /@media\s*\(max-width:\s*680px\)[\s\S]*?\.header-right\s*\{[\s\S]*?width:\s*100%/)
  assert.match(releaseBatchDetailSource, /@media\s*\(max-width:\s*680px\)[\s\S]*?\.header-stage-info\s*\{[\s\S]*?align-items:\s*flex-start/)
})

test('target plugin service failure is not mislabelled as missing drivers (2026-10-21)', () => {
  // 线上 storage 不可写导致 target-plugins 500 时，卡片曾全部显示「驱动未安装」。
  // store：请求失败保留上一次列表 + 记录错误；后端降级错误单独透传。
  assert.match(storeSource, /const targetPluginsError = ref\(''\)/)
  assert.match(storeSource, /const targetPluginStoreError = ref\(''\)/)
  assert.match(storeSource, /targetPluginsError\.value = error\?\.message \|\| '目标插件清单加载失败'/)
  assert.match(storeSource, /targetPluginStoreError\.value = String\(/)
  assert.doesNotMatch(
    storeSource,
    /targetPlugins\.value = \[\]\s*\n\s*return targetPlugins\.value/,
  )

  // 弹框：失败/降级时显示真实原因；只有"插件在、驱动真缺失"才说「驱动未安装」。
  assert.match(pluginHomeSource, /const targetPluginWarning = computed/)
  assert.match(pluginHomeSource, /目标插件清单加载失败：/)
  assert.match(pluginHomeSource, /外部目标插件目录不可用：/)
  assert.match(pluginHomeSource, /目标插件服务暂不可用，请刷新重试/)
  assert.match(pluginHomeSource, /目标插件未注册，暂不可用/)
  assert.match(pluginHomeSource, /v-if="targetPluginWarning"/)
  assert.match(pluginHomeSource, /class="sync-target-plugin-warning"/)
})


test('target plugin fields enforce declared pattern and length and show help text', () => {
  assert.match(pluginHomeSource, /field\.maxLength/)
  assert.match(pluginHomeSource, /new RegExp\(field\.pattern\)/)
  assert.match(pluginHomeSource, /field\.help/)
  assert.match(pluginHomeSource, /field\.placeholder/)
})
