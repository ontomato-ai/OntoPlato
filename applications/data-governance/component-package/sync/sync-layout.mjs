// In the original standalone plugin the viewport *is* the workbench pane.
// Only inline views should follow the pane here: dialogs teleported to body
// still need their original viewport breakpoints.
const inlineViews = new Set([
  'SyncV2Layout.vue', 'SyncRunsV2.vue', 'StartSyncV2.vue', 'SyncWizardV2.vue', 'TargetsV2.vue',
  'ApiSourcesV2.vue', 'FlowsV2.vue', 'DataToolsV2.vue',
])

// Keep unsupported controls in their original slots, but fail the build if
// the source markup changes instead of accidentally enabling a write action.
function adapt(source, replacements) {
  for (const [from, to] of replacements) {
    if (!source.includes(from)) throw new Error('Review native sync control: ' + from)
    source = source.replaceAll(from, to)
  }
  return source
}

const unavailable = 'disabled title="当前应用暂未接入此功能"'

// A database discovered via platform-datasource is not a native instance target.
// Only the server can register a native destination and verify its pinned route.
const nativeTargetHelpers =
  "const isNative = row => row?.target_type === 'platform'\n" +
  "const nativeReady = row => row?.native_binding === 'verified' && row.supports_data_sync === true && row.last_test_status === 'success' && row.is_active !== false && !row.is_primary\n" +
  "const nativeHint = row => nativeReady(row) ? '隔离绑定已核验 · 手动全量，执行前核对批次授权' : '隔离绑定未核验，不能派发'\n"

function nativeShell(source) {
  // Keep the original SFC template, navigation and styles. Drop its iframe
  // bootstrap entirely; the SDK already installed a scoped project and router.
  const start = source.indexOf('const ready = ref(false)')
  const links = source.indexOf('const allNavItems = [', start)
  const boot = source.indexOf('onMounted(async () =>', links)
  const end = source.indexOf('</script>', boot)
  if (start < 0 || links < start || boot < links || end < boot || !source.includes('const navItems = allNavItems')) {
    throw new Error('Review SyncV2Layout bootstrap before embedding it')
  }
  const shell = source.slice(0, start) + 'const ready = true\n' + source.slice(links, boot) + source.slice(end)
  if (/localStorage|datagov-session|window\.location/.test(shell)) throw new Error('Unexpected standalone sync bootstrap')
  // The desktop navigation needs ~447px, not the full 900px body breakpoint.
  // Keep the original pill at tablet sizes and switch to a grid only if needed.
  return adapt(shell.replaceAll('\r\n', '\n'), [
    ['@media (max-width: 900px) {\n  .sync-v2-header {\n    justify-content: stretch;',
     '@media (max-width: 490px) {\n  .sync-v2-header {'],
    ['width: 100%;\n    flex-wrap: nowrap;', 'width: fit-content;\n    flex-wrap: nowrap;'],
    ['  .sync-v2-main {\n    padding: 14px', '}\n@media (max-width: 900px) {\n  .sync-v2-main {\n    padding: 14px'],
    ['@media (max-width: 520px) {\n  .sync-v2-nav {', '@media (max-width: 454px) {\n  .sync-v2-nav {\n    width: 100%;'],
    ['computed, onMounted, ref', 'computed'],
    ['const navItems = allNavItems', 'const navItems = allNavItems.map(item => ({ ...item, disabled: !router.getRoutes().some(route => route.path === item.path) }))'],
    [':title="item.label"', ':disabled="item.disabled" :title="item.disabled ? item.label + \'（暂未接入）\' : item.label"'],
    ['.sync-v2-nav-item:hover {', '.sync-v2-nav-item:disabled { color: #94a3b8; cursor: not-allowed; }\n.sync-v2-nav-item:not(:disabled):hover {'],
    ['min-height: 100vh', 'min-height: 100%'],
  ])
}

