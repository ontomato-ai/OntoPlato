<template>
  <a-drawer
    :open="open"
    :title="initialAsset ? '基于版本创建新脚本' : '新建脚本'"
    :width="drawerWidth"
    :body-style="{ padding: '16px 20px' }"
    @close="close"
  >
    <a-form layout="vertical" class="script-editor-form">
      <div class="script-editor-grid script-editor-grid--top">
        <a-form-item label="脚本名称" required>
          <a-input v-model:value="form.name" placeholder="例如：客户主数据清洗" />
        </a-form-item>
        <a-form-item label="语言" required>
          <a-select v-model:value="form.language" :options="languageOptions" />
        </a-form-item>
        <a-form-item label="连接引用（可选）">
          <a-select
            v-model:value="form.targetIds"
            mode="multiple"
            :options="targetOptions"
            placeholder="脚本运行时可用的目标连接；不选则只能处理纯计算逻辑"
            option-filter-prop="label"
            show-search
          />
          <div v-if="targetHint" class="script-editor-hint">{{ targetHint }}</div>
        </a-form-item>
      </div>
      <a-form-item label="来源表引用（可选）">
        <a-select v-model:value="form.sourceRefs" mode="multiple" :options="sourceOptions" placeholder="选择脚本需要读取的来源表；连接由数据来源插件提供" />
      </a-form-item>
      <p class="script-editor-snapshot-note">
        不需要选择本体版本：发布时会绑定当前冻结血缘快照与目标连接<span v-if="lineageChecksum">（当前快照 {{ lineageChecksum.slice(0, 8) }}）</span>；之后本体或目标变化，请验证并发布新版本。
      </p>

      <section class="script-ai-box">
        <div class="script-ai-head">
          <div>
            <strong>AI 生成草稿</strong>
            <span>基于当前冻结血缘和目标插件模板生成，只产出草稿，不自动发布</span>
          </div>
          <a-button type="primary" ghost :loading="generating" @click="generateDraft">AI 生成草稿</a-button>
        </div>
        <a-textarea
          v-model:value="requirements"
          :rows="3"
          placeholder="描述转换要求，例如：按客户编号去重，保留最新更新时间的一条，并输出到 sync_example 表。"
        />
        <a-alert
          v-if="draftWarning"
          type="warning"
          show-icon
          :message="draftWarning"
          class="script-editor-alert"
        />
      </section>

      <a-form-item required>
        <template #label>
          <span class="script-source-label">
            脚本源码
            <a-tag :color="originMeta.color">{{ originMeta.label }}</a-tag>
          </span>
        </template>
        <div class="script-source-toolbar">
          <span>可以直接编写，也可以从本地导入脚本文件；发布前请确认来源标记。</span>
          <a-button size="small" :loading="importing" @click="pickFile">上传脚本文件</a-button>
        </div>
        <input
          ref="fileInput"
          type="file"
          accept=".py,.java,.js,.mjs,.cjs,.ts"
          class="script-file-input"
          style="display: none"
          @change="onFileSelected"
        >
        <ScriptCodeEditor
          v-model="form.source"
          :language="editorLanguage"
          :height="editorHeight"
        />
        <div class="script-editor-hint">
          验证只检查语法/编译、输入输出契约和目标连接，不会执行业务逻辑，也不判断 SQL/转换是否正确；
          业务语义请先试运行或连接校验。
        </div>
      </a-form-item>

      <a-collapse ghost>
        <a-collapse-panel key="advanced" header="运行契约与高级设置（可选）">
          <div class="script-editor-grid script-editor-grid--three">
            <a-form-item label="超时（秒）">
              <a-input-number v-model:value="form.timeoutSeconds" :min="1" :max="7200" style="width: 100%" />
            </a-form-item>
            <a-form-item label="内存预算（MB）">
              <a-input-number v-model:value="form.memoryMb" :min="64" :max="1048576" style="width: 100%" />
            </a-form-item>
            <a-form-item label="CPU 秒数">
              <a-input-number v-model:value="form.cpuSeconds" :min="1" :max="1048576" style="width: 100%" />
            </a-form-item>
          </div>
          <a-form-item label="可安全重试">
            <a-switch v-model:checked="form.retrySafe" />
            <span class="script-editor-inline-hint">开启后，流程中断恢复可复用已完成结果；写外部系统且非幂等时不要开启。</span>
          </a-form-item>
          <div class="script-editor-grid">
            <a-form-item label="输入 JSON Schema">
              <a-textarea v-model:value="form.inputSchema" :rows="3" class="script-editor-schema" />
            </a-form-item>
            <a-form-item label="输出 JSON Schema">
              <a-textarea v-model:value="form.outputSchema" :rows="3" class="script-editor-schema" />
            </a-form-item>
          </div>
        </a-collapse-panel>
      </a-collapse>

      <a-alert
        v-if="error"
        type="error"
        show-icon
        :message="error"
        class="script-editor-alert"
      />
      <a-alert
        v-if="statusMessage"
        :type="statusType"
        show-icon
        :message="statusMessage"
        class="script-editor-alert"
      />

      <section class="script-publish-box">
        <div class="script-publish-head">
          <div>
            <strong>版本说明</strong>
            <span>发布后自动生成 v{{ nextVersionNo }}，版本号由系统分配</span>
          </div>
        </div>
        <a-input
          v-model:value="form.changeNote"
          :maxlength="200"
          show-count
          placeholder="写清这次改了什么，例如：修复客户编号去重逻辑，增加空值保护"
        />
        <div class="script-editor-hint">
          版本说明是发布时的变更记录，会随版本固定用于团队追溯；不要写“更新一下”这类空话。
        </div>
      </section>
    </a-form>

    <template #footer>
      <div class="script-editor-footer">
        <a-button :loading="downloading" :disabled="!templateTargetType" @click="downloadTemplate">下载目标模板</a-button>
        <div class="script-editor-footer-actions">
          <a-button @click="close">取消</a-button>
          <a-button type="primary" :loading="publishing" @click="publish">验证并发布</a-button>
        </div>
      </div>
    </template>
  </a-drawer>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { message } from 'ant-design-vue'
