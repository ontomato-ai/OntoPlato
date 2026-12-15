<template>
  <section
    v-if="hasVisibleContent"
    class="ai-context-panel"
  >
    <div class="context-status-row">
      <span
        class="status-pill"
        :class="`tone-${model.status.tone}`"
      >
        {{ model.status.label }}
      </span>
      <span
        v-for="item in model.execution.checkpointItems"
        :key="item.label"
        class="checkpoint-chip"
      >
        {{ item.label }} {{ item.value }}
      </span>
      <button
        class="context-refresh"
        type="button"
        :title="$t('刷新运行状态')"
        @click="$emit('refresh')"
      >
        <ReloadOutlined />
      </button>
    </div>

    <div
      v-if="model.waiting.active"
      class="waiting-card"
    >
      <div class="waiting-title">
        <ExclamationCircleOutlined />
        <span>{{ $t('等待确认') }}</span>
      </div>
      <p>{{ model.waiting.question }}</p>
      <div
        v-if="model.waiting.options.length"
        class="waiting-options"
      >
        <button
          v-for="option in model.waiting.options"
          :key="option"
          type="button"
          @click="$emit('resume', { value: option, answer: option, source_message_id: model.waiting.sourceMessageId })"
        >
          {{ option }}
        </button>
      </div>
    </div>

    <a-collapse
      v-model:active-key="activeKeys"
      class="context-collapse"
      ghost
    >
      <a-collapse-panel
        v-if="model.execution.hasContent"
        key="execution"
        :header="$t('执行详情')"
      >
        <div
          v-if="model.execution.todos.length"
          class="context-list"
        >
          <div
            v-for="todo in model.execution.todos"
            :key="todo.id"
            class="context-row"
          >
            <CheckCircleOutlined class="row-icon" />
            <span class="row-title">{{ todo.text }}</span>
            <span class="row-status">{{ todo.statusLabel }}</span>
          </div>
        </div>
        <div
          v-if="model.execution.toolCalls.length"
          class="context-list tool-list"
        >
          <div
            v-for="tool in model.execution.toolCalls"
            :key="tool.id"
            class="context-row tool-row"
          >
            <ToolOutlined class="row-icon" />
            <div class="tool-main">
              <div class="tool-head">
                <span class="row-title">{{ tool.title }}</span>
                <span class="row-status">{{ tool.statusLabel }}</span>
              </div>
              <p v-if="tool.summary">{{ tool.summary }}</p>
              <p
                v-if="tool.errorMessage"
                class="tool-error"
              >
                {{ tool.errorMessage }}
              </p>
              <time v-if="tool.time">{{ tool.time }}</time>
            </div>
          </div>
        </div>
      </a-collapse-panel>

      <a-collapse-panel
        v-if="model.files.attachments.length || model.files.artifacts.length"
        key="files"
        :header="$t('会话文件')"
      >
        <div
          v-if="model.files.attachments.length"
          class="file-group"
        >
          <div class="file-group-title">{{ $t('上下文文件') }}</div>
          <a
            v-for="file in model.files.attachments"
            :key="file.id"
            class="file-row"
            :href="file.actionUrl || '#'"
            target="_blank"
            rel="noreferrer"
            @click="handleFileClick($event, file)"
          >
            <PaperClipOutlined />
            <span>{{ file.name }}</span>
            <em v-if="file.type">{{ file.type }}</em>
          </a>
        </div>
        <div
          v-if="model.files.artifacts.length"
          class="file-group"
        >
          <div class="file-group-title">{{ $t('治理产物') }}</div>
          <a
            v-for="artifact in model.files.artifacts"
            :key="artifact.id"
            class="file-row"
            :href="artifact.actionUrl || '#'"
            target="_blank"
            rel="noreferrer"
            @click="handleFileClick($event, artifact)"
          >
            <FileDoneOutlined />
            <span>{{ artifact.name }}</span>
            <em v-if="artifact.type">{{ artifact.type }}</em>
          </a>
        </div>
      </a-collapse-panel>
    </a-collapse>
  </section>
</template>

<script setup>
import { computed, ref } from 'vue'
import {
  CheckCircleOutlined,
  ExclamationCircleOutlined,
  FileDoneOutlined,
  PaperClipOutlined,
  ReloadOutlined,
  ToolOutlined,
} from '@ant-design/icons-vue'
import { buildAiContextPanelModel } from './aiContextPanelModel.js'

const props = defineProps({
  agentState: { type: Object, default: null },
})

defineEmits(['refresh', 'resume'])