function overview(source) {
  source = source.replaceAll('\r\n', '\n')
  return adapt(source, [
    ['const dataChoices = computed', nativeTargetHelpers + 'const dataChoices = computed'],
    ['const disabled = blockedDataTargets', 'const disabled = (isNative(target) && !nativeReady(target)) || blockedDataTargets'],
    ["label: '已配置 · ' +", "label: (isNative(target) ? 'OntoPlato 原生 · ' : '已配置 · ') +"],
    ['v-if="dataChoices.length > 1"', 'v-if="dataChoices.length > 1 || isNative(dataChoices[0]?.target)"'],
    ['<span v-else>{{ dataChoices[0].label }}</span>', '<span v-else>{{ dataChoices[0].label }}</span><span v-if="isNative(selectedChoice?.target)">{{ nativeHint(selectedChoice.target) }}</span>'],
    ['dataChoices.value.filter(item => !item.disabled)', 'dataChoices.value.filter(item => !item.disabled && !isNative(item.target))'],
    ['if (dataChoices.value.length === 1) choice.value = dataChoices.value[0].value', 'if (dataChoices.value.length === 1) choice.value = available[0]?.value'],
    ['candidates.find(item => item.is_primary) || candidates[0]', 'candidates.find(item => item.is_primary && !isNative(item)) || candidates.find(item => !isNative(item))'],
    ['<h2>数据同步</h2>', '<h2>发布与同步</h2>'],
    ['<article class="v2-task-card v2-task-card--data">', `        <article class="v2-task-card v2-task-card--ontology">
          <div class="v2-task-head">
            <span class="v2-task-icon">◎</span>
            <div>
              <h3>发布本体到 OntoPlato</h3>
              <span v-if="ontologyModelsError" class="v2-task-warn">本体列表读取失败，请刷新重试。</span>
              <span v-else-if="!ontologyModelsLoaded" class="v2-task-state">正在加载本体…</span>
              <span v-else-if="!ontologyModels.length" class="v2-task-state">暂无本体工作稿</span>
            </div>
          </div>
          <div v-if="ontologyModels.length" class="v2-platform-target">
            <strong>当前本体</strong>
            <a-select v-if="ontologyModels.length > 1" v-model:value="ontologyChoice" aria-label="要发布的本体"
              :options="ontologyChoices" :disabled="ontologyPublishing || !ontologyModelsLoaded" placeholder="请选择本次发布的本体" />
            <span v-else>{{ ontologyChoices[0].label }}</span>
          </div>
          <a-alert v-if="ontologyNotice && !ontologyPublishing" :type="ontologyNotice.type" show-icon :message="ontologyNotice.message" role="status" />
          <div class="v2-task-footer">
            <a-button type="primary" :loading="ontologyPublishing"
              :disabled="ontologyPublishing || !ontologyModelsLoaded || !ontologyChoice"
              @click="publishPlatformOntologyDefinition()">{{ ontologyButtonLabel }}</a-button>
            <span class="v2-task-blocked" style="flex: 1 1 180px; margin: 0">定点小数（decimal / numeric）按 double 发布，可能损失精度。工作稿不变。</span>
          </div>
        </article>

        <article class="v2-task-card v2-task-card--data">`],
    ['<h3>问数语义发布</h3>', '<h3>发布问数语义到 OntoPlato</h3>'],
    ['<template v-if="!loading || targets.length">', '<template v-if="!loading || targets.length || ontologyModelsLoaded || ontologyModelsError">'],
    ["import api from '@/api'", `import api from '@/api'
import request from '@/utils/request'
import { runOntologyPublishAction } from '@gewu/ontology-publish'`],
    ['const semanticPublishing = ref(false)', `const semanticPublishing = ref(false)
const ontologyPublishing = ref(false)
const ontologyNotice = ref(null)
const ontologyButtonLabel = computed(() => ontologyPublishing.value ? '发布中…' : '一键发布')
const ontologyModels = ref([])
const ontologyModelsLoaded = ref(false)
const ontologyModelsError = ref(false)
const ontologyChoice = ref(undefined)
let ontologyPublishContextEpoch = 0
let ontologyListEpoch = 0
watch(ontologyChoice, () => {
  ontologyPublishContextEpoch++
  ontologyNotice.value = null
}, { flush: 'sync' })
watch(projectId, project => {
  ontologyListEpoch++
  ontologyPublishContextEpoch++
  ontologyModelsLoaded.value = false
  ontologyModelsError.value = false
  ontologyModels.value = []
  ontologyChoice.value = undefined
  ontologyNotice.value = null
  if (project) void loadOntologyModels(project)
}, { flush: 'sync' })
const ontologyChoices = computed(() => ontologyModels.value.map(row => ({
  value: String(row.id),
  label: String(row.name || row.namespace || ('本体模型 ' + row.id)),
})))
async function loadOntologyModels(project) {
  const epoch = ++ontologyListEpoch
  const current = () => !disposed && project === projectId.value && epoch === ontologyListEpoch
  ontologyModelsLoaded.value = false
  ontologyModelsError.value = false
  try {
    const rows = unwrap(await request({ url: '/v1/ontology/', method: 'GET', projectId: project }))
    if (!current()) return
    if (!Array.isArray(rows)) throw Error('Invalid ontology list')
    const models = rows.filter(row => row && (row.project_id == null || String(row.project_id) === String(project)) &&
      ['string', 'number'].includes(typeof row.id) && Number.isSafeInteger(Number(row.id)) &&
      Number(row.id) > 0 && String(Number(row.id)) === String(row.id))
    if (rows.length && !models.length) throw Error('Invalid ontology selection')
    ontologyModels.value = models
    if (models.length === 1) ontologyChoice.value = String(models[0].id)
    else if (!models.some(row => String(row.id) === ontologyChoice.value)) ontologyChoice.value = undefined
    ontologyModelsLoaded.value = true
  } catch {
    if (!current()) return
    ontologyModels.value = []
    ontologyChoice.value = undefined
    ontologyModelsError.value = true
  }
}`],
    ['async function load() {\n  if (!projectId.value) return', `async function load() {
  if (!projectId.value) return
  if (!ontologyPublishing.value) void loadOntologyModels(projectId.value)`],
    ["    error.value = err?.message || '数据同步概览加载失败'", "    platformError.value = '数据目标读取失败，请刷新重试。'"],
    ['function startFlow(mode, targetId) {', `async function publishPlatformOntologyDefinition() {
  if (ontologyPublishing.value || !ontologyModelsLoaded.value || !projectId.value) return
  const ontologyId = Number(ontologyChoice.value)
  if (!ontologyChoices.value.some(row => row.value === String(ontologyId))) return
  const previous = ontologyNotice.value
  const project = projectId.value
  const epoch = ++ontologyPublishContextEpoch
  const stillCurrent = () => !disposed && project === projectId.value && String(ontologyChoice.value) === String(ontologyId) && epoch === ontologyPublishContextEpoch
  const config = { url: '/v1/ontology/publish-platform', projectId: project, silentError: true, context: stillCurrent }
  ontologyPublishing.value = true
  try {
    const context = {
      projectId: project, ontologyId, isCurrent: stillCurrent,
      read: async () => unwrap(await request({ ...config, method: 'GET', params: { project_id: project, ontology_id: ontologyId } })),
    }
    let notice = await runOntologyPublishAction({
      ...context, previous,
      publish: previous?.review ? null : async () => unwrap(await request({
        ...config, method: 'POST', params: { project_id: project },
        data: { project_id: project, ontology_id: ontologyId, action: 'start' },
      })),
    })
    // Allow a delayed receipt to settle once. No write callback on this read.
    if (stillCurrent() && notice?.review && !previous?.review &&
        (!notice.progress || notice.progress.status === 'in-flight')) {
      await new Promise(resolve => setTimeout(resolve, 750))
      if (!stillCurrent()) return
      notice = await runOntologyPublishAction({ ...context, previous: notice, publish: null })
    }
    if (stillCurrent()) ontologyNotice.value = notice
  } finally {
    ontologyPublishing.value = false
  }
}

function startFlow(mode, targetId) {`],
    ['@click="openTargetAdd()"', unavailable],
    // The native component owns semantic publishing and no longer contains
    // the old configuration callback.
  ])
}
function targetActions(source) {
  // Target maintenance is not a batch operation. Keep the actual sync
  // shortcuts enabled, never redirect the trash icon to deleteRecord.
  return adapt(source, [
    ['@click="emit(\'indexes\')"', 'disabled'],
    [':disabled="testing"', 'disabled'],
    ['@click="emit(\'test\')"', ''],
    ['@click="emit(\'edit\')"', 'disabled'],
    ['@confirm="emit(\'delete\')"', 'disabled'],
    ['aria-label="删除目标"', 'disabled aria-label="删除目标"'],
    ...['查看索引维护状态', '测试连接', '编辑目标', '删除目标'].map(label =>
      ['title="' + label + '"', 'title="' + label + '（暂未接入）"']),
    ['.v2-target-icon-btn.is-primary {', '.v2-target-icon-btn:disabled { color: #94a3b8; cursor: not-allowed; }\n.v2-target-icon-btn.is-primary {'],
  ])
}

