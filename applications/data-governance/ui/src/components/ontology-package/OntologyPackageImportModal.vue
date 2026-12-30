<template>
  <a-modal :open="open" :title="$t('导入本体迁移包')" :width="720" :footer="null" @cancel="handleCancel">
    <div class="pkg-modal">
      <div class="pkg-card pkg-guide">
        <InfoCircleOutlined />
        <div>
          <strong>{{ $t('把本体模型、数据来源与映射迁移到目标环境') }}</strong>
          <div class="pkg-note">{{ $t('文件来自「本体模型 → 导出本体迁移包」，支持 .dgpkg / .dgpkg.enc。导入后先重建，再到发布检查确认。') }}</div>
        </div>
      </div>

      <template v-if="attempt">
        <div class="pkg-card" role="status" aria-live="polite">
          <div class="pkg-card-title"><LoadingOutlined v-if="isPolling" /> {{ phaseTitle }}</div>
          <div class="pkg-note">{{ phaseDescription }}</div>
          <div v-if="run?.import_run_id" class="pkg-note">{{ $t('导入作业') }}：{{ run.import_run_id }}</div>
          <div v-if="run?.post_import_compile?.task_id" class="pkg-note">{{ $t('重建任务') }}：{{ run.post_import_compile.task_id }}</div>
          <div v-if="summaryText" class="pkg-note">{{ summaryText }}</div>
        </div>
        <div v-if="queryError" class="pkg-warn">{{ queryError }}</div>
        <div v-if="importError" class="pkg-error">{{ importError }}</div>
        <div v-if="refillNames.length" class="pkg-warn">{{ $t('需要补填连接凭据') }}：{{ refillNames.join('、') }}</div>
        <div v-if="warnings.length" class="pkg-warn"><div v-for="(warning, index) in warnings" :key="index">{{ warning }}</div></div>
      </template>

      <template v-else>
        <div v-if="canImportToCurrentProject" class="pkg-field">
          <div class="pkg-field-label">{{ $t('导入到') }}</div>
          <a-radio-group v-model:value="importMode" button-style="solid" :disabled="inspecting">
            <a-radio-button value="add_model">{{ $t('当前项目新增模型') }}</a-radio-button>
            <a-radio-button value="new_project">{{ $t('新建项目') }}</a-radio-button>
          </a-radio-group>
          <div class="pkg-note">{{ importMode === 'add_model'
            ? $t('在「{0}」中新增模型，不覆盖已有模型，当前活动模型保持不变。', [currentProjectName || $t('当前项目')])
            : $t('创建新项目，同名项目会自动加序号。') }}</div>
        </div>
        <div class="pkg-field">
          <div class="pkg-field-label">{{ $t('迁移包文件') }}</div>
          <div class="pkg-inline">
            <input ref="fileInputRef" type="file" accept=".dgpkg,.enc,application/octet-stream,application/zip" class="pkg-file-input" @change="handleFileChange" />
            <a-button :disabled="inspecting" @click="fileInputRef?.click()">{{ $t('选择文件') }}</a-button>
            <span class="pkg-file-name">{{ file?.name || $t('未选择文件') }}</span>
          </div>
        </div>
        <div v-if="needsPassword" class="pkg-field">
          <div class="pkg-field-label">{{ $t('包口令') }}</div>
          <div class="pkg-inline">
            <a-input-password v-model:value="password" autocomplete="off" :placeholder="$t('请输入导出时设置的口令')" @press-enter="refreshInspect" />
            <a-button :loading="inspecting" @click="refreshInspect">{{ $t('读取包信息') }}</a-button>
          </div>
        </div>
        <div v-if="inspectError" class="pkg-error">{{ inspectError }}</div>
        <div v-if="importError" class="pkg-error">{{ importError }}</div>
        <a-spin v-if="inspecting" />
        <template v-if="info && !info.needs_password">
          <div class="pkg-card">
            <div class="pkg-card-title">{{ $t('包信息') }}</div>
            <div class="pkg-grid">
              <span>{{ $t('来源项目') }}</span><span>{{ safePackageText(info.source?.project_name) || '-' }}</span>
              <span>{{ $t('本体命名空间') }}</span><span>{{ safePackageText(info.source?.ontology_namespace) || '-' }}</span>
              <span>{{ $t('导出时间') }}</span><span>{{ info.producer?.exported_at || '-' }}</span>
              <span>{{ $t('契约版本') }}</span><span>{{ info.contract_version || '-' }} <a-tag v-if="info.encrypted" color="blue">{{ $t('已加密') }}</a-tag></span>
            </div>
            <div class="pkg-counts"><span v-for="item in countItems" :key="item.key">{{ item.label }} {{ item.value }}</span></div>
            <div v-if="info.ignored_sections?.length" class="pkg-note">{{ $t('未知分区将忽略') }}：{{ info.ignored_sections.join('、') }}</div>
            <div v-if="info.compatible === false" class="pkg-error">{{ safePackageText(info.compatibility_reason) }}</div>
          </div>
          <div v-if="importMode === 'new_project'" class="pkg-field">
            <div class="pkg-field-label">{{ $t('项目名称') }}</div>
            <a-input v-model:value="projectName" :placeholder="info.suggested_project_name || $t('导入项目')" />
          </div>
          <div class="pkg-field">
            <div class="pkg-field-label">{{ $t('导入内容') }}</div>
            <div class="pkg-note">{{ $t('本体模型为必选。勾选数据行、表结构或资源时自动带上数据来源定义；取消定义会同步取消依赖分区。') }}</div>
            <div class="pkg-section-list">
              <label v-for="section in sectionOptions" :key="section.key" class="pkg-section-item">
                <a-checkbox :checked="selectedSections.includes(section.key)" :disabled="section.required || section.unavailable" @change="event => toggleSection(section.key, event)" />
                <span>{{ section.label }}{{ section.required ? $t('（必选）') : '' }}</span>
              </label>
            </div>
            <div v-if="dependencyErrors.length" class="pkg-error">{{ $t('选中分区缺少必要依赖，请重新选择完整数据来源分区或取消依赖项。') }}</div>
            <div class="pkg-note">{{ $t('不导入数据来源时，相关映射以未解析状态保留，需要在目标环境重新绑定。') }}</div>
          </div>
        </template>
      </template>

      <div v-if="sourceRows.length" class="pkg-field">
        <div class="pkg-field-label">{{ $t('逐源数据完整性与就绪情况') }}</div>
        <div v-for="source in sourceRows" :key="source.key" class="pkg-card">
          <strong>{{ source.name }}</strong>
          <div class="pkg-counts"><a-tag>{{ dataModeLabel(source.dataMode) }}</a-tag><a-tag>{{ $t('完整性') }}：{{ source.completeness }}</a-tag><a-tag>{{ $t('就绪') }}：{{ readinessLabel(source.readiness) }}</a-tag><a-tag v-if="source.needsRefill" color="orange">{{ $t('待补填凭据') }}</a-tag></div>
          <div v-if="source.readiness === 'needs_data'" class="pkg-note">
            {{ $t('本次只迁移了表结构，请补充业务行后再预览数据。') }}
          </div>
          <div v-for="(warning, index) in source.warnings" :key="index" class="pkg-note">{{ warning }}</div>
        </div>
      </div>
      <div class="pkg-actions">
        <template v-if="attempt">
          <a-button :loading="checking" @click="checkRun">{{ $t('查询进度') }}</a-button>
          <a-button v-if="phase === 'confirming'" :loading="importing" :disabled="checking" @click="resumeSubmission">{{ $t('使用原标识恢复提交') }}</a-button>
          <a-button v-if="phase === 'needs_action'" :loading="retrying" @click="retryRebuild">{{ $t('重试重建') }}</a-button>
          <a-button v-if="!isPolling && !checking" @click="restart">{{ $t('重新开始导入') }}</a-button>
          <a-button v-if="run?.project_id" type="primary" @click="openImportedProject">{{ phase === 'rebuilt' ? $t('进入项目查看发布检查') : $t('进入项目处理') }}</a-button>
          <a-button @click="handleCancel">{{ $t('关闭') }}</a-button>
        </template>
        <template v-else>
          <a-button @click="handleCancel">{{ $t('取消') }}</a-button>
          <a-button type="primary" :disabled="!canImport" :loading="importing" @click="handleImport">{{ importMode === 'add_model' ? $t('新增导入模型') : $t('导入并新建项目') }}</a-button>
        </template>
      </div>
    </div>
  </a-modal>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { InfoCircleOutlined, LoadingOutlined } from '@ant-design/icons-vue'
