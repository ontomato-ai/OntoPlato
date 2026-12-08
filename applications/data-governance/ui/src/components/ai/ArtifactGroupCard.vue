<template>
  <div class="artifact-groups" :aria-label="$t('AI 交付物')">
    <section
      v-for="group in groups"
      :key="group.id"
      class="artifact-group-card"
    >
      <!-- 用户 2026-09-30：**去掉卡片上方那行标题**（"<交付物名> / N 份文件 / 可下载"）——
           它与下面每条文件的名称重复，去掉后卡片更简洁；"可下载"由每行的「下载」按钮自证。
           原本放在卡面上的长描述，改为每条文件行里 **预览按钮旁边的 ⓘ 图标**，悬停才显示。 -->
      <div class="artifact-file-list">
        <div
          v-for="artifact in group.artifacts"
          :key="artifact.artifact_id || artifact.file_name || artifact.title"
          class="artifact-file-row"
        >
          <span class="artifact-file-icon" :class="artifactTone(artifact)" aria-hidden="true">
            <FileExcelOutlined v-if="artifactKind(artifact) === 'excel'" />
            <Html5Outlined v-else-if="artifactKind(artifact) === 'html'" />
            <FilePdfOutlined v-else-if="artifactKind(artifact) === 'pdf'" />
            <FileWordOutlined v-else-if="artifactKind(artifact) === 'docx'" />
            <FilePptOutlined v-else-if="artifactKind(artifact) === 'pptx'" />
            <FileImageOutlined v-else-if="artifactKind(artifact) === 'image'" />
            <AudioOutlined v-else-if="artifactKind(artifact) === 'audio'" />
            <VideoCameraOutlined v-else-if="artifactKind(artifact) === 'video'" />
            <FileTextOutlined v-else />
          </span>
          <div class="artifact-file-info">
            <strong :title="artifact.title">{{ artifact.title }}</strong>
            <span>{{ artifactFormat(artifact) }}<template v-if="artifact.content_size"> · {{ formatBytes(artifact.content_size) }}</template></span>
          </div>
          <div class="artifact-file-actions">
            <!-- 用户 2026-09-30：把"这份交付物的说明"收进 ⓘ —— 悬停才显示，放在预览按钮旁边。 -->
            <a-tooltip
              v-if="group.summary"
              :title="group.summary"
              placement="topRight"
              :overlay-style="{ maxWidth: '360px' }"
            >
              <button
                type="button"
                class="artifact-file-info-btn"
                :aria-label="$t('查看交付物说明')"
              >
                <InfoCircleOutlined />
              </button>
            </a-tooltip>
            <!-- 用户 2026-09-30：这几个动作**只留图标**（去掉文字，极简）；
                 并且与左边 ⓘ 图标**统一颜色**（同灰色、同悬停色），形成一排一致的轻量操作。 -->
            <a-tooltip
              v-if="artifact.preview_url || artifact.download_url"
              :title="$t('预览')"
              placement="topRight"
            >
              <button
                type="button"
                class="artifact-file-action-btn"
                :aria-label="$t('预览')"
                @click="previewArtifact(artifact)"
              >
                <EyeOutlined />
              </button>
            </a-tooltip>
            <a-tooltip
              v-if="artifact.download_url"
              :title="$t('下载')"
              placement="topRight"
            >
              <button
                type="button"
                class="artifact-file-action-btn"
                :aria-label="$t('下载')"
                @click="downloadArtifact(artifact)"
              >
                <DownloadOutlined />
              </button>
            </a-tooltip>
          </div>
        </div>
      </div>
    </section>

  </div>
</template>

<script setup>
import { message } from 'ant-design-vue'
import {
  AudioOutlined,
  DownloadOutlined,
  EyeOutlined,
  FileExcelOutlined,
  FileImageOutlined,
  FilePdfOutlined,
  FilePptOutlined,
  FileTextOutlined,
  FileWordOutlined,
  Html5Outlined,
  InfoCircleOutlined,
  VideoCameraOutlined,
} from '@ant-design/icons-vue'
import { useArtifactPreviewStore } from '@/stores/artifact-preview.js'
import {
  resolveArtifactFormatLabel,
  resolveArtifactPreviewKind,
} from '@/utils/artifactPreview.js'
import { downloadProtectedFile } from '@/utils/protectedDownload'
import { t } from '@/i18n'

defineProps({
  groups: {
    type: Array,
    default: () => [],
  },
})

const artifactPreviewStore = useArtifactPreviewStore()

function artifactKind(artifact) {
  return resolveArtifactPreviewKind(artifact)
}

function artifactTone(artifact) {
  const tones = {
    excel: 'tone-green',
    html: 'tone-blue',
    pdf: 'tone-red',
    docx: 'tone-blue',
    pptx: 'tone-orange',
    image: 'tone-purple',
    audio: 'tone-purple',
    video: 'tone-purple',
  }
  return tones[artifactKind(artifact)] || 'tone-slate'
}