function targets(source) {
  return adapt(source, [
    ['const groups = computed', nativeTargetHelpers + 'const groups = computed'],
    ['<a-empty v-if="!targets.length && !loading"', '<a-alert v-if="!loading && !error && !targets.some(isNative)" type="info" show-icon message="OntoPlato 原生实例目标尚未注册" description="由管理员绑定项目的隔离库并核验连接。普通数据库目标不能替代原生目标。" class="v2-alert" /><a-empty v-if="!targets.length && !loading"'],
    ['{{ targetMeta(target).label }}', "{{ isNative(target) ? '原生实例' : targetMeta(target).label }}"],
    ['{{ targetEndpointText(target) }}', "{{ isNative(target) ? 'OntoPlato · 手动全量' : targetEndpointText(target) }}"],
    ['<template v-if="isDatabaseTarget(target)">', '<span v-if="isNative(target)" :title="nativeHint(target)">仅手动全量</span><template v-else-if="isDatabaseTarget(target)">'],
    ['<a-tag :color="targetStatus(target).color">', `<a-tag v-if="isNative(target)" :title="nativeHint(target)">{{ nativeReady(target) ? '已核验' : '未核验' }}</a-tag><a-tag v-else :color="targetStatus(target).color">`],
    [':show-data-sync="!isSemanticTarget(target)', ':show-data-sync="(!isNative(target) || nativeReady(target)) && !isSemanticTarget(target)'],
    ['@click="openAdd"', unavailable],
    ['@click="openAdd(\'smart_qa\')"', unavailable],
    ['@click="openMigrations(target)"', 'aria-disabled="true" title="暂未接入结构迁移记录"'],
    ['.target-compact-history {', '.target-compact-structure a[aria-disabled="true"] { color: #94a3b8; cursor: not-allowed; }\n.target-compact-history {'],
    // Structure review is readable. Do not dispatch migration or open an
    // unconnected editor when a preflight reports a problem.
    ["if (report?.status === 'upgrade_required' && !report.review?.length) return upgradeStructure(target)", ''],
    ["if (report?.status === 'unreachable') return openEdit(target)", ''],
    ['@click="handleStructureIssue(target, structureById[target.id])"',
      ':aria-disabled="structureById[target.id]?.status === \'upgrade_required\'" @click="structureById[target.id]?.status !== \'upgrade_required\' && handleStructureIssue(target, structureById[target.id])"'],
    // In narrow panes the original table drops two columns. Keep the
    // structure controls beside the type instead of losing their entry.
    // Header and records are separate grids: use the same structure track
    // as the wide layout, not an auto track sized by each row's text.
    ['minmax(0, 1fr) 102px 72px 136px', 'minmax(0, 1fr) 94px 76px 64px 148px'],
    ['.target-compact-structure {\n  display: flex;', '.target-compact-structure {\n  display: flex;\n  flex-wrap: wrap;'],
    ['.target-compact-head span:nth-child(4),', ''],
    ['.target-compact-endpoint,\n  .target-compact-structure {', '.target-compact-endpoint {'],
    ['.target-compact-row > .ant-tag {', '.target-compact-structure { grid-column: 2; grid-row: 2; justify-self: end; }\n  .target-compact-row > .ant-tag {'],
  ])
}