import { ontologyPackageImport } from '@/api/ontologyPackageImport.js'
import { createImportAttempt, importPhase, isUncertainImportSubmit, missingImportDependencies, safePackageText, sectionDependencies, selectImportSections, sourceReadinessRows } from './importState.js'
import { t } from '@/i18n'

const props = defineProps({ open: { type: Boolean, default: false }, currentProjectId: { type: [Number, String], default: 0 }, currentProjectName: { type: String, default: '' } })
const emit = defineEmits(['update:open', 'imported'])
const fileInputRef = ref(null)
const file = ref(null)
const password = ref('')
const projectName = ref('')
const importMode = ref('new_project')
const info = ref(null)
const inspecting = ref(false)
const importing = ref(false)
const checking = ref(false)
const retrying = ref(false)
const attempt = ref(null)
const run = ref(null)
const selectedSections = ref([])
const inspectError = ref('')
const importError = ref('')
const queryError = ref('')
const uncertain = ref(false)
let pollTimer = null
let generation = 0
let disposed = false
const labels = {
  'ontology.meta': t('本体元信息'), 'ontology.model': t('本体模型'), 'ontology.layout': t('画布布局'),
  'datasources.definitions': t('数据来源定义'), 'datasources.schemas': t('数据来源表结构'), 'datasources.api_resources': t('API 资源（导入后重新验证）'),
  'datasources.assets': t('物理资产目录'), 'datasources.files': t('文件原件'), 'datasources.rows': t('文件业务行'), 'datasources.credentials': t('连接凭据'),
  'mappings.field': t('字段映射'), 'mappings.bundles': t('数据映射包'), 'business.questions': t('业务问题'),
  'business.question_validations': t('业务问题验证结果'), 'analytics.semantics': t('问数语义'),
}
const canImportToCurrentProject = computed(() => Number(props.currentProjectId) > 0)
const needsPassword = computed(() => info.value?.needs_password || /\.enc$/i.test(file.value?.name || ''))
const sectionOptions = computed(() => {
  const available = new Set((info.value?.sections || []).map(item => item.key))
  const dependencies = sectionDependencies(info.value || {})
  return (info.value?.sections || []).filter(item => item.known !== false && labels[item.key]).map(item => ({ ...item,
    label: labels[item.key], required: ['ontology.meta', 'ontology.model'].includes(item.key),
    unavailable: (dependencies[item.key] || []).some(key => !available.has(key)),
  }))
})
const dependencyErrors = computed(() => missingImportDependencies(selectedSections.value, info.value || {}))
const canImport = computed(() => Boolean(file.value && info.value?.can_import && !inspecting.value && !attempt.value && !dependencyErrors.value.length && (!needsPassword.value || password.value.trim()) && (importMode.value !== 'add_model' || canImportToCurrentProject.value)))
const phase = computed(() => importPhase(run.value))
const isPolling = computed(() => Boolean(attempt.value && !importError.value && !['needs_action', 'rebuilt'].includes(phase.value)))
const phaseTitle = computed(() => ({ confirming: t('正在确认导入提交结果'), committed: t('导入已提交 · 等待重建'), rebuilding: t('导入已提交 · 重建中'), needs_action: t('导入已提交 · 待处理'), rebuilt: t('重建完成 · 可前往发布检查') })[phase.value])
const phaseDescription = computed(() => ({ confirming: t('保留本次导入标识，正在查询原请求结果。超时不代表失败，请勿重新上传创建重复项目。'), committed: t('模型及所选内容已提交，后台将继续重建映射规则与校验。'), rebuilding: t('后台正在重建映射规则与样本校验，请等待作业结果。'), needs_action: t('导入内容已保留。请查看数据来源凭据、完整性及映射问题，处理后可重试重建。'), rebuilt: t('重建已完成；是否可发布仍以项目内的发布检查结论为准。') })[phase.value])
const sourceRows = computed(() => sourceReadinessRows(run.value || info.value || {}))
const warnings = computed(() => (Array.isArray(run.value?.warnings) ? run.value.warnings : []).map(safePackageText).filter(Boolean))
const refillNames = computed(() => (Array.isArray(run.value?.needs_refill) ? run.value.needs_refill : []).map(item => safePackageText(item.name || item.datasource_ref)).filter(Boolean))
const summaryText = computed(() => {
  const summary = run.value?.post_import_compile?.summary || {}
  return [['compiled_count', t('已编译')], ['rejected_count', t('待处理')]].filter(([key]) => Number.isFinite(summary[key])).map(([key, label]) => `${label} ${summary[key]}`).join(' · ')
})
const countItems = computed(() => [['classes', t('对象')], ['relationships', t('关系')], ['datasources', t('数据来源')], ['mapping_definitions', t('字段映射')], ['files', t('原件')]].filter(([key]) => info.value?.counts?.[key] !== undefined).map(([key, label]) => ({ key, label, value: info.value.counts[key] })))
function dataModeLabel(value) { return ({ full_snapshot: t('完整快照'), schema_only: t('仅结构'), reference_only: t('仅引用'), original_only: t('仅原件，待物化'), unknown: t('数据模式未声明') })[value] || safePackageText(value) }
function readinessLabel(value) { return ({ ready: t('就绪'), needs_refill: t('待补填'), needs_data: t('待补充业务行'), needs_action: t('待处理'), unknown: t('未确认'), not_ready: t('未就绪') })[value] || safePackageText(value) }
function stopPoll() { if (pollTimer) clearTimeout(pollTimer); pollTimer = null }
function schedulePoll() { stopPoll(); if (!disposed && isPolling.value) pollTimer = setTimeout(checkRun, 5000) }
watch(() => props.open, value => {
  if (value && !attempt.value && !file.value) importMode.value = canImportToCurrentProject.value ? 'add_model' : 'new_project'
  if (value && attempt.value) checkRun()
}, { immediate: true })
onBeforeUnmount(() => { disposed = true; stopPoll(); generation++ })
function toggleSection(key, event) { selectedSections.value = selectImportSections(selectedSections.value, key, Boolean(event?.target?.checked), info.value || {}) }
async function handleFileChange(event) {
  const picked = event?.target?.files?.[0]
  if (!picked || attempt.value) return
  file.value = picked; password.value = ''; info.value = null; selectedSections.value = []; importError.value = ''
  await refreshInspect()
}
async function refreshInspect() {
  if (!file.value || attempt.value || inspecting.value) return
  const currentGeneration = ++generation
  inspecting.value = true; inspectError.value = ''; info.value = null
  try {
    const response = await ontologyPackageImport.inspect(file.value, password.value.trim())
    if (currentGeneration !== generation) return
    info.value = response?.data ?? response
    projectName.value = info.value?.suggested_project_name || ''
    selectedSections.value = sectionOptions.value.filter(item => !item.unavailable).map(item => item.key)
  } catch { inspectError.value = t('读取迁移包失败，请检查包格式和口令后重试。') }
  finally { inspecting.value = false }
}
function acceptRun(response) {
  run.value = response?.data ?? response
  uncertain.value = false; queryError.value = ''; importError.value = ''
  schedulePoll()
}
async function handleImport() {
  if (!canImport.value || importing.value) return
  attempt.value = createImportAttempt(file.value, { packagePassword: password.value.trim(), projectName: importMode.value === 'new_project' ? projectName.value.trim() : '', targetProjectId: importMode.value === 'add_model' ? Number(props.currentProjectId) : 0, mode: importMode.value, sections: [...new Set(['ontology.meta', 'ontology.model', ...selectedSections.value])].sort().join(',') })
  importing.value = true; importError.value = ''
  try { acceptRun(await ontologyPackageImport.submit(attempt.value)) }
  catch (error) {
    // 仅无响应及网关失败视为结果不确定；明确 500 已返回错误，不再自动轮询。
    uncertain.value = isUncertainImportSubmit(error)
    if (uncertain.value) {
      queryError.value = t('连接中断，正在查询原导入请求。请保留此窗口或稍后重新打开查看。')
    } else {
      const errorType = String(error?.response?.data?.error_type || '').slice(0, 80)
      importError.value = errorType
        ? t('导入提交失败（服务端错误 {0}），本次导入标识已保留，可查询进度或使用原标识恢复提交。', [errorType])
        : t('导入提交失败，本次导入标识已保留，可查询进度或使用原标识恢复提交。')
      queryError.value = ''
    }
  } finally { importing.value = false; schedulePoll() }
}
async function checkRun() {
  if (!attempt.value || checking.value || importing.value || disposed) return
  stopPoll(); checking.value = true
  const currentAttempt = attempt.value
  try {
    const response = run.value?.import_run_id
      ? await ontologyPackageImport.get(run.value.import_run_id, run.value.project_id || currentAttempt.options.targetProjectId)
      : await ontologyPackageImport.find(currentAttempt.key, currentAttempt.options.targetProjectId)
    if (attempt.value === currentAttempt) acceptRun(response)
  } catch (error) {
    // 查不到时也保留 key；由用户显式重发冻结请求，避免在网络抖动时重复上传大文件。
    queryError.value = error?.response?.status === 404
      ? t('暂未找到原请求回执。可继续查询；如需再次发送，系统仍使用同一导入标识。')
      : t('暂时无法查询进度，将继续查询原导入作业。')
  } finally { checking.value = false; schedulePoll() }
}
async function resumeSubmission() {
  if (!attempt.value || importing.value || checking.value || phase.value !== 'confirming') return
  stopPoll(); importing.value = true
  try { acceptRun(await ontologyPackageImport.submit(attempt.value)) }
  catch (error) {
    uncertain.value = isUncertainImportSubmit(error)
    if (uncertain.value) {
      queryError.value = t('原请求恢复结果尚未确认，请继续查询。导入标识保持不变。')
    } else {
      const errorType = String(error?.response?.data?.error_type || '').slice(0, 80)
      importError.value = errorType
        ? t('导入提交失败（服务端错误 {0}），本次导入标识已保留，可查询进度或稍后重试。', [errorType])
        : t('导入提交失败，本次导入标识已保留，可查询进度或稍后重试。')
      queryError.value = ''
    }
  }
  finally { importing.value = false; schedulePoll() }
}
async function retryRebuild() {
  if (!run.value?.import_run_id || retrying.value) return
  retrying.value = true
  try { acceptRun(await ontologyPackageImport.retry(run.value.import_run_id, run.value.project_id)) }
  catch { queryError.value = t('重建暂未重新排队，请查询原作业状态后重试。') }
  finally { retrying.value = false }
}
function restart() {
  // 只有明确点击重新开始才释放本次 key；未知提交结果禁止放弃确认。
  if (isPolling.value || importing.value || checking.value) return
  stopPoll(); generation++; attempt.value = null; run.value = null; file.value = null; info.value = null
  password.value = ''; projectName.value = ''; selectedSections.value = []; importError.value = ''; queryError.value = ''; inspectError.value = ''
  if (fileInputRef.value) fileInputRef.value.value = ''
}
function openImportedProject() {
  if (!run.value?.project_id) return
  emit('imported', { ...run.value, preserve_active_ontology: run.value.mode === 'add_model' })
  emit('update:open', false)
}
function handleCancel() { emit('update:open', false) }
</script>