import { scriptExecution } from '@/api'
import ScriptCodeEditor from './ScriptCodeEditor.vue'
import { unwrap } from './v2Utils.js'
import { scriptAssetManifest } from '@/utils/scriptAsset.js'

const props = defineProps({
  open: { type: Boolean, default: false },
  projectId: { type: [Number, String], default: null },
  targets: { type: Array, default: () => [] },
  languages: { type: Array, default: () => ['python', 'java', 'javascript'] },
  initialAsset: { type: Object, default: null },
  lineageChecksum: { type: String, default: '' },
})
const emit = defineEmits(['update:open', 'saved'])

const drawerWidth = computed(() => Math.max(620, Math.min(1180, (window.innerWidth || 1180) - 24)))
const editorHeight = computed(() => `${Math.max(380, Math.min(540, Math.round((window.innerHeight || 900) * 0.48)))}px`)
const editorLanguage = computed(() => ({ python: 'python', java: 'java', javascript: 'javascript' }[form.language] || 'plaintext'))
const languageOptions = computed(() => props.languages.map(language => ({
  value: language,
  label: { python: 'Python', java: 'Java', javascript: 'JavaScript' }[language] || language,
})))
const targetOptions = computed(() => props.targets.map(target => ({
  value: target.id,
  label: `${target.name || target.target_key || `目标 #${target.id}`}（${target.target_type}）`,
})))
const templateTargetType = computed(() => {
  const first = props.targets.find(target => (form.targetIds || []).includes(target.id))
  return first?.target_type || props.targets.find(target => ['postgresql', 'mysql'].includes(target.target_type))?.target_type || ''
})
const targetHint = computed(() => {
  if (!props.targets.length) return '当前项目没有数据目标；脚本仍可发布，但无法通过 DATAGOV_CONNECTION_* 访问数据库。'
  return '脚本只能访问这里勾选的目标连接；运行时会注入随机连接 ID，不暴露明文密码到页面。'
})