function artifactFormat(artifact) {
  return resolveArtifactFormatLabel(artifact)
}

function formatBytes(value) {
  const size = Number(value)
  if (!Number.isFinite(size) || size <= 0) return ''
  if (size < 1024) return `${size} B`
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`
  return `${(size / (1024 * 1024)).toFixed(1)} MB`
}

function previewArtifact(artifact) {
  artifactPreviewStore.openArtifact(artifact)
}

async function downloadArtifact(artifact) {
  try {
    await downloadProtectedFile(artifact, artifact?.file_name || '治理产物')
  } catch (error) {
    message.error(error?.message || t('产物下载失败'))
  }
}

</script>

<style scoped>
/* 用户 2026-09-30：产物/文件区块**换成系统中性灰阶 + 精简** ——
   原来卡片底 #f8fbff、边框 #dbe5f0、头部图标 #e8f1ff+靛蓝、「可下载」徽标靛蓝、文件图标还分 6 种色调，
   整体偏蓝偏花。现在：底色/边框/悬停一律中性灰；徽标降为次要灰；**6 种图标色调统一为一色**（保留形状语义，不再靠颜色区分）。 */
.artifact-groups { display: flex; flex-direction: column; gap: 8px; margin: 8px 0 0 2px; max-width: 92%; }
.artifact-group-card { border: 1px solid #eef0f2; border-radius: 10px; background: #f8fafc; overflow: hidden; }
.artifact-group-header { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 10px 12px; border-bottom: 1px solid #eef0f2; }
.artifact-group-heading { min-width: 0; display: flex; align-items: center; gap: 8px; }
.artifact-group-icon { width: 28px; height: 28px; flex: 0 0 auto; display: inline-flex; align-items: center; justify-content: center; border-radius: 7px; background: #f1f5f9; color: #475569; }
.artifact-group-heading > div { min-width: 0; display: flex; flex-direction: column; gap: 2px; }
.artifact-group-heading strong { overflow: hidden; color: #1e293b; font-size: 13px; line-height: 18px; text-overflow: ellipsis; white-space: nowrap; }
.artifact-group-heading span:not(.artifact-group-icon) { color: #64748b; font-size: 11px; line-height: 15px; }
.artifact-group-badge { flex: 0 0 auto; color: #94a3b8; font-size: 11px; }
.artifact-group-summary { margin: 8px 12px 0; color: #64748b; font-size: 12px; line-height: 18px; }
.artifact-file-list { display: flex; flex-direction: column; gap: 1px; padding: 8px; }
.artifact-file-row { display: flex; align-items: center; gap: 9px; min-width: 0; padding: 8px; border-radius: 7px; background: #fff; }
.artifact-file-row:hover { background: #f1f5f9; }
.artifact-file-icon { width: 26px; height: 26px; flex: 0 0 auto; display: inline-flex; align-items: center; justify-content: center; border-radius: 6px; color: #64748b; background: #f1f5f9; font-size: 14px; }
/* 历史色调类保留（模板仍在用），但一律落到同一套中性色，避免"花"。 */
.artifact-file-icon.tone-green,
.artifact-file-icon.tone-blue,
.artifact-file-icon.tone-red,
.artifact-file-icon.tone-orange,
.artifact-file-icon.tone-purple,
.artifact-file-icon.tone-slate { color: #64748b; background: #f1f5f9; }
.artifact-file-info { min-width: 0; flex: 1; display: flex; flex-direction: column; gap: 2px; }
.artifact-file-info strong { overflow: hidden; color: #334155; font-size: 12px; line-height: 17px; text-overflow: ellipsis; white-space: nowrap; }
.artifact-file-info span { color: #94a3b8; font-size: 11px; line-height: 15px; }
.artifact-file-actions { flex: 0 0 auto; display: inline-flex; align-items: center; gap: 2px; }
/* 用户 2026-09-30：预览/下载改成**纯图标按钮**（去掉文字，极简）。 */
.artifact-file-action-btn { width: 24px; height: 24px; display: inline-grid; place-items: center; flex: 0 0 auto; padding: 0; border: 0; border-radius: 6px; background: transparent; color: #94a3b8; font-size: 13px; cursor: pointer; }
.artifact-file-action-btn:hover { background: #f1f5f9; color: #475569; }
/* 用户 2026-09-30：说明信息收进这个 ⓘ 按钮（悬停显示），**与上面两个动作按钮完全同色同尺寸**。 */
.artifact-file-info-btn { width: 24px; height: 24px; display: inline-grid; place-items: center; flex: 0 0 auto; padding: 0; border: 0; border-radius: 6px; background: transparent; color: #94a3b8; font-size: 13px; cursor: help; }
.artifact-file-info-btn:hover { background: #f1f5f9; color: #475569; }
@media (max-width: 640px) {
  .artifact-groups { max-width: 100%; }
  .artifact-file-row { align-items: flex-start; }
  .artifact-file-actions { flex-direction: column; align-items: flex-end; }
}
</style>


