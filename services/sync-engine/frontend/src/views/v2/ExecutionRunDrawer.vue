<template>
  <a-drawer
    :open="open"
    title="执行详情"
    width="720"
    :body-style="{ padding: '16px 20px' }"
    @close="close"
  >
    <a-spin :spinning="loading">
      <template v-if="detail">
        <div class="run-head">
          <a-tag :color="runStatusMeta(detail.status).color">{{ runStatusMeta(detail.status).label }}</a-tag>
          <strong>{{ detail.id }}</strong>
          <span>{{ detail.kind === 'build' ? '脚本发布' : (detail.result?.dry_run ? '连接校验' : '流程执行') }}</span>
        </div>

        <a-alert
          v-if="detail.error_message"
          type="error"
          show-icon
          :message="detail.error_message"
          class="run-alert"
        />
        <a-alert
          v-else-if="detail.result?.dry_run"
          type="success"
          show-icon
          :message="detail.result.message || '连接校验通过，未执行脚本'"
          class="run-alert"
        />

        <div v-if="nodeEntries.length" class="run-nodes">
          <article v-for="[nodeId, node] in nodeEntries" :key="nodeId" class="run-node">
            <header>
              <div>
                <strong>{{ nodeId }}</strong>
                <span v-if="node.exit_code !== undefined">退出码 {{ node.exit_code }}</span>
                <span v-if="node.condition_passed !== undefined">
                  条件：{{ node.condition_passed ? '通过' : '未通过' }}
                </span>
              </div>
              <a-tag :color="nodeState(node).color">{{ nodeState(node).label }}</a-tag>
            </header>
            <a-alert
              v-if="node.error_message"
              type="error"
              show-icon
              :message="node.error_message"
              class="run-alert"
            />
            <pre v-if="node.log" class="run-log">{{ node.log }}</pre>
            <pre v-if="node.output" class="run-output">{{ formatJson(node.output) }}</pre>
          </article>
        </div>
        <a-empty v-else-if="!detail.result?.dry_run" description="暂无节点日志" />
      </template>
    </a-spin>

    <template #footer>
      <a-button v-if="isActive" danger :loading="cancelling" @click="cancel">取消运行</a-button>
      <a-button v-if="canRetry" :loading="retrying" @click="retry">恢复未完成节点</a-button>
      <a-button @click="close">关闭</a-button>
    </template>
  </a-drawer>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { message, Modal } from 'ant-design-vue'
import { scriptExecution } from '@/api'
import { runStatusMeta, unwrap } from './v2Utils.js'

const props = defineProps({
  open: { type: Boolean, default: false },
  projectId: { type: [Number, String], default: null },
  runId: { type: String, default: '' },
})
const emit = defineEmits(['update:open', 'refresh'])

const loading = ref(false)
const detail = ref(null)
const cancelling = ref(false)
const retrying = ref(false)
let timer = null

const isActive = computed(() => ['queued', 'running', 'pending'].includes(String(detail.value?.status)))
const canRetry = computed(() => detail.value?.kind === 'dag'
  && ['failed', 'cancelled', 'interrupted'].includes(String(detail.value?.status)))
const nodeEntries = computed(() => {
  const nodes = detail.value?.result?.nodes
  return nodes && typeof nodes === 'object' ? Object.entries(nodes) : []
})

function close() {
  stopPolling()
  emit('update:open', false)
}

function stopPolling() {
  if (timer) {
    window.clearTimeout(timer)
    timer = null
  }
}

async function load() {
  if (!props.projectId || !props.runId) return
  try {
    detail.value = unwrap(await scriptExecution.detail(props.projectId, props.runId))
    if (isActive.value) {
      stopPolling()
      timer = window.setTimeout(load, 2500)
    } else {
      stopPolling()
      emit('refresh')
    }
  } catch (err) {
    message.error(err?.message || '执行详情加载失败')
  } finally {
    loading.value = false
  }
}

async function cancel() {
  cancelling.value = true
  try {
    await scriptExecution.cancel(props.projectId, props.runId)
    message.success('已请求取消，已提交的数据不会回滚')
    await load()
  } catch (err) {
    message.error(err?.message || '取消失败')
  } finally {
    cancelling.value = false
  }
}

function retry() {
  Modal.confirm({
    title: '恢复未完成节点？',
    content: '已完成节点会复用原结果。请先核对中断节点在目标端已提交的数据，确认副作用；不会回滚历史。',
    okText: '确认恢复',
    cancelText: '取消',
    onOk: async () => {
      retrying.value = true
      try {
        await scriptExecution.retry(props.projectId, props.runId, true)
        message.success('已提交恢复，为新的一次运行')
        close()
        emit('refresh')
      } catch (err) {
        message.error(err?.message || '恢复失败')
      } finally {
        retrying.value = false
      }
    },
  })
}

function nodeState(node = {}) {
  const explicit = String(node.status || '').toLowerCase()
  if (explicit) return runStatusMeta(explicit)
  if (node.error_message) return { label: '失败', color: 'error' }
  if (node.exit_code === 0) return { label: '完成', color: 'success' }
  if (node.exit_code !== undefined) return { label: '失败', color: 'error' }
  return { label: '完成', color: 'success' }
}

function formatJson(value) {
  try {
    return JSON.stringify(value, null, 2)
  } catch {
    return String(value)
  }
}

watch(() => [props.open, props.runId], ([open]) => {
  if (!open) {
    stopPolling()
    return
  }
  loading.value = true
  detail.value = null
  load()
})

onBeforeUnmount(stopPolling)
</script>

<style scoped>
.run-head {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 10px;
}
.run-head strong {
  color: #111827;
  font-size: 13px;
}
.run-head span {
  margin-left: auto;
  color: #64748b;
  font-size: 12px;
}
.run-alert {
  margin: 10px 0;
}
.run-nodes {
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin-top: 12px;
}
.run-node {
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  overflow: hidden;
}
.run-node header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 10px 12px;
  background: #f8fafc;
  border-bottom: 1px solid #eef2f7;
}
.run-node header div {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}
.run-node header strong {
  color: #111827;
  font-size: 12px;
}
.run-node header span {
  color: #64748b;
  font-size: 11px;
}
.run-log,
.run-output {
  margin: 0;
  padding: 10px 12px;
  max-height: 220px;
  overflow: auto;
  background: #0f172a;
  color: #d1fae5;
  font-size: 11px;
  line-height: 1.6;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.run-output {
  background: #f8fafc;
  color: #334155;
  border-top: 1px solid #eef2f7;
}
</style>