const initialManifest = computed(() => scriptAssetManifest(props.initialAsset))
const sourceOptions = ref([])
const nextVersionNo = computed(() => {
  const current = Number(initialManifest.value.version_no || 0)
  return current > 0 ? current + 1 : 1
})
const form = reactive({
  name: '',
  language: 'python',
  targetIds: [],
  sourceRefs: [],
  source: '',
  changeNote: '',
  versionGroup: '',
  timeoutSeconds: 300,
  memoryMb: null,
  cpuSeconds: null,
  retrySafe: false,
  inputSchema: '{}',
  outputSchema: '{}',
})
const requirements = ref('')
const draftWarning = ref('')
const generating = ref(false)
const publishing = ref(false)
const importing = ref(false)
const fileInput = ref(null)
const origin = ref('manual')
const lineageChecksum = computed(() => String(props.lineageChecksum || '').trim())
const downloading = ref(false)
const error = ref('')
const statusMessage = ref('')
const statusType = ref('info')

function reset() {
  const manifest = initialManifest.value
  form.name = props.initialAsset?.name || ''
  form.changeNote = ''
  form.versionGroup = String(manifest.version_group || '')
  const preferredLanguage = props.languages.includes('python') ? 'python' : (props.languages[0] || 'python')
  form.language = manifest.language || preferredLanguage
  form.targetIds = Array.isArray(manifest.target_ids) ? [...manifest.target_ids] : []
  form.sourceRefs = [...(manifest.source_refs || [])]
  form.source = manifest.source || ''
  form.timeoutSeconds = Number(manifest.timeout_seconds || 300)
  form.memoryMb = manifest.resource_budget?.memory_mb ?? null
  form.cpuSeconds = manifest.resource_budget?.cpu_seconds ?? null
  form.retrySafe = Boolean(manifest.retry_safe)
  form.inputSchema = JSON.stringify(manifest.input_schema || {}, null, 2)
  form.outputSchema = JSON.stringify(manifest.output_schema || {}, null, 2)
  origin.value = manifest.origin || 'manual'
  requirements.value = ''
  draftWarning.value = ''
  error.value = ''
  statusMessage.value = ''
  statusType.value = 'info'
}

function close() {
  emit('update:open', false)
}

function parseJsonObject(text, label) {
  const raw = String(text || '').trim()
  if (!raw) return {}
  try {
    const value = JSON.parse(raw)
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('必须是 JSON 对象')
    return value
  } catch (err) {
    throw new Error(`${label}不是有效 JSON 对象：${err.message}`)
  }
}

const originMeta = computed(() => ({
  ai_generated: { label: 'AI 生成（需人工确认）', color: 'purple' },
  uploaded: { label: '上传文件', color: 'blue' },
  manual: { label: '人工编写', color: 'default' },
}[origin.value] || { label: '人工编写', color: 'default' }))

function pickFile() {
  fileInput.value?.click()
}

async function onFileSelected(event) {
  const file = event?.target?.files?.[0]
  if (!file) return
  importing.value = true
  try {
    form.source = await file.text()
    origin.value = 'uploaded'
    const extension = String(file.name || '').split('.').pop().toLowerCase()
    if (extension === 'py') form.language = 'python'
    else if (extension === 'java') form.language = 'java'
    else if (['js', 'mjs', 'cjs', 'ts'].includes(extension)) form.language = 'javascript'
    message.success(`已导入 ${file.name}，请检查后发布`)
  } catch (err) {
    error.value = err?.message || '脚本文件读取失败'
  } finally {
    importing.value = false
    if (event?.target) event.target.value = ''
  }
}

