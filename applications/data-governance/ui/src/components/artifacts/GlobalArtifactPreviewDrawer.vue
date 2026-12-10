<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { DownloadOutlined, FileTextOutlined, ReloadOutlined } from '@ant-design/icons-vue'
import { message } from 'ant-design-vue'
import ArtifactRenderer from './ArtifactRenderer.vue'
import { useArtifactPreviewStore } from '@/stores/artifact-preview.js'
import request from '@/utils/request'
import { downloadProtectedFile } from '@/utils/protectedDownload'
import { normalizeProtectedDownloadUrl } from '@/utils/protectedDownloadUrl'
import {
  extractArtifactDownloadUrlFromPreview,
  isSafeArtifactPreviewUrl,
  resolveArtifactBinaryUrl,
  resolveArtifactPreviewEnvelopeBlob,
  resolveArtifactFormatLabel,
  resolveArtifactPreviewKind,
} from '@/utils/artifactPreview.js'
import { t } from '@/i18n'

const artifactPreviewStore = useArtifactPreviewStore()
const previewBlob = ref(null)
const previewLoading = ref(false)
const loadError = ref('')
const resolvedDownloadUrl = ref('')
let loadController = null
let loadSequence = 0

const drawerOpen = computed({
  get: () => artifactPreviewStore.open,
  set: (value) => {
    if (!value) artifactPreviewStore.closePreview()
  },
})
const artifact = computed(() => artifactPreviewStore.artifact || {})
const title = computed(() => String(artifact.value.title || artifact.value.file_name || t('产物预览')))
const previewKind = computed(() => resolveArtifactPreviewKind({
  ...artifact.value,
  mime_type: artifact.value.mime_type || artifact.value.mimeType || previewBlob.value?.type,
}))
const fileFormat = computed(() => resolveArtifactFormatLabel({
  ...artifact.value,
  mime_type: artifact.value.mime_type || artifact.value.mimeType || previewBlob.value?.type,
}))
const fileSize = computed(() => {
  const size = Number(artifact.value.content_size || artifact.value.size || previewBlob.value?.size || 0)
  if (!Number.isFinite(size) || size <= 0) return ''
  if (size < 1024) return `${size} B`
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`
  if (size < 1024 * 1024 * 1024) return `${(size / (1024 * 1024)).toFixed(1)} MB`
  return `${(size / (1024 * 1024 * 1024)).toFixed(1)} GB`
})
const canDownload = computed(() => Boolean(
  resolvedDownloadUrl.value
  || artifact.value.download_url
  || artifact.value.downloadUrl,
))

function abortActiveLoad() {
  loadController?.abort()
  loadController = null
}

async function fetchProtectedBlob(rawUrl, signal) {
  if (!isSafeArtifactPreviewUrl(rawUrl, window.location.origin)) {
    throw new Error(t('产物文件地址不属于当前平台，已拒绝加载'))
  }
  // 直接用 fetch 取二进制：axios 的拦截器把 Blob 当业务响应处理，会抛出与文件无关的错误。
  const token = localStorage.getItem('accessToken') || ''
  const path = normalizeProtectedDownloadUrl(rawUrl, window.location.origin)
  const response = await fetch(path.startsWith('/v1/') ? '/api' + path : path, {
    method: 'GET',
    headers: token ? { Authorization: 'Bearer ' + token } : {},
    signal,
  })
  if (!response.ok) throw new Error(t('产物文件读取失败（HTTP {0}）', [response.status]))
  return response.blob()
}

async function resolveLegacyPreviewBlob(blob, sourceUrl, signal) {
  const explicitDownloadUrl = String(artifact.value.download_url || artifact.value.downloadUrl || '').trim()
  const inlinePreviewBlob = await resolveArtifactPreviewEnvelopeBlob(blob)
  if (inlinePreviewBlob !== blob) return inlinePreviewBlob
  if (!String(blob?.type || '').toLowerCase().includes('json')) return blob
  try {
    const payload = JSON.parse(await blob.text())
    const downloadUrl = extractArtifactDownloadUrlFromPreview(payload) || explicitDownloadUrl
    if (!downloadUrl || downloadUrl === sourceUrl) return blob
    resolvedDownloadUrl.value = downloadUrl
    return await fetchProtectedBlob(downloadUrl, signal)
  } catch {
    if (explicitDownloadUrl && explicitDownloadUrl !== sourceUrl) {
      resolvedDownloadUrl.value = explicitDownloadUrl
      return await fetchProtectedBlob(explicitDownloadUrl, signal)
    }
    return blob
  }
}

async function loadPreview() {
  abortActiveLoad()
  const sequence = ++loadSequence
  previewBlob.value = null
  loadError.value = ''
  resolvedDownloadUrl.value = String(artifact.value.download_url || artifact.value.downloadUrl || '').trim()
  if (!artifactPreviewStore.open) return

  const sourceUrl = resolveArtifactBinaryUrl(artifact.value)
  if (!sourceUrl) {
    loadError.value = t('该产物没有可读取的文件地址')
    return
  }

  const controller = new AbortController()
  loadController = controller
  previewLoading.value = true
  try {
    const downloaded = await fetchProtectedBlob(sourceUrl, controller.signal)
    const blob = await resolveLegacyPreviewBlob(downloaded, sourceUrl, controller.signal)
    if (sequence !== loadSequence || controller.signal.aborted) return
    previewBlob.value = blob instanceof Blob
      ? blob
      : new Blob([blob], { type: artifact.value.mime_type || 'application/octet-stream' })
  } catch (error) {
    if (controller.signal.aborted || sequence !== loadSequence) return
    loadError.value = error?.message || t('产物文件读取失败')
  } finally {
    if (sequence === loadSequence) previewLoading.value = false
    if (loadController === controller) loadController = null
  }
}

async function downloadArtifact() {
  const downloadUrl = resolvedDownloadUrl.value
    || artifact.value.download_url
    || artifact.value.downloadUrl
  if (!downloadUrl) return
  try {
    await downloadProtectedFile(
      { ...artifact.value, download_url: downloadUrl },
      artifact.value.file_name || title.value,
    )
  } catch (error) {
    message.error(error?.message || t('产物下载失败'))
  }
}

watch(
  () => [artifactPreviewStore.open, artifactPreviewStore.artifact],
  loadPreview,
  { immediate: true },
)

onBeforeUnmount(() => {
  loadSequence += 1
  abortActiveLoad()
})
</script>

<template>
  <a-drawer
    v-model:open="drawerOpen"
    placement="right"
    width="min(1280px, 92vw)"
    :closable="true"
    :destroy-on-close="true"
    class="global-artifact-preview-drawer"
    root-class-name="global-artifact-preview-drawer-root"
  >
    <template #title>
      <div class="artifact-preview-title">
        <span class="artifact-preview-title__icon" aria-hidden="true"><FileTextOutlined /></span>
        <div class="artifact-preview-title__text">
          <strong :title="title">{{ title }}</strong>
          <span>{{ fileFormat }}<template v-if="fileSize"> · {{ fileSize }}</template></span>
        </div>
      </div>
    </template>

    <template #extra>
      <div class="artifact-preview-actions">
        <a-tooltip :title="$t('重新加载')">
          <a-button :disabled="previewLoading" shape="circle" :aria-label="$t('重新加载')" @click="loadPreview">
            <ReloadOutlined />
          </a-button>
        </a-tooltip>
        <a-tooltip v-if="canDownload" :title="$t('下载原文件')">
          <a-button shape="circle" :aria-label="$t('下载原文件')" @click="downloadArtifact">
            <DownloadOutlined />
          </a-button>
        </a-tooltip>
      </div>
    </template>

    <div class="artifact-preview-shell">
      <div v-if="previewLoading" class="artifact-preview-state">
        <a-spin size="large" :tip="$t('正在读取文件...')" />
      </div>

      <a-result
        v-else-if="loadError"
        status="warning"
        :title="$t('文件预览加载失败')"
        :sub-title="loadError"
        class="artifact-preview-result"
      >
        <template #extra>
          <a-space>
            <a-button type="primary" @click="loadPreview">
              <ReloadOutlined /> {{ $t('重试') }} </a-button>
            <a-button v-if="canDownload" @click="downloadArtifact">
              <DownloadOutlined /> {{ $t('下载原文件') }} </a-button>
          </a-space>
        </template>
      </a-result>

      <ArtifactRenderer
        v-else-if="previewBlob"
        :artifact="artifact"
        :blob="previewBlob"
      />

      <div v-else class="artifact-preview-state">
        <a-empty :description="$t('暂无可预览内容')" />
      </div>
    </div>
  </a-drawer>
</template>

<style scoped>
.artifact-preview-title {
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 10px;
}

.artifact-preview-title__icon {
  width: 32px;
  height: 32px;
  flex: 0 0 auto;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-radius: 6px;
  background: #eef4ff;
  color: #2f54eb;
  font-size: 16px;
}

.artifact-preview-title__text {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 1px;
}

.artifact-preview-title__text strong {
  max-width: min(720px, 58vw);
  overflow: hidden;
  color: #262626;
  font-size: 14px;
  line-height: 20px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.artifact-preview-title__text span {
  color: #8c8c8c;
  font-size: 11px;
  line-height: 16px;
}

.artifact-preview-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-right: 8px;
}

.artifact-preview-shell {
  width: 100%;
  height: 100%;
  min-height: 0;
  overflow: hidden;
}

.artifact-preview-state,
.artifact-preview-result {
  width: 100%;
  height: 100%;
  min-height: 360px;
  display: flex;
  align-items: center;
  justify-content: center;
  background: #f4f6f8;
}

@media (max-width: 720px) {
  .artifact-preview-title__text strong {
    max-width: 52vw;
  }
}
</style>

<style>
.global-artifact-preview-drawer-root {
  z-index: 1250;
}

.global-artifact-preview-drawer-root .ant-drawer-content-wrapper {
  max-width: 100vw;
}

.global-artifact-preview-drawer-root .ant-drawer-header {
  min-height: 58px;
  padding: 10px 16px;
  border-bottom: 1px solid #e8e8e8;
}

.global-artifact-preview-drawer-root .ant-drawer-body {
  height: calc(100vh - 58px);
  padding: 0;
  overflow: hidden;
}

@media (max-width: 720px) {
  .global-artifact-preview-drawer-root .ant-drawer-content-wrapper {
    width: 100vw !important;
  }

  .global-artifact-preview-drawer-root .ant-drawer-header {
    padding-inline: 12px;
  }
}
</style>
