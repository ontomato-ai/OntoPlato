<template>
  <a-modal
    :open="open"
    :footer="null"
    :mask-closable="false"
    :closable="false"
    :width="560"
    wrap-class-name="structure-recognition-modal"
    @update:open="onUpdateOpen"
  >
    <template #title>
      <div class="sr-title">
        <strong>{{ $t('读取表结构') }}</strong>
        <span class="sr-subtitle">{{ target?.datasourceName || '' }}</span>
      </div>
    </template>

    <div class="sr-body">
      <div v-if="isCompleted" class="sr-state">
        <CheckCircleFilled class="sr-icon sr-icon--success" />
        <div class="sr-state-copy">
          <strong>{{ $t('解析完成') }}</strong>
          <em>{{ $t('已读取 \u007b0\u007d 张表，左侧数据来源树已刷新。', [status.table_count || 0]) }}</em>
        </div>
      </div>

      <div v-else-if="isFailed" class="sr-state">
        <CloseCircleFilled class="sr-icon sr-icon--error" />
        <div class="sr-state-copy">
          <strong>{{ $t('读取失败') }}</strong>
          <em>{{ errorText }}</em>
        </div>
      </div>

      <div v-else class="sr-state">
        <a-spin />
        <div class="sr-state-copy">
          <strong>{{ statusLabel }}</strong>
          <em>{{ $t('正在后台确定性读取表结构（DDL + 受控采样）并生成字段语义，完成后会自动刷新左侧数据来源树。') }}</em>
        </div>
      </div>

      <div class="sr-actions">
        <a-button
          v-if="isRunning"
          type="link"
          @click="close"
        > {{ $t('后台继续，稍后自动刷新') }} </a-button>
        <a-button v-else type="primary" @click="close"> {{ $t('知道了') }} </a-button>
        <a-button v-if="isFailed" type="link" @click="retry"> {{ $t('重新读取') }} </a-button>
      </div>
    </div>
  </a-modal>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { CheckCircleFilled, CloseCircleFilled } from '@ant-design/icons-vue'
import api from '@/api'
import { t } from '@/i18n'

const props = defineProps({
  open: {
    type: Boolean,
    default: false,
  },
  projectId: {
    type: [Number, String],
    default: null,
  },
  target: {
    type: Object,
    default: null,
  },
})

const emit = defineEmits(['update:open', 'completed', 'failed'])

const status = ref(null)
const polling = ref(false)
let pollTimer = null
let completedEmitted = false

const isCompleted = computed(() => (
  status.value?.stage === 'completed'
  || status.value?.ingestion_status === 'schema_recognized'
  || status.value?.status === 'connected'
))
const isFailed = computed(() => status.value?.stage === 'failed' || status.value?.status === 'connection_failed')
const isRunning = computed(() => !isCompleted.value && !isFailed.value)
const statusLabel = computed(() => (
  status.value?.stage_label
  || (status.value ? t('正在读取表结构…') : t('已排队，等待后台读取'))
))
const errorText = computed(() => status.value?.error || t('结构读取失败，请检查数据库连接后重试。'))

function stopPolling() {
  polling.value = false
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
  }
}

async function poll() {
  const target = props.target
  if (!target?.datasourceId || !props.projectId) return
  try {
    const res = await api.dataAccess.getStructureRecognitionStatus(target.datasourceId, props.projectId)
    const data = res?.data || res || {}
    status.value = data
    if (isCompleted.value) {
      stopPolling()
      if (!completedEmitted) {
        completedEmitted = true
        emit('completed', data)
      }
    } else if (isFailed.value) {
      stopPolling()
      emit('failed', data)
    }
  } catch (error) {
    // 轮询期间的瞬时错误不打断进度展示，保持上次状态继续等下一轮。
  }
}

function startPolling() {
  stopPolling()
  if (!props.target?.datasourceId) return
  completedEmitted = false
  status.value = null
  polling.value = true
  void poll()
  pollTimer = setInterval(() => {
    if (!polling.value) return
    void poll()
  }, 1500)
}

watch(() => props.target?.datasourceId, (id) => {
  if (id) startPolling()
  else {
    stopPolling()
    status.value = null
  }
}, { immediate: true })

function onUpdateOpen(value) {
  emit('update:open', value)
}

function close() {
  emit('update:open', false)
}

async function retry() {
  const target = props.target
  if (!target?.datasourceId || !props.projectId) return
  try {
    await api.dataAccess.recognizeConnectionStructure(target.datasourceId, props.projectId)
  } catch (error) {
    // 即使重试提交失败也继续轮询，让用户看到后端真实状态。
  }
  startPolling()
}

onBeforeUnmount(() => {
  stopPolling()
})
</script>

<style scoped>
.sr-title {
  display: flex;
  align-items: baseline;
  gap: 8px;
}

.sr-subtitle {
  color: #94a3b8;
  font-size: 12px;
  font-weight: 400;
}

.sr-body {
  padding: 4px 2px 0;
}

.sr-state {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  padding: 16px;
  border: 1px solid rgba(226, 232, 240, 0.92);
  border-radius: 12px;
  background: linear-gradient(180deg, rgba(255, 255, 255, 0.94), rgba(248, 250, 255, 0.86));
}

.sr-state-copy {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}

.sr-state-copy strong {
  font-size: 14px;
  color: #0f172a;
}

.sr-state-copy em {
  font-style: normal;
  color: #64748b;
  font-size: 13px;
  line-height: 20px;
}

.sr-icon {
  font-size: 22px;
  flex: none;
  margin-top: 1px;
}

.sr-icon--success {
  color: #059669;
}

.sr-icon--error {
  color: #dc2626;
}

.sr-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  margin-top: 16px;
}
</style>
