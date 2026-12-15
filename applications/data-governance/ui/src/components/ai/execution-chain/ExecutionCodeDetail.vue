<template>
  <div class="code-detail">
    <section v-if="code" class="code-section">
      <header>
        <strong>{{ languageLabel }}</strong>
        <span v-if="duration">{{ duration }}</span>
      </header>
      <pre><code class="hljs" v-html="highlightedCode" /></pre>
    </section>

    <section v-if="hasRuntimeResult" class="runtime-section">
      <div class="runtime-meta">
        <span>{{ $t('退出码') }}</span>
        <strong :class="exitCode === 0 ? 'success' : 'error'">{{ exitCode ?? $t('未记录') }}</strong>
      </div>
      <div v-if="stdout !== null" class="log-block">
        <strong>stdout</strong>
        <pre>{{ formatValue(stdout) }}</pre>
      </div>
      <div v-if="stderr !== null" class="log-block stderr">
        <strong>stderr</strong>
        <pre>{{ formatValue(stderr) }}</pre>
      </div>
    </section>

    <section v-if="artifacts.length" class="artifact-section">
      <header><strong>{{ $t('产物') }}</strong><span>{{ artifacts.length }}</span></header>
      <div class="artifact-list">
        <div v-for="artifact in artifacts" :key="artifact.artifact_id" class="artifact-row">
          <FileOutlined />
          <span>
            <strong>{{ artifact.name || $t('执行产物') }}</strong>
            <small>{{ artifact.media_type || $t('文件') }}</small>
            <!-- 会话归属（用户 2026-09-25）：工作区按会话隔离，产物文件按会话存放；同一 trace 通常同会话 -->
            <small v-if="artifact.conversation_id" class="artifact-session"> {{ $t('会话：\u007b0\u007d', [String(artifact.conversation_id).slice(-8)]) }}
            </small>
          </span>
          <a-tooltip :title="$t('下载产物')">
            <button
              type="button"
              class="artifact-download"
              :disabled="downloadingId === artifact.artifact_id"
              :aria-label="$t('下载产物')"
              @click="downloadArtifact(artifact)"
            >
              <LoadingOutlined v-if="downloadingId === artifact.artifact_id" />
              <DownloadOutlined v-else />
            </button>
          </a-tooltip>
        </div>
      </div>
    </section>

    <a-empty v-if="!code && !hasRuntimeResult && !artifacts.length" :description="$t('该节点未记录代码或运行日志')" />
  </div>
</template>

<script setup>
import { DownloadOutlined, FileOutlined, LoadingOutlined } from '@ant-design/icons-vue'
import hljs from 'highlight.js'
import 'highlight.js/styles/github.css'
import { computed, ref } from 'vue'
import { aiExecutionChain } from '@/api'
import { t } from '@/i18n'

const props = defineProps({
  detail: { type: Object, default: null },
  rootTraceId: { type: String, default: '' },
  projectId: { type: Number, default: 0 },
})

const downloadingId = ref('')
const span = computed(() => props.detail?.span || props.detail || {})
const attributes = computed(() => span.value?.attributes || {})
const inputs = computed(() => span.value?.inputs || {})
const outputs = computed(() => span.value?.outputs || {})
const code = computed(() => firstValue(
  attributes.value.code,
  inputs.value.code,
  inputs.value.script,
  inputs.value.source,
  inputs.value.command,
  inputs.value.cmd,
))
const language = computed(() => {
  const explicit = String(attributes.value.language || inputs.value.language || inputs.value.runtime || '').toLowerCase()
  if (explicit) return explicit
  const kind = String(span.value?.span_type || '').toLowerCase()
  return kind.includes('python') ? 'python' : kind.includes('bash') ? 'bash' : 'plaintext'
})
const languageLabel = computed(() => language.value === 'python' ? 'Python' : ['bash', 'shell', 'sh'].includes(language.value) ? 'Shell' : t('代码'))
const highlightedCode = computed(() => {
  const source = String(code.value || '')
  if (!source) return ''
  if (hljs.getLanguage(language.value)) return hljs.highlight(source, { language: language.value }).value
  return hljs.highlightAuto(source).value
})
const stdout = computed(() => fieldOrNull('stdout'))
const stderr = computed(() => fieldOrNull('stderr'))
const exitCode = computed(() => {
  const value = firstDefined(attributes.value.exit_code, outputs.value.exit_code, outputs.value.returncode)
  if (value === undefined || value === null || value === '') return null
  const numeric = Number(value)
  return Number.isNaN(numeric) ? value : numeric
})
const hasRuntimeResult = computed(() => stdout.value !== null || stderr.value !== null || exitCode.value !== null)
const artifacts = computed(() => {
  const candidates = [span.value?.artifacts, outputs.value.artifacts, outputs.value.artifact_refs, attributes.value.artifacts]
  return candidates.find(Array.isArray) || []
})
const duration = computed(() => {
  const value = Number(span.value?.duration_ms || 0)
  if (!value) return ''
  return value >= 1000 ? `${(value / 1000).toFixed(1)} s` : `${Math.round(value)} ms`
})