function retainBatchActions(source) {
  // The original narrow cards omit the table's delete action. Keep the
  // existing action and confirmation on the very same filtered batch.
  const action = source.match(/<a-popconfirm\b(?:(?!<\/a-popconfirm>)[\s\S])*?@confirm="deleteBatchRecord\(record\)"[\s\S]*?<\/a-popconfirm>/)?.[0]
  const detail = /<a-button [^>]*@click="openBatchDetail\(card\)"[^>]*>详情<\/a-button>/
  if (!action || !detail.test(source)) throw new Error('Review SyncRunsV2 batch actions')
  const cardAction = action.replace(/\brecord\b/g, 'card.batch').replace('v-if="', 'v-if="card.batch && ')
  return source.replace(detail, button => button + '\n' + cardAction)
}

// The native wizard calls a single-table endpoint in a loop. In the member
// each call is a separate platform intent, so send the selection once instead.
function apiCertification(source) {
  const start = source.indexOf('async function certifySelectedBindings() {')
  const end = source.indexOf('async function deletePolicy(record)', start)
  if (start < 0 || end < start || !source.slice(start, end).includes('for (const bindingId of form.resource_binding_ids)')) {
    throw new Error('Review native API certification before embedding it')
  }
  const batch = `async function certifySelectedBindings() {
  if (certifying.value || certifyingId.value || !form.resource_binding_ids.length) return
  const ids = [...form.resource_binding_ids]
  if (ids.length > 100) return message.warning('一次最多认证 100 张表，请分批选择')
  certifying.value = true
  try {
    const response = await api.application.certifyApiSourceBinding(ids[0], {
      project_id: Number(props.projectId), binding_ids: ids,
    })
    if (response?.cancelled) return
    const results = response?.results
    if (!Array.isArray(results) || results.length !== ids.length ||
        results.some((row, i) => row.id !== ids[i] || (!row.error && typeof row.certified !== 'boolean'))) {
      throw new Error('未返回完整认证结果，请刷新核对')
    }
    for (const row of results) {
      if (row.error) certifyErrors[row.id] = friendlyApiError(new Error(row.error))
      else delete certifyErrors[row.id]
    }
    await refresh()
    const passed = results.filter(row => row.certified).length
    const failed = results.filter(row => row.error).length
    const unsupported = ids.length - passed - failed
    if (passed === ids.length) message.success(passed + ' 张表的增量能力已认证')
    else message.warning('增量认证：' + passed + ' 张通过，' + unsupported + ' 张未通过' +
      (failed ? '，' + failed + ' 张请求失败，请查看对应表的提示' : ''), 8)
  } catch (error) {
    message.error(friendlyApiError(error))
  } finally {
    certifying.value = false
  }
}

`
  return adapt(source.slice(0, start) + batch + source.slice(end), [
    ['async function certifyBinding(binding) {', 'async function certifyBinding(binding) {\n  if (certifying.value || certifyingId.value) return'],
    ['await api.application.certifyApiSourceBinding(binding.id, { project_id: projectId })',
      'const result = await api.application.certifyApiSourceBinding(binding.id, { project_id: projectId })\n    if (result?.cancelled) return'],
    [':loading="certifyingId === binding.id"', ':loading="certifyingId === binding.id" :disabled="certifying || (certifyingId != null && certifyingId !== binding.id)"'],
    [':disabled="allSelectedCertified"', ':disabled="allSelectedCertified || certifyingId != null"'],
    ['function toggleBinding(bindingId, checked) {', 'function toggleBinding(bindingId, checked) {\n  if (certifying.value || certifyingId.value) return'],
  ])
}

