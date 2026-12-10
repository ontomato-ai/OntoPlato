<script setup>
import { computed, defineAsyncComponent, onBeforeUnmount, ref, watch } from 'vue'
import { FileUnknownOutlined } from '@ant-design/icons-vue'
import {
  ARTIFACT_HTML_SANDBOX,
  buildSandboxedHtmlDocument,
  resolveArtifactPreviewKind,
} from '@/utils/artifactPreview.js'
import { renderMarkdownDocument } from '@/utils/markdownDocument.js'
import { t } from '@/i18n'

const VueOfficeDocx = defineAsyncComponent(async () => {
  await import('@vue-office/docx/lib/index.css')
  return (await import('@vue-office/docx')).default
})
import ExcelTablePreview from './ExcelTablePreview.vue'
const VueOfficePdf = defineAsyncComponent(async () => (await import('@vue-office/pdf')).default)
const VueOfficePptx = defineAsyncComponent(async () => (await import('@vue-office/pptx')).default)

const props = defineProps({
  artifact: {
    type: Object,
    default: () => ({}),
  },
  blob: {
    type: Blob,
    required: true,
  },
})

const emit = defineEmits(['rendered', 'error'])

const objectUrl = ref('')
const textContent = ref('')
const htmlContent = ref('')
const markdownContent = ref('')
const rendererLoading = ref(false)
const renderError = ref('')
let refreshSequence = 0