async function downloadArtifact(artifact) {
  if (!artifact?.artifact_id || !props.rootTraceId || !props.projectId) return
  downloadingId.value = artifact.artifact_id
  try {
    const blob = await aiExecutionChain.downloadExecutionArtifact(
      props.rootTraceId,
      artifact.artifact_id,
      props.projectId,
    )
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = artifact.name || 'execution-artifact'
    document.body.appendChild(link)
    link.click()
    link.remove()
    URL.revokeObjectURL(url)
  } finally {
    downloadingId.value = ''
  }
}

function fieldOrNull(key) {
  const value = firstDefined(attributes.value[key], outputs.value[key], outputs.value?.data?.[key])
  return value === undefined || value === null ? null : value
}

function firstValue(...values) {
  return values.find(value => value !== undefined && value !== null && String(value).length > 0) || ''
}

function firstDefined(...values) {
  return values.find(value => value !== undefined)
}

function formatValue(value) {
  if (typeof value === 'string') return value || t('(空)')
  try {
    return JSON.stringify(value, null, 2)
  } catch {
    return String(value)
  }
}
</script>

<style scoped>
.code-detail { display: grid; gap: 16px; }
.code-section, .runtime-section, .artifact-section { min-width: 0; }
.code-section > header, .artifact-section > header { display: flex; align-items: center; justify-content: space-between; margin-bottom: 7px; color: #667085; font-size: 11px; }
.code-section > header strong, .artifact-section > header strong { color: #344054; font-size: 12px; }
.code-section pre, .log-block pre { margin: 0; overflow: auto; border: 1px solid #e4e7ec; border-radius: 5px; background: #f8fafc; color: #344054; font: 11px/1.6 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; white-space: pre-wrap; word-break: break-word; }
.code-section pre { max-height: 360px; padding: 12px; }
.code-section code { padding: 0; background: transparent; }
.runtime-section { display: grid; gap: 10px; }
.runtime-meta { display: flex; align-items: center; gap: 9px; color: #667085; font-size: 11px; }
.runtime-meta strong { padding: 1px 7px; border-radius: 10px; background: #f2f4f7; color: #475467; }
.runtime-meta strong.success { background: #ecfdf3; color: #027a48; }
.runtime-meta strong.error { background: #fef3f2; color: #b42318; }
.log-block strong { display: block; margin-bottom: 5px; color: #475467; font-size: 11px; }
.log-block pre { max-height: 200px; padding: 10px; }
.log-block.stderr pre { background: #fff8f7; color: #912018; }
.artifact-list { border-top: 1px solid #eaecf0; }
.artifact-row { min-height: 48px; display: grid; grid-template-columns: 20px minmax(0, 1fr) 30px; align-items: center; gap: 8px; border-bottom: 1px solid #eaecf0; color: #667085; }
.artifact-row > span { min-width: 0; display: grid; gap: 2px; }
.artifact-row strong { overflow: hidden; color: #344054; font-size: 11px; text-overflow: ellipsis; white-space: nowrap; }
.artifact-row small { color: #98a2b3; font-size: 9px; }
.artifact-row .artifact-session { color: #475467; background: #f2f4f7; border-radius: 4px; padding: 1px 5px; justify-self: start; }
.artifact-download { width: 28px; height: 28px; display: grid; place-items: center; border: 0; border-radius: 4px; background: transparent; color: #475467; cursor: pointer; }
.artifact-download:hover { background: #f2f4f7; color: var(--color-accent, #4f46e5); }
.artifact-download:disabled { opacity: .55; cursor: wait; }
</style>

