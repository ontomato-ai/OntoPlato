<template>
  <div class="script-code-editor">
    <div class="script-code-editor-bar">
      <span class="script-code-editor-lang">{{ languageLabel }}</span>
      <span class="script-code-editor-hint">行号 / 语法高亮 / 自动换行</span>
    </div>
    <div ref="container" class="script-code-editor-body" :style="{ height }" />
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import * as monaco from 'monaco-editor/esm/vs/editor/editor.api'
import EditorWorker from 'monaco-editor/esm/vs/editor/editor.worker?worker'
// 只注册脚本需要的语言，避免把整套 Monaco 语言包打进插件。
import 'monaco-editor/esm/vs/basic-languages/python/python.contribution'
import 'monaco-editor/esm/vs/basic-languages/java/java.contribution'
import 'monaco-editor/esm/vs/basic-languages/javascript/javascript.contribution'
import 'monaco-editor/min/vs/editor/editor.main.css'

const props = defineProps({
  modelValue: { type: String, default: '' },
  language: { type: String, default: 'python' },
  height: { type: String, default: '460px' },
})
const emit = defineEmits(['update:modelValue'])

const container = ref(null)
let editor = null
let suppressChange = false

const languageLabel = computed(() => ({
  python: 'Python',
  java: 'Java',
  javascript: 'JavaScript',
}[props.language] || props.language))

function monacoLanguage(value) {
  return { python: 'python', java: 'java', javascript: 'javascript' }[value] || 'plaintext'
}

function setupWorkers() {
  if (window.MonacoEnvironment) return
  window.MonacoEnvironment = {
    getWorker() {
      return new EditorWorker()
    },
  }
}

onMounted(() => {
  setupWorkers()
  if (!container.value) return
  editor = monaco.editor.create(container.value, {
    value: props.modelValue || '',
    language: monacoLanguage(props.language),
    theme: 'vs-dark',
    fontSize: 13,
    lineHeight: 21,
    minimap: { enabled: false },
    scrollBeyondLastLine: false,
    automaticLayout: true,
    wordWrap: 'on',
    tabSize: 4,
    insertSpaces: true,
    renderWhitespace: 'selection',
    padding: { top: 12, bottom: 12 },
    scrollbar: { verticalScrollbarSize: 8, horizontalScrollbarSize: 8 },
    overviewRulerBorder: false,
  })
  editor.onDidChangeModelContent(() => {
    if (suppressChange) return
    emit('update:modelValue', editor.getValue())
  })
})

watch(() => props.modelValue, value => {
  if (!editor || editor.getValue() === (value || '')) return
  suppressChange = true
  editor.setValue(value || '')
  suppressChange = false
})

watch(() => props.language, value => {
  if (!editor) return
  monaco.editor.setModelLanguage(editor.getModel(), monacoLanguage(value))
})

onBeforeUnmount(() => {
  editor?.dispose()
  editor = null
})
</script>

<style scoped>
.script-code-editor {
  overflow: hidden;
  border: 1px solid #dbe3ee;
  border-radius: 10px;
  background: #0f172a;
}
.script-code-editor-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 7px 12px;
  border-bottom: 1px solid #1e293b;
  background: #111c2e;
}
.script-code-editor-lang {
  color: #c7d2fe;
  font-size: 11px;
  font-weight: 600;
}
.script-code-editor-hint {
  color: #64748b;
  font-size: 10.5px;
}
.script-code-editor-body {
  width: 100%;
}
</style>