const previewKind = computed(() => resolveArtifactPreviewKind({
  ...props.artifact,
  mime_type: props.artifact?.mime_type || props.artifact?.mimeType || props.blob?.type,
}))
const officeBuffer = ref(null)
watch(() => props.blob, async blob => {
  officeBuffer.value = blob instanceof Blob ? await blob.arrayBuffer() : blob
}, { immediate: true })
// vue-office 系列按 ArrayBuffer 解析最稳：直接传 Blob 时它可能退回错误的解析分支。
const officeSrc = computed(() => officeBuffer.value || props.blob)
const excelFileId = computed(() => {
  const raw = String(
    props.artifact?.download_url || props.artifact?.downloadUrl
    || props.artifact?.preview_url || props.artifact?.previewUrl || '',
  )
  const match = raw.match(/\/files\/([^/?#]+)/)
  return match ? match[1] : ''
})
// HTML 预览 iframe 的沙箱策略，事实源在 utils/artifactPreview.js
const htmlSandbox = ARTIFACT_HTML_SANDBOX
const fileName = computed(() => String(
  props.artifact?.file_name
  || props.artifact?.name
  || props.artifact?.title
  || t('产物'),
))

function normalizeTextEncoding(value) {
  const encoding = String(value || '').trim().toLowerCase()
  if (!encoding || ['utf8', 'utf-8-sig', 'utf_8_sig'].includes(encoding)) return 'utf-8'
  return encoding
}

function decodeText(buffer) {
  try {
    return new TextDecoder(normalizeTextEncoding(props.artifact?.encoding)).decode(buffer)
  } catch {
    return new TextDecoder('utf-8').decode(buffer)
  }
}

function formatText(value) {
  const mime = String(props.artifact?.mime_type || '').toLowerCase()
  const isJson = mime.includes('json') || /\.jsonl?(?:$|[?#])/i.test(fileName.value)
  if (!isJson) return value
  try {
    return JSON.stringify(JSON.parse(value), null, 2)
  } catch {
    return value
  }
}

function releaseObjectUrl() {
  if (!objectUrl.value) return
  window.URL.revokeObjectURL(objectUrl.value)
  objectUrl.value = ''
}

function finishRendering() {
  rendererLoading.value = false
  renderError.value = ''
  emit('rendered')
}

function failRendering(error) {
  rendererLoading.value = false
  renderError.value = error?.message || t('文件渲染失败，请下载原文件后查看')
  emit('error', error)
}

async function refreshRenderer() {
  const sequence = ++refreshSequence
  releaseObjectUrl()
  textContent.value = ''
  htmlContent.value = ''
  markdownContent.value = ''
  renderError.value = ''
  rendererLoading.value = previewKind.value !== 'unsupported'

  if (!props.blob || previewKind.value === 'unsupported') return
  if (['docx', 'pdf', 'pptx'].includes(previewKind.value)) return
  if (previewKind.value === 'excel') { rendererLoading.value = false; return }

  try {
    if (['image', 'audio', 'video'].includes(previewKind.value)) {
      objectUrl.value = window.URL.createObjectURL(props.blob)
      return
    }

    const buffer = await props.blob.arrayBuffer()
    if (sequence !== refreshSequence) return
    const text = decodeText(buffer)
    if (previewKind.value === 'html') {
      htmlContent.value = buildSandboxedHtmlDocument(text)
    } else if (previewKind.value === 'markdown') {
      // Markdown 走安全渲染（丢弃原始 HTML、过滤危险协议），与 AI 消息、帮助中心同款观感
      markdownContent.value = renderMarkdownDocument(text)
      finishRendering()
    } else {
      textContent.value = formatText(text)
      finishRendering()
    }
  } catch (error) {
    if (sequence === refreshSequence) failRendering(error)
  }
}

watch(
  () => [props.blob, props.artifact, previewKind.value],
  refreshRenderer,
  { immediate: true },
)

onBeforeUnmount(() => {
  refreshSequence += 1
  releaseObjectUrl()
})
</script>

<template>
  <section class="artifact-renderer" :class="`kind-${previewKind}`">
    <div v-if="renderError" class="artifact-renderer__error" role="alert">
      {{ renderError }}
    </div>

    <div v-if="previewKind === 'unsupported'" class="artifact-renderer__empty">
      <FileUnknownOutlined aria-hidden="true" />
      <strong>{{ $t('当前格式暂不支持在线预览') }}</strong>
      <span>{{ $t('可以下载原文件，使用本地应用打开。') }}</span>
    </div>

    <a-spin
      v-else
      :spinning="rendererLoading"
      :tip="$t('正在渲染文件...')"
      class="artifact-renderer__spin"
      wrapper-class-name="artifact-renderer__spin-wrapper"
    >
      <VueOfficeDocx
        v-if="previewKind === 'docx' && !renderError"
        :src="officeSrc"
        class="artifact-office-viewer"
        @rendered="finishRendering"
        @error="failRendering"
      />
      <ExcelTablePreview
        v-else-if="previewKind === 'excel'"
        :file-id="excelFileId"
        class="artifact-office-viewer"
      />
      <VueOfficePdf
        v-else-if="previewKind === 'pdf' && !renderError"
        :src="officeSrc"
        class="artifact-office-viewer"
        @rendered="finishRendering"
        @error="failRendering"
      />
      <VueOfficePptx
        v-else-if="previewKind === 'pptx' && !renderError"
        :src="officeSrc"
        class="artifact-office-viewer"
        @rendered="finishRendering"
        @error="failRendering"
      />
      <!-- HTML 产物要"真能点"：交互式页面（导航/Tab/筛选/弹窗）的脚本必须能跑，
           所以绑定 ARTIFACT_HTML_SANDBOX（含 allow-scripts，但不含 allow-same-origin）。
           见 utils/artifactPreview.js 的同名常量注释：脚本+同源会让 AI 产物操作到平台页面。 -->
      <iframe
        v-else-if="previewKind === 'html' && !renderError && htmlContent"
        class="artifact-html-viewer"
        :srcdoc="htmlContent"
        :sandbox="htmlSandbox"
        referrerpolicy="no-referrer"
        :title="$t('\u007b0\u007d预览', [fileName])"
        @load="finishRendering"
      />
      <div v-else-if="previewKind === 'image' && !renderError" class="artifact-image-viewer">
        <img :src="objectUrl" :alt="fileName" @load="finishRendering" @error="failRendering">
      </div>
      <div
        v-else-if="previewKind === 'markdown' && !renderError"
        class="artifact-markdown-viewer markdown-body"
        v-html="markdownContent"
      />
      <pre v-else-if="previewKind === 'text' && !renderError" class="artifact-text-viewer">{{ textContent }}</pre>
      <div v-else-if="previewKind === 'audio' && !renderError" class="artifact-media-viewer">
        <audio :src="objectUrl" controls preload="metadata" @loadedmetadata="finishRendering" @error="failRendering" />
      </div>
      <div v-else-if="previewKind === 'video' && !renderError" class="artifact-media-viewer">
        <video :src="objectUrl" controls preload="metadata" @loadedmetadata="finishRendering" @error="failRendering" />
      </div>
    </a-spin>
  </section>
</template>

<style scoped>
.artifact-renderer {
  position: relative;
  width: 100%;
  height: 100%;
  min-height: 0;
  overflow: hidden;
  background: #f4f6f8;
}

.artifact-renderer__error {
  position: absolute;
  top: 12px;
  left: 50%;
  z-index: 4;
  width: min(560px, calc(100% - 32px));
  padding: 10px 14px;
  border: 1px solid #ffccc7;
  border-radius: 6px;
  background: #fff2f0;
  color: #a8071a;
  font-size: 13px;
  line-height: 20px;
  transform: translateX(-50%);
}

.artifact-renderer__empty {
  height: 100%;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  color: #8c8c8c;
}

.artifact-renderer__empty > :first-child {
  color: #bfbfbf;
  font-size: 38px;
}

.artifact-renderer__empty strong {
  color: #595959;
  font-size: 15px;
}

.artifact-renderer__empty span {
  font-size: 13px;
}

.artifact-renderer__spin,
.artifact-renderer :deep(.artifact-renderer__spin-wrapper),
.artifact-renderer :deep(.artifact-renderer__spin-wrapper > .ant-spin-container) {
  width: 100%;
  height: 100%;
}

.artifact-office-viewer,
.artifact-html-viewer,
.artifact-image-viewer,
.artifact-text-viewer,
.artifact-markdown-viewer,
.artifact-media-viewer {
  width: 100%;
  height: 100%;
}

.artifact-office-viewer {
  min-height: 100%;
  overflow: auto;
  background: #fff;
}

.artifact-html-viewer {
  display: block;
  border: 0;
  background: #fff;
}

.artifact-image-viewer,
.artifact-media-viewer {
  display: grid;
  place-items: center;
  overflow: auto;
  padding: 24px;
}

.artifact-image-viewer img {
  display: block;
  max-width: 100%;
  max-height: 100%;
  object-fit: contain;
  box-shadow: 0 2px 12px rgba(0, 0, 0, 0.08);
}

.artifact-media-viewer audio {
  width: min(640px, 86%);
}

.artifact-media-viewer video {
  max-width: 100%;
  max-height: 100%;
  background: #000;
}

.artifact-text-viewer {
  margin: 0;
  overflow: auto;
  padding: 24px;
  background: #fff;
  color: #262626;
  font: 13px/1.7 ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  white-space: pre-wrap;
  word-break: break-word;
}

/* Markdown 预览：白底文档版式，排版复用全局 .markdown-body（与 AI 消息一致） */
.artifact-markdown-viewer {
  overflow: auto;
  padding: 28px 32px 40px;
  background: #fff;
  color: #1f2937;
  font-size: 14px;
  line-height: 1.75;
  word-break: break-word;
}

.artifact-markdown-viewer :deep(img) {
  max-width: 100%;
}

.kind-docx,
.kind-pdf,
.kind-pptx {
  background: #e9edf2;
}
</style>