function buildPayload() {
  const payload = {
    name: String(form.name || '').trim(),
    language: form.language,
    origin: origin.value,
    version_group: form.versionGroup,
    change_note: String(form.changeNote || '').trim(),
    source: form.source,
    entrypoint: initialManifest.value.entrypoint || 'Main',
    // 重新发布由服务端按当前血缘重建访问授权，保留引用即可，不能把冻结凭据回传。
    source_refs: [...form.sourceRefs],
    lineage_refs: [...(initialManifest.value.lineage_refs || [])],
    target_ids: [...(form.targetIds || [])].map(Number),
    timeout_seconds: Number(form.timeoutSeconds || 300),
    retry_safe: Boolean(form.retrySafe),
    input_schema: parseJsonObject(form.inputSchema, '输入 Schema'),
    output_schema: parseJsonObject(form.outputSchema, '输出 Schema'),
  }
  const resourceBudget = {}
  if (form.memoryMb) resourceBudget.memory_mb = Number(form.memoryMb)
  if (form.cpuSeconds) resourceBudget.cpu_seconds = Number(form.cpuSeconds)
  if (Object.keys(resourceBudget).length) payload.resource_budget = resourceBudget
  return payload
}

async function generateDraft() {
  if (!String(requirements.value || '').trim()) {
    message.warning('请先描述脚本要完成的转换要求')
    return
  }
  if (!templateTargetType.value) {
    message.warning('当前没有可用的数据库目标，AI 草稿需要目标插件模板')
    return
  }
  generating.value = true
  error.value = ''
  try {
    const draft = unwrap(await scriptExecution.generateScript(props.projectId, {
      language: form.language,
      target_type: templateTargetType.value,
      requirements: String(requirements.value || '').trim(),
    })) || {}
    form.source = draft.source_code || form.source
    origin.value = 'ai_generated'
    draftWarning.value = Array.isArray(draft.unresolved_items) && draft.unresolved_items.length
      ? `待确认：${draft.unresolved_items.join('；')}`
      : ''
    statusType.value = 'info'
    statusMessage.value = '草稿已填入，请检查后发布'
  } catch (err) {
    error.value = err?.message || 'AI 生成脚本失败'
  } finally {
    generating.value = false
  }
}

async function downloadTemplate() {
  if (!templateTargetType.value) return
  if (!form.targetIds.length) {
    error.value = '请先选择目标连接，再下载当前项目模板'
    return
  }
  downloading.value = true
  try {
    const selected = props.targets.filter(t => form.targetIds.includes(t.id))
    if (selected.some(t => t.target_type !== templateTargetType.value)) throw new Error('请选择相同数据库类型的目标后下载模板')
    const blob = await scriptExecution.template(props.projectId, templateTargetType.value, form.language, form.targetIds, form.sourceRefs)
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = `${templateTargetType.value}-${form.language}-template.zip`
    link.click()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  } catch (err) {
    error.value = err?.message || '模板下载失败'
  } finally {
    downloading.value = false
  }
}

async function publish() {
  if (!String(form.name || '').trim()) {
    error.value = '请填写脚本名称'
    return
  }
  if (!String(form.source || '').trim()) {
    error.value = '请填写脚本源码'
    return
  }
  if (!String(form.changeNote || '').trim()) {
    error.value = '请填写版本说明，方便团队追溯这次改了什么'
    return
  }
  publishing.value = true
  error.value = ''
  statusMessage.value = '已提交，执行器正在验证和编译...'
  statusType.value = 'info'
  try {
    const created = unwrap(await scriptExecution.publishScript(props.projectId, buildPayload())) || {}
    if (!created.id) throw new Error('发布失败：未返回脚本版本')
    const asset = await waitForAsset(created.id)
    if (asset?.status === 'failed') {
      error.value = asset.error_message || '脚本发布验证失败'
      statusMessage.value = ''
      return
    }
    statusType.value = 'success'
    statusMessage.value = '脚本已验证并发布'
    const versionNo = scriptAssetManifest(asset).version_no
    message.success(versionNo ? `脚本版本 v${versionNo} 已发布` : '脚本版本已发布')
    emit('saved', asset)
    close()
  } catch (err) {
    error.value = err?.message || '脚本发布失败'
    statusMessage.value = ''
  } finally {
    publishing.value = false
  }
}