const activeKeys = ref(['execution'])
const model = computed(() => buildAiContextPanelModel(props.agentState || {}))
const hasVisibleContent = computed(() => {
  return model.value.waiting.active
    || model.value.execution.hasContent
    || model.value.files.attachments.length
    || model.value.files.artifacts.length
})

function handleFileClick(event, item) {
  if (!item.actionUrl) event.preventDefault()
}
</script>

<style scoped>
.ai-context-panel {
  flex: 0 0 auto;
  padding: 8px 12px 6px;
  border-bottom: 1px solid #e2e8f0;
  background: linear-gradient(180deg, #f8fafc 0%, #fff 100%);
}

.context-status-row {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.status-pill,
.checkpoint-chip {
  display: inline-flex;
  align-items: center;
  min-width: 0;
  height: 22px;
  padding: 0 8px;
  border-radius: 6px;
  font-size: 12px;
  line-height: 20px;
  white-space: nowrap;
}

.status-pill {
  font-weight: 700;
}

.tone-running {
  color: #4338ca;
  background: #eef2ff;
}

.tone-waiting {
  color: #b45309;
  background: #fffbeb;
}

.tone-danger {
  color: #b91c1c;
  background: #fef2f2;
}

.tone-success {
  color: #047857;
  background: #ecfdf5;
}

.tone-muted,
.tone-idle {
  color: #64748b;
  background: #f1f5f9;
}

.checkpoint-chip {
  color: #64748b;
  background: #f1f5f9;
}

.context-refresh {
  width: 24px;
  height: 24px;
  display: inline-grid;
  place-items: center;
  margin-left: auto;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  background: #fff;
  color: #64748b;
  cursor: pointer;
}

.context-refresh:hover {
  color: #4f46e5;
  border-color: #c7d2fe;
}

.waiting-card {
  margin-top: 8px;
  padding: 8px;
  border: 1px solid #fde68a;
  border-radius: 8px;
  background: #fffbeb;
}

.waiting-title {
  display: flex;
  align-items: center;
  gap: 6px;
  color: #92400e;
  font-size: 12px;
  font-weight: 700;
}

.waiting-card p {
  margin: 6px 0 0;
  color: #78350f;
  font-size: 12px;
  line-height: 1.6;
}

.waiting-options {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 8px;
}

.waiting-options button {
  height: 24px;
  padding: 0 8px;
  border: 1px solid #f59e0b;
  border-radius: 6px;
  background: #fff;
  color: #92400e;
  cursor: pointer;
  font-size: 12px;
}

.context-collapse {
  margin-top: 4px;
}

.context-collapse :deep(.ant-collapse-header) {
  align-items: center !important;
  min-height: 30px;
  padding: 4px 0 !important;
  color: #334155 !important;
  font-size: 12px;
  font-weight: 700;
}

.context-collapse :deep(.ant-collapse-content-box) {
  padding: 2px 0 6px !important;
}

.context-list {
  display: grid;
  gap: 4px;
}

.tool-list {
  margin-top: 6px;
}

.context-row,
.file-row {
  display: grid;
  grid-template-columns: 18px minmax(0, 1fr) auto;
  align-items: center;
  gap: 6px;
  min-height: 28px;
  padding: 4px 6px;
  border: 1px solid #eef2f7;
  border-radius: 7px;
  background: #fff;
}

.tool-row {
  align-items: start;
}

.tool-main {
  min-width: 0;
  display: grid;
  grid-column: 2 / 4;
  gap: 2px;
}

.tool-head {
  min-width: 0;
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  align-items: center;
  gap: 6px;
}

.tool-main p {
  margin: 0;
  color: #64748b;
  font-size: 11px;
  line-height: 1.45;
  word-break: break-word;
}

.tool-main .tool-error {
  color: #b91c1c;
}

.tool-main time {
  color: #94a3b8;
  font-size: 11px;
  line-height: 1.4;
}

.row-icon {
  color: #64748b;
  font-size: 13px;
}

.row-title,
.file-row span {
  min-width: 0;
  overflow: hidden;
  color: #334155;
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.row-status,
.file-row em {
  color: #94a3b8;
  font-size: 11px;
  font-style: normal;
  white-space: nowrap;
}

.file-group + .file-group {
  margin-top: 8px;
}

.file-group-title {
  margin-bottom: 4px;
  color: #64748b;
  font-size: 11px;
  font-weight: 700;
}

.file-row {
  color: inherit;
  text-decoration: none;
}

.file-row + .file-row {
  margin-top: 4px;
}
</style>
