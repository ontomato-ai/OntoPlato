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
    ['<h2>数据同步</h2>', '<h2>发布与同步</h2>'],
    ['<article class="v2-task-card v2-task-card--data">', `        <article class="v2-task-card v2-task-card--ontology">
          <div class="v2-task-head">
            <span class="v2-task-icon">◎</span>
            <div>
              <h3>发布本体到 OntoPlato</h3>
              <span v-if="ontologyPreview?.plan?.kind === 'noop'" class="v2-task-state">当前无结构差异</span>
              <span v-else-if="ontologyPreview?.plan?.kind === 'blocked'" class="v2-task-state">待核对，未写入</span>
              <span v-else-if="ontologyModelsError" class="v2-task-state">本体列表读取失败</span>\n              <span v-else-if="!ontologyModels.length && ontologyModelsLoaded" class="v2-task-state">暂无本体工作稿</span>
            </div>
          </div>
          <p class="v2-task-desc">只把当前明确选中的本体工作稿中的对象、属性、关系发布到 OntoPlato 正式定义；不创建同步任务、不建表、不写业务数据，也不发布问数语义。</p>
          <div v-if="ontologyModels.length" class="v2-platform-target">
            <strong>发布本体</strong>
            <a-select v-if="ontologyModels.length > 1" v-model:value="ontologyChoice" aria-label="要发布的本体"
              :options="ontologyChoices" :disabled="ontologyPublishing || loading" placeholder="请选择本次发布的本体" />
            <span v-else>{{ ontologyChoices[0].label }}</span>
          </div>
          <p v-if="ontologyModelsError" class="v2-task-warn">本体列表读取失败，请刷新后重试；未写入任何内容。</p>\n          <p v-if="ontologyPreview?.summary" class="v2-task-desc">{{ ontologyPreview.summary }}</p>
          <p v-if="ontologyPreview?.counts" class="v2-task-desc">差异：新增 {{ ontologyDiffCounts.added }} · 修改 {{ ontologyDiffCounts.modified }} · 删除 {{ ontologyDiffCounts.removed }} · 未归属 {{ ontologyDiffCounts.unattributed }} · 约束未知 {{ ontologyDiffCounts.constraintsUnknown }}</p>
          <p v-if="ontologyPreview?.publishPlan?.mode === 'staged' || ontologyPreview?.activePublish" class="v2-task-desc">分步发布可能部分生效：已完成 {{ ontologyPreview?.activePublish?.completedCount ?? 0 }}/{{ ontologyPreview?.activePublish?.totalCount ?? ontologyPreview?.publishPlan?.steps?.length ?? 0 }} 步；平台没有原子回滚，未知步骤不会自动重放。</p>
          <p v-if="ontologyPreview?.publishPlan?.hash" class="v2-task-desc">计划哈希 {{ ontologyPreview.publishPlan.hash.slice(0, 12) }} · 平台定义摘要 {{ ontologyPreview.platform?.digest?.slice(0, 12) }}（非平台版本令牌）</p>
          <p v-if="ontologyPreview?.activePublish?.pendingStepIds?.length" class="v2-task-desc">未完成步骤 {{ ontologyPreview.activePublish.pendingStepIds.length }} 项 · 未知步骤 {{ ontologyPreview.activePublish.unknownStepIds?.length ?? 0 }} 项 · 失败步骤 {{ ontologyPreview.activePublish.failedStepId || '无' }}</p>
          <p v-if="ontologyPreview?.activePublish?.resumeBlocker?.message" class="v2-task-warn">{{ ontologyPreview.activePublish.resumeBlocker.message }}</p>
          <p v-if="ontologyPreview?.activePublish?.lastError" class="v2-task-warn">{{ ontologyPreview.activePublish.lastError.message }}</p>
          <p v-for="item in (ontologyPreview?.limitations || [])" :key="item" class="v2-task-desc">{{ item }}</p>
          <p v-for="item in (ontologyPreview?.blockers || [])" :key="item.code + item.message" class="v2-task-warn">{{ item.message }}</p>
          <div class="v2-task-footer">
            <a-button :loading="ontologyPublishing" :disabled="loading || binding || !ontologyPreview?.activePublish?.canResume" @click="publishPlatformOntologyDefinition('resume', ontologyPreview.activePublish.planHash)">继续分步发布</a-button>
            <a-button :disabled="loading || binding || ontologyPublishing || !ontologyChoice" @click="checkPlatformOntologyPlan">核对</a-button>
            <a-button danger :loading="ontologyPublishing" :disabled="loading || binding || !ontologyPreview?.activePublish?.canStop" @click="publishPlatformOntologyDefinition('stop', ontologyPreview.activePublish.planHash)">停止分步发布</a-button>
            <a-button type="primary" :loading="ontologyPublishing" :disabled="loading || binding || !ontologyChoice" @click="publishPlatformOntologyDefinition">发布本体到 OntoPlato</a-button>
          </div>
        </article>

        <article class="v2-task-card v2-task-card--data">`],
    ['<h3>问数语义发布</h3>', '<h3>发布问数语义到 OntoPlato</h3>'],
    ['    <div v-if="targets.length" class="v2-overview-meta">', '    <a-alert v-if="ontologyNotice" :type="ontologyNotice.type" show-icon closable :message="ontologyNotice.message" class="v2-alert" @close="ontologyNotice = null" />\n\n    <div v-if="targets.length" class="v2-overview-meta">'],
    ['import api from \'@/api\'', 'import api from \'@/api\'\nimport request from \'@/utils/request\''],
    ['const semanticPublishing = ref(false)', `const semanticPublishing = ref(false)
const ontologyPublishing = ref(false)
const ontologyNotice = ref(null)
const ontologyPreview = ref(null)
const ontologyModels = ref([])
const ontologyModelsLoaded = ref(false)\nconst ontologyModelsError = ref(false)
const ontologyChoice = ref(undefined)
let ontologyPublishContextEpoch = 0
watch(ontologyChoice, () => { ontologyPublishContextEpoch += 1; ontologyPreview.value = null; ontologyNotice.value = null })
const ontologyChoices = computed(() => ontologyModels.value.map(row => ({
  value: String(row.id),
  label: String(row.name || row.namespace || ('本体模型 ' + row.id)),
})))
const ontologyDiffCounts = computed(() => {
  const counts = ontologyPreview.value?.counts || {}
  return {
    added: Number(counts.added || 0), modified: Number(counts.modified || 0),
    removed: Number(counts.removed || 0), unattributed: Number(counts.unattributed || 0),
    constraintsUnknown: Number(counts.constraintsUnknown || 0),
  }
})`],
    ['const [targetRows, platform] = await Promise.all([', `const [targetRows, platform, ontologyRows] = await Promise.all([`],
    ['      api.application.getPlatformTargets(project).then(unwrap).catch(() => {', `      api.application.getPlatformTargets(project).then(unwrap).catch(() => {`],
    ["        return null\n      }),\n    ])", `        return null\n      }),
      request({ url: '/v1/ontology/', method: 'GET', projectId: project }).then(unwrap).then(rows => { ontologyModelsError.value = false; return rows }).catch(() => { ontologyModelsError.value = true; return null }),
    ])`],
    ['    platformItems.value = Array.isArray(platform?.items) ? platform.items : []', `    platformItems.value = Array.isArray(platform?.items) ? platform.items : []
    ontologyModels.value = Array.isArray(ontologyRows) ? ontologyRows : []
    ontologyModelsLoaded.value = !ontologyModelsError.value
    if (ontologyModels.value.length === 1) ontologyChoice.value = String(ontologyModels.value[0].id)
    else if (!ontologyModels.value.some(row => String(row.id) === String(ontologyChoice.value))) ontologyChoice.value = undefined`],
    ['function startFlow(mode, targetId) {', `async function publishPlatformOntologyDefinition(action = 'start', planId = '') {
  if (action && typeof action === 'object') action = 'start'
  if (ontologyPublishing.value || loading.value || binding.value || !projectId.value) return
  const ontologyId = Number(ontologyChoice.value || 0)
  if (!Number.isSafeInteger(ontologyId) || ontologyId <= 0) {
    ontologyNotice.value = { type: 'warning', message: '请先明确选择要发布的本体工作稿；未写入任何内容。' }
    return
  }
  if (!['start', 'resume', 'stop'].includes(action)) {
    ontologyNotice.value = { type: 'error', message: '分步发布动作无法识别，未写入任何内容。' }
    return
  }
  const project = projectId.value
  const epoch = ++ontologyPublishContextEpoch
  const stillCurrent = () => !disposed && project === projectId.value && String(ontologyChoice.value) === String(ontologyId) && epoch === ontologyPublishContextEpoch
  ontologyPublishing.value = true
  error.value = ''
  ontologyNotice.value = null
  if (action === 'start') ontologyPreview.value = null
  try {
    const result = unwrap(await request({
      url: '/v1/ontology/publish-platform', method: 'POST', projectId,
      params: { project_id: project }, data: { project_id: project, ontology_id: ontologyId, action, ...(planId ? { plan_id: planId } : {}) }, silentError: true,
      context: stillCurrent,
    }))
    if (!stillCurrent()) return
    ontologyPreview.value = result?.preview || null
    if (result?.status === 'blocked' || result?.blocked) {
      ontologyNotice.value = { type: 'warning', message: result?.blocker?.message || result?.preview?.blocker?.message || '当前差异不在安全写入范围内，未写入任何内容。' }
      return
    }
    if (result?.status === 'noop' || result?.status === 'already_synchronized') {
      ontologyNotice.value = { type: 'info', message: result?.message || result?.result?.message || '平台状态已匹配，本次未写入，也不建立归属；请只读核对。' }
      return
    }
    if (result?.status === 'stopped') {
      ontologyNotice.value = { type: 'info', message: result?.message || '分步发布已停止，已完成部分可能已经生效；未完成部分不会自动继续。' }
      return
    }
    if (result?.status === 'needs_review' || result?.status === 'partial') {
      ontologyNotice.value = { type: 'warning', message: result?.warning?.message || '分步发布仅部分完成，平台可能已部分生效；请核对后再决定继续或停止。' }
      return
    }
    if (result?.status === 'executed' && result?.result?.verification?.complete === true && result?.result?.planState?.status === 'completed' && result?.result?.attribution?.attributable === true) {
      ontologyNotice.value = { type: 'success', message: result?.result?.message || '分步发布已完成并逐步骤同源回读一致；约束和平台版本令牌不在可核对范围。' }
      return
    }
    ontologyNotice.value = { type: 'warning', message: '未收到完整、可归因且逐步骤同源回读一致的发布回执，请核对已完成范围，不要重复提交。' }
  } catch (error) {
    if (!stillCurrent()) return
    const contextChanged = error?.code === 'PLATFORM_ONTOLOGY_CONTEXT_CHANGED'
    const contextChangedAfterDispatch = error?.code === 'PLATFORM_ONTOLOGY_CONTEXT_CHANGED_AFTER_DISPATCH'
    const outcomeUnknown = error?.outcomeKind === 'unknown' || String(error?.code || '').includes('OUTCOME_UNKNOWN')
    try {
      const preview = unwrap(await request({
        url: '/v1/ontology/publish-platform', method: 'GET', projectId,
        params: { project_id: project, ontology_id: ontologyId }, silentError: true, context: stillCurrent,
      }))
      if (stillCurrent()) ontologyPreview.value = preview || null
    } catch {}
    if (!stillCurrent()) return
    ontologyNotice.value = { type: 'error', message: contextChangedAfterDispatch
      ? '写入调用已返回但当前本体或页面上下文已经切换；旧结果不会应用到新页面，也不能证明没有写入。请回到原上下文只读核对，不要重复提交。'
      : contextChanged
        ? '当前本体已切换，旧预检没有发起确认或写入；请重新核对当前本体。'
        : outcomeUnknown
          ? '本步骤写入结果未知，平台可能仍在执行或延迟生效。请先只读核对完成范围；系统不会自动重试，未核实前不能继续。'
          : '发布未完成。请核对当前差异、已完成步骤和平台正式本体；若结果未知，请先回读核对，不要重复提交。' }
  } finally {
    ontologyPublishing.value = false
  }
}
async function checkPlatformOntologyPlan() {
  if (ontologyPublishing.value || loading.value || binding.value || !projectId.value) return
  const ontologyId = Number(ontologyChoice.value || 0)
  if (!Number.isSafeInteger(ontologyId) || ontologyId <= 0) {
    ontologyNotice.value = { type: 'warning', message: '请先明确选择要核对的本体工作稿；未写入任何内容。' }
    return
  }
  const project = projectId.value
  const epoch = ++ontologyPublishContextEpoch
  const stillCurrent = () => !disposed && project === projectId.value && String(ontologyChoice.value) === String(ontologyId) && epoch === ontologyPublishContextEpoch
  ontologyPublishing.value = true
  ontologyNotice.value = null
  try {
    const preview = unwrap(await request({
      url: '/v1/ontology/publish-platform', method: 'GET', projectId,
      params: { project_id: project, ontology_id: ontologyId }, silentError: true, context: stillCurrent,
    }))
    if (!stillCurrent()) return
    ontologyPreview.value = preview || null
    if (preview?.blocker) ontologyNotice.value = { type: 'warning', message: preview.blocker.message }
  } catch {
    if (stillCurrent()) ontologyNotice.value = { type: 'error', message: '核对失败，未写入任何内容；请稍后重试只读核对。' }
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
    ['@click="openTargetManager"', unavailable],
  ])
  return source.replace(/@media\s*(?=\(\s*max-width\s*:)/g, '@container gewu-sync ')
}