async function waitForAsset(assetId) {
  for (let attempt = 0; attempt < 15; attempt += 1) {
    await new Promise(resolve => setTimeout(resolve, 2000))
    try {
      const asset = unwrap(await scriptExecution.asset(props.projectId, assetId))
      if (asset && ['ready', 'failed'].includes(String(asset.status))) return asset
    } catch {
      // 轮询失败继续重试
    }
  }
  statusType.value = 'warning'
  statusMessage.value = '已提交，执行器仍在编译；可以关闭后在脚本列表查看状态'
  return null
}

watch(() => props.open, async open => {
  if (open) {
    reset()
    sourceOptions.value = form.sourceRefs.map(value => ({ value, label: value }))
    try {
      const overview = unwrap(await scriptExecution.overview(props.projectId))
      const latest = overview?.lineage
      if (!latest) return
      const bundle = unwrap(await scriptExecution.lineageSnapshot(props.projectId, latest.checksum))
      if (!props.open) return
      sourceOptions.value = (bundle?.context?.resources?.publication_plan?.sources || []).map(s => ({ value: s.scan_id, label: `${s.table_name}（${s.datasource_type || ''} · ${s.scan_id}）` }))
    } catch { /* 已有脚本引用仍保留；下载和发布由服务端校验当前范围。 */ }
  }
})
</script>

<style scoped>
.script-editor-form {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.script-editor-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0 12px;
}
.script-editor-grid--three {
  grid-template-columns: repeat(3, minmax(0, 1fr));
}
.script-editor-grid--top {
  grid-template-columns: minmax(0, 1.4fr) 110px minmax(0, 1.2fr);
  gap: 0 12px;
}
.script-editor-snapshot-note {
  margin: -2px 0 10px;
  padding: 7px 9px;
  border-radius: 7px;
  background: #f8fafc;
  color: #64748b;
  font-size: 10.5px;
  line-height: 1.6;
}
.script-publish-box {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-top: 4px;
  padding: 11px 12px;
  border: 1px solid #e0e7ff;
  border-radius: 10px;
  background: #f8faff;
}
.script-publish-head strong {
  color: #312e81;
  font-size: 12px;
}
.script-publish-head span {
  margin-left: 8px;
  color: #6366f1;
  font-size: 10.5px;
}
.script-editor-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.script-editor-footer-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}
@media (max-width: 620px) {
  .script-editor-grid--top {
    grid-template-columns: 1fr;
  }
}
.script-editor-hint {
  margin-top: 4px;
  color: #94a3b8;
  font-size: 12px;
  line-height: 1.6;
}
.script-editor-inline-hint {
  margin-left: 10px;
  color: #94a3b8;
  font-size: 12px;
}
.script-ai-box {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 14px;
  margin-bottom: 12px;
  border-radius: 12px;
  background: #f8fafc;
  border: 1px solid #eef2f7;
}
.script-ai-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}
.script-ai-head div {
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.script-ai-head strong {
  color: #111827;
  font-size: 13px;
}
.script-ai-head span {
  color: #94a3b8;
  font-size: 12px;
}
.script-source-label {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}
.script-source-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 8px;
  color: #94a3b8;
  font-size: 11px;
  line-height: 1.6;
}
.script-file-input {
  display: none;
}
.script-editor-code {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12px;
  line-height: 1.7;
}
.script-editor-schema {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12px;
}
.script-editor-alert {
  margin-top: 10px;
}
</style>