<style scoped>
.pkg-modal { display: flex; flex-direction: column; gap: 14px; max-height: 68vh; overflow-y: auto; }
.pkg-card { background: var(--ant-color-fill-quaternary, #f7f8fa); border-radius: 10px; padding: 12px 14px; overflow-wrap: anywhere; }
.pkg-guide { display: flex; align-items: flex-start; gap: 8px; }
.pkg-card-title, .pkg-field-label { font-weight: 600; }
.pkg-grid { display: grid; grid-template-columns: 96px minmax(0, 1fr); gap: 6px 8px; font-size: 13px; }
.pkg-grid > span:nth-child(odd) { color: var(--ant-color-text-tertiary, #86909c); }
.pkg-counts { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; font-size: 12px; }
.pkg-counts > span { border-radius: 6px; background: var(--ant-color-bg-container, #fff); padding: 2px 8px; }
.pkg-field { display: flex; flex-direction: column; gap: 6px; }
.pkg-inline { display: flex; align-items: center; gap: 8px; }
.pkg-file-input { display: none; }
.pkg-file-name { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 12px; }
.pkg-section-list { display: flex; flex-wrap: wrap; gap: 8px 16px; }
.pkg-section-item { display: inline-flex; align-items: center; gap: 6px; font-size: 13px; }
.pkg-note { margin-top: 6px; font-size: 12px; line-height: 1.7; color: var(--ant-color-text-secondary, #64748b); }
.pkg-error, .pkg-warn { border-radius: 8px; padding: 8px 12px; font-size: 12px; line-height: 1.7; overflow-wrap: anywhere; }
.pkg-error { background: var(--ant-color-error-bg, #ffece8); color: var(--ant-color-error-text, #cb2634); }
.pkg-warn { background: var(--ant-color-warning-bg, #fff7e8); color: var(--ant-color-warning-text, #ad6800); }
.pkg-actions { display: flex; justify-content: flex-end; flex-wrap: wrap; gap: 8px; padding-top: 4px; }
</style>
