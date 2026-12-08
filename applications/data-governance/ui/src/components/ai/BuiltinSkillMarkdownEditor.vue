<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { message, Modal } from 'ant-design-vue'
import { skills as skillsApi } from '@/api'
import { t } from '@/i18n'
import { renderMarkdownDocument, MARKDOWN_HIGHLIGHT_MAX_CHARS } from '@/utils/markdownDocument.js'
import WorkbenchSegmentedTabs from '@/views/project-workbench/components/WorkbenchSegmentedTabs.vue'

type MarkdownFile = { path: string; content: string; revision: string }

const props = defineProps<{ skillId: string; skillLabel: string }>()
const emit = defineEmits<{ close: []; saved: [] }>()
const files = ref<string[]>([])
const path = ref('')
const savedFile = ref<MarkdownFile | null>(null)
const draft = ref('')
const mode = ref('preview')
const loading = ref(false)
const saving = ref(false)
const error = ref('')
let readSequence = 0

const dirty = computed(() => !!savedFile.value && savedFile.value.content !== draft.value)
const fileOptions = computed(() => files.value.map(file => ({ value: file, label: file })))
const modes = computed(() => [
  { key: 'preview', label: t('预览') },
  { key: 'source', label: t('Markdown 源码') },
])
const previewSource = computed(() => path.value === 'SKILL.md'
  ? draft.value.replace(/^---[ \t]*\r?\n[\s\S]*?^---[ \t]*(?:\r?\n|$)/m, '')
  : draft.value)
const previewHtml = computed(() => mode.value === 'preview' && previewSource.value.length <= MARKDOWN_HIGHLIGHT_MAX_CHARS
  ? renderMarkdownDocument(previewSource.value)
      .replace(/<table>([\s\S]*?)<\/table>/g, '<div class="markdown-table-scroll"><table>$1</table></div>')
  : '')

function unwrap<T>(response: { data?: T } | T): T {
  return ((response as { data?: T })?.data ?? response) as T
}

async function loadFile(nextPath?: string) {
  const sequence = ++readSequence
  loading.value = true
  savedFile.value = null
  draft.value = ''
  error.value = ''
  try {
    let selected = nextPath
    if (!selected) {
      const list = unwrap<string[]>(await skillsApi.listBuiltinMarkdown(props.skillId))
      if (sequence !== readSequence) return
      files.value = list
      selected = list[0]
    }
    if (!selected) return
    path.value = selected
    const file = unwrap<MarkdownFile>(await skillsApi.getBuiltinMarkdown(props.skillId, selected))
    if (sequence !== readSequence) return
    savedFile.value = file
    draft.value = file.content
  } catch (cause: any) {
    if (sequence === readSequence) error.value = cause?.message || t('文件加载失败')
  } finally {
    if (sequence === readSequence) loading.value = false
  }
}

function discardOrRun(action: () => void) {
  if (saving.value) return
  if (!dirty.value) { action(); return }
  Modal.confirm({
    title: t('放弃未保存的修改？'),
    okText: t('放弃修改'),
    cancelText: t('继续编辑'),
    onOk: action,
  })
}

async function save() {
  if (!savedFile.value || !dirty.value || loading.value || saving.value) return
  saving.value = true
  try {
    const file = unwrap<MarkdownFile>(await skillsApi.saveBuiltinMarkdown(props.skillId, {
      file_path: path.value,
      content: draft.value,
      expected_revision: savedFile.value.revision,
    }))
    savedFile.value = file
    draft.value = file.content
    message.success(t('Skill 已保存，后续运行使用新版本'))
    emit('saved')
  } finally {
    saving.value = false
  }
}

watch(() => props.skillId, () => {
  files.value = []
  path.value = ''
  mode.value = 'preview'
  void loadFile()
}, { immediate: true })
</script>

<template>
  <a-modal
    :open="true"
    :title="skillLabel"
    width="min(960px, calc(100vw - 32px))"
    :mask-closable="false"
    :closable="!saving"
    :keyboard="!saving"
    @cancel="discardOrRun(() => emit('close'))"
  >
    <div class="skill-markdown-editor">
      <div class="markdown-editor-toolbar">
        <a-select
          :value="path || undefined"
          :options="fileOptions"
          :aria-label="$t('Markdown 文件')"
          :disabled="saving || loading"
          class="markdown-file-select"
          show-search
          @change="(file: string) => discardOrRun(() => loadFile(file))"
        />
        <div class="markdown-modes">
          <WorkbenchSegmentedTabs v-model="mode" :options="modes" :aria-label="$t('Markdown 显示方式')" />
        </div>
      </div>
      <a-spin :spinning="loading">
        <div v-if="error" class="markdown-load-error" role="alert">
          <span>{{ error }}</span>
          <a-button size="small" @click="loadFile(path || undefined)">{{ $t('重试') }}</a-button>
        </div>
        <template v-else-if="savedFile">
          <a-textarea
            v-if="mode === 'source'"
            v-model:value="draft"
            :aria-label="$t('Markdown 源码')"
            :disabled="saving"
            class="markdown-source"
            :spellcheck="false"
          />
          <div v-else class="markdown-preview">
            <div v-if="previewHtml" class="markdown-body" v-html="previewHtml" />
            <pre v-else>{{ previewSource }}</pre>
          </div>
        </template>
      </a-spin>
    </div>
    <template #footer>
      <div class="markdown-editor-footer">
        <span class="markdown-save-note">{{ $t('保存后应用于后续 Skill 加载') }}</span>
        <a-space>
          <a-button :disabled="saving" @click="discardOrRun(() => emit('close'))">{{ $t('关闭') }}</a-button>
          <a-button type="primary" :loading="saving" :disabled="!dirty || loading" @click="save().catch(() => {})">
            {{ $t('保存并生效') }}
          </a-button>
        </a-space>
      </div>
    </template>
  </a-modal>
</template>

<style scoped>
.skill-markdown-editor { display: grid; grid-template-columns: minmax(0, 1fr); gap: 12px; }
.markdown-editor-toolbar, .markdown-editor-footer { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px 16px; }
.markdown-file-select { width: min(100%, 440px); min-width: 0; }
.markdown-modes { display: flex; justify-content: center; }
.markdown-source, .markdown-preview { width: 100%; min-width: 0; height: min(54vh, 550px); overflow: auto; }
.markdown-source { font-family: ui-monospace, Consolas, monospace; line-height: 1.65; resize: none; }
.markdown-preview { padding: 14px 16px; border: 1px solid var(--color-border, #e2e8f0); border-radius: 8px; overflow-wrap: anywhere; }
.markdown-preview :deep(img) { max-width: 100%; height: auto; }
.markdown-preview :deep(.markdown-table-scroll), .markdown-preview :deep(.markdown-body pre) { max-width: 100%; }
.markdown-preview > pre { white-space: pre-wrap; overflow-wrap: anywhere; }
.markdown-save-note { color: var(--text-secondary, #64748b); font-size: 12px; }
.markdown-load-error { display: flex; gap: 12px; align-items: center; justify-content: space-between; padding: 12px; border-radius: 8px; background: #fef2f2; color: #b91c1c; }
</style>