export function embedSyncView(name, source) {
  if (name === 'ApiSourceSyncModal.vue') return apiCertification(source)
  if (name === 'pluginPermission.js') return adapt(source, [
    ['ref(readCachedPermissionSnapshot())', 'ref(null)'],
    ['const cached = readCachedPermissionSnapshot()', 'const cached = null'],
  ])
  if (name === 'project.js' && source.includes('resolveInitialProjectId')) return adapt(source, [
    ['ref(resolveInitialProjectId())', 'ref(null)'],
  ])
  if (name === 'FlowsV2.vue') source = adapt(source.replace(/function openAiDevelopment\(\) \{[\s\S]*?(?=function formatInterval)/, ''), [
    ['@click="openAiDevelopment"', unavailable],
    ['return !snapshot || snapshot.current_user?.is_superuser === true', 'return snapshot?.current_user?.is_superuser === true'],
    ['scriptExecution.overview(projectId.value).catch(() => null)', 'scriptExecution.overview(projectId.value)'],
  ])
  if (name === 'ScriptCodeEditor.vue') return adapt(source, [['editor.worker?worker', 'editor.worker?worker&inline']])
  if (name === 'ScriptEditorDrawer.vue') return adapt(source, [
    ['@click="generateDraft"', unavailable],
    [':disabled="!templateTargetType" @click="downloadTemplate"', unavailable],
  ])
  // Streaming SQL and archive downloads need a platform file channel.
  // Do not ship the standalone token/HTTP fallback even behind a disabled button.
  if (name === 'DataToolsV2.vue') source = adapt(source
    .replace(/<SqlExportProgressModal\s[\s\S]*?\/>/, ''), [
    ["import SqlExportProgressModal from './SqlExportProgressModal.vue'", ''],
    [':disabled="!sqlTargetId"', unavailable],
    ['api.application.getTargets(projectId.value).catch(() => null)', 'api.application.getTargets(projectId.value)'],
    ['<MetadataManagement v-else-if="singleTool === \'structure\'"', '<MetadataManagement :has-graph-target="targets.some(t => [\'m3\', \'onn\'].includes(t.target_type) && t.is_active !== false)" v-else-if="singleTool === \'structure\'"'],
  ])
  if (name === 'ManualExport.vue') return adapt(source
    .replace(/function downloadFile\([\s\S]*?(?=async function generateExport)/, '')
    .replace(/function handleDownload\([\s\S]*?(?=function isSchemaArtifact)/, '')
    .replace(/@click="(?:handleDownload|downloadArchive)\([^"]+"/g, 'title="当前面板未接入文件下载"')
    .replace(/:disabled="record.status !== 'completed'[^"]*"/g, 'disabled'), [
    ['pendingAutoDownloadIds.add(record.id)', ''],
    ['一键生成并下载', '生成 MQL 导出'],
    ['downloadArchive(record)', ''],
    ['完成后将自动下载', '可在历史中查询进度'],
  ])
  if (name === 'MetadataManagement.vue') return adapt(source, [
    ['const router = useRouter()', 'const embedded = defineProps({ hasGraphTarget: Boolean })\nconst router = useRouter()'],
    ['async function loadRemoteDataClasses() {', 'async function loadRemoteDataClasses() {\n  if (!embedded.hasGraphTarget) return'],
    [':disabled="!hasChanges"', ':disabled="!hasChanges || !embedded.hasGraphTarget" :title="embedded.hasGraphTarget ? undefined : \'请先配置 ONN / M3 目标\'"'],
    ['const url = `/api/v1/application/ontology-sync/operations/${record.id}/preview-file?project_id=${projectId}`',
      "if (!record.preview_text) return message.warning('没有可下载的预览内容')\n  const url = URL.createObjectURL(new Blob([record.preview_text], { type: 'text/plain' }))"],
    ['a.href = url', 'a.href = url; setTimeout(() => URL.revokeObjectURL(url), 1000)'],
  ])
  if (name === 'NamespaceManagement.vue') return adapt(source,
    ['openImport', 'doSyncM3(ns)', 'doSetDefault(ns)', 'doBlueGreen(ns)', 'openEdit(ns)', 'doClearData(ns)', 'doDelete(ns)']
      .map(handler => ['@click="' + handler + '"', unavailable]))
  if (name === 'SmartQaJsonRuleSync.vue') return adapt(source, [
    [" || localStorage.getItem('currentProjectId')", ''],
    ['@click="inspectExternalUpdates"', unavailable],
    ['@click="applyExternalUpdates"', unavailable],
  ])
  if (name === 'MQLImport.vue') return adapt(source, [['@click="doExecute"', unavailable]])
  if (name === 'SmartQaSemanticSync.vue') return adapt(source, [
    [" || Number(localStorage.getItem('currentProjectId') || 0)", ''],
  ])
  if (name === 'TargetActions.vue') return targetActions(source)
  if (!inlineViews.has(name)) return source
  if (name === 'SyncV2Layout.vue') source = nativeShell(source)
  if (name === 'StartSyncV2.vue') source = overview(source)
  if (name === 'TargetsV2.vue') source = targets(source.replaceAll('\r\n', '\n'))
  if (name === 'SyncRunsV2.vue') source = adapt(retainBatchActions(source.replaceAll('\r\n', '\n')), [
    ['Number(syncSummary.value.active_count || 0)\n  + Number(syncSummary.value.execution_active_count || 0)', "syncSummary.value.taskCounts?.active ?? '待核对'"],
    ['Number(syncSummary.value.failed_count || 0)\n  + Number(syncSummary.value.execution_failed_count || 0)', "syncSummary.value.taskCounts?.failed ?? '待核对'"],
    ['async function loadApiDispatches()', "const apiError = ref(false), flowError = ref(false)\nasync function loadApiDispatches()"],
    ['count: apiDispatches.value.length', "count: apiError.value ? '读取失败' : apiDispatches.value.length"],
    ['count: flowTasks.value.length', "count: flowError.value ? '读取失败' : flowTasks.value.length"],
    ['apiDispatches.value = Array.isArray(data.items)', "if (!Array.isArray(data.items)) throw Error('API 派发不可用')\n    apiError.value = false\n    apiDispatches.value = Array.isArray(data.items)"],
    ['flowTasks.value = Array.isArray(overview.tasks)', "if (!Array.isArray(overview.tasks)) throw Error('编排记录不可用')\n    flowError.value = false\n    flowTasks.value = Array.isArray(overview.tasks)"],
    ['} catch {\n    apiDispatches.value = []', '} catch {\n    apiError.value = true'],
    ['} catch {\n    flowTasks.value = []', '} catch {\n    flowError.value = true'],
    // A dispatch and its associated batch have separate owners. Never cascade.
    ['删除这条 API 派发记录及对应同步批次？已写入目标的数据不会删除。', '仅删除这条 API 派发记录？保留同步批次和目标数据。'],
    ['    if (record.release_batch_id) {\n      await api.application.deleteReleaseBatch(projectId.value, record.release_batch_id)\n    }', ''],
  ])
  if (name === 'SyncWizardV2.vue') source = adapt(source, [
    ['const selectedTargetId = ref(null)', nativeTargetHelpers + 'const selectedTargetId = ref(null)\nconst nativeSelected = computed(() => isNative(selectedTarget.value))'],
    ['const plugin = candidateTargets.value.filter(item =>', 'const native = candidateTargets.value.filter(isNative)\n  const plugin = candidateTargets.value.filter(item => !isNative(item) &&'],
    ["{ key: 'plugin', label:", "{ key: 'native', label: 'OntoPlato 原生实例', items: native },\n    { key: 'plugin', label:"],
    ['{{ targetMeta(target).label }}', "{{ isNative(target) ? '原生实例' : targetMeta(target).label }}"],
    ['{{ targetEndpointText(target) }}', '{{ isNative(target) ? nativeHint(target) : targetEndpointText(target) }}'],
    ['pool.find(item => item.is_primary) || pool[0]', 'pool.find(item => item.is_primary && !isNative(item)) || pool.find(item => !isNative(item))'],
    ['pool.find(item => !isTargetBlocked(item))', 'pool.find(item => !isNative(item) && !isTargetBlocked(item))'],
    ['return isDatabaseTarget(target) && blockedStatuses', 'if (isNative(target)) return !nativeReady(target)\n  return isDatabaseTarget(target) && blockedStatuses'],
    ['function structureHint(target) {', 'function structureHint(target) {\n  if (isNative(target)) return nativeHint(target)'],
    ['isTargetBlocked(target) ? openStructureReview(target)', 'isTargetBlocked(target) && !isNative(target) ? openStructureReview(target)'],
    ['class="v2-target-card-review-link"', 'v-if="!isNative(target)" class="v2-target-card-review-link"'],
    ['value: row.id, label:', 'value: row.id, status: row.status, label:'],
    [':options="releaseOptions"', `:options="nativeSelected ? releaseOptions.filter(r => r.status === 'published') : releaseOptions"`],
    ['placeholder="使用最新正式版"', `:placeholder="nativeSelected ? '请指定已发布版本' : '使用最新正式版'"`],
    ['current === 0 ? !selectedTargetId :', `current === 0 ? !selectedTargetId || (nativeSelected && (!nativeReady(selectedTarget) || !releaseOptions.some(r => r.status === 'published' && r.value === releaseCandidateId))) :`],
    ['<div class="v2-scope-actions">', '<div v-if="!nativeSelected" class="v2-scope-actions">'],
    [':disabled="item.syncable === false"', ':disabled="nativeSelected || item.syncable === false"'],
    ['<div class="v2-run-mode">', '<div v-if="nativeSelected" class="v2-run-mode">仅允许手动全量派发到已核验的隔离目标。</div><div v-else class="v2-run-mode">'],
    ['sync_mode: syncMode.value', "sync_mode: nativeSelected.value ? 'full' : syncMode.value"],
    ["syncMode === 'full' ?", "nativeSelected || syncMode === 'full' ?"],
    ['selected_classes: isSemantic.value ? []', 'selected_classes: isSemantic.value || nativeSelected.value ? []'],
    ['&& checkedScopeKey.value === scopeKey()', "&& (!nativeSelected.value || (nativeReady(selectedTarget.value) && releaseCandidateId.value === preflight.value.release_candidate_id))\n  && checkedScopeKey.value === scopeKey()"],
    ['@click="openTargetManager"', unavailable],
  ])
  return source.replace(/@media\s*(?=\(\s*max-width\s*:)/g, '@container gewu-sync ')
}
