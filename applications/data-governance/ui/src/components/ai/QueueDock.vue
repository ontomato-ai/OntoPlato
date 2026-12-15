<script setup>
import { ref, computed, watch, onMounted, onUnmounted } from 'vue'
import {
  OrderedListOutlined,
  EditOutlined,
  DeleteOutlined,
  SendOutlined,
  CheckOutlined,
  CloseOutlined,
  DownOutlined,
  UpOutlined,
} from '@ant-design/icons-vue'
import { Tooltip, message } from 'ant-design-vue'
import { aiRuntime } from '@/api'
import { isDraftConversationId } from '@/utils/askSubmission.js'
import { t } from '@/i18n'

const props = defineProps({
  conversationId: { type: String, default: '' },
  running: { type: Boolean, default: false },
})

const emit = defineEmits(['steer'])

const items = ref([])
const loading = ref(false)
const collapsed = ref(true)
const editing = ref(null) // { queue_item_id, text }
const editDraft = ref('')
const busyId = ref(null)

const rowCount = computed(() => items.value.length)
const listVisible = computed(() => rowCount.value === 1 || !collapsed.value || editing.value)

async function fetchQueue() {
  if (!props.conversationId || isDraftConversationId(props.conversationId)) { items.value = []; return }
  loading.value = true
  try {
    const res = await aiRuntime.listConversationQueue(props.conversationId)
    items.value = Array.isArray(res) ? res : []
  } catch {
    // silent
  } finally {
    loading.value = false
  }
}

async function applyAction(action, payload) {
  if (!props.conversationId) return
  busyId.value = payload?.queueItemId || action
  try {
    await action(payload)
    await fetchQueue()
  } catch (e) {
    message.error(e?.response?.data?.message || t('操作失败'))
  } finally {
    busyId.value = null
  }
}

function startEdit(item) {
  editing.value = item.queue_item_id
  editDraft.value = item.content || ''
}

async function saveEdit(item) {
  const content = editDraft.value.trim()
  if (!content) { editing.value = null; return }
  await applyAction(
    () => aiRuntime.updateQueueItem(props.conversationId, item.queue_item_id, { content }),
    item,
  )
  editing.value = null
}

function cancelEdit() {
  editing.value = null
  editDraft.value = ''
}

async function removeItem(item) {
  await applyAction(
    () => aiRuntime.removeQueueItem(props.conversationId, item.queue_item_id),
    item,
  )
}

function steerItem(item) {
  emit('steer', {
    queueItemId: item.queue_item_id,
    content: item.content,
    executionContext: item.execution_context || null,
  })
}

function handleQueueChanged() {
  if (props.conversationId) fetchQueue()
}

watch(() => props.conversationId, () => {
  if (props.conversationId) fetchQueue()
  else items.value = []
})

onMounted(() => {
  if (props.conversationId) fetchQueue()
  window.addEventListener('harness:queue-changed', handleQueueChanged)
})

onUnmounted(() => {
  window.removeEventListener('harness:queue-changed', handleQueueChanged)
})
</script>

<template>
  <div v-if="rowCount" class="queue-dock" data-queue-dock>
    <div class="queue-panel">
      <button
        v-if="rowCount > 1"
        class="queue-header"
        type="button"
        :aria-expanded="listVisible"
        @click="collapsed = !collapsed"
      >
        <OrderedListOutlined class="queue-lead" />
        <span class="queue-count">{{ $t('\u007b0\u007d 条排队消息', [rowCount]) }}</span>
        <span class="queue-chevron"><UpOutlined v-if="listVisible" /><DownOutlined v-else /></span>
      </button>
      <ul v-if="listVisible" class="queue-list">
        <li v-for="item in items" :key="item.queue_item_id" class="queue-row">
          <OrderedListOutlined v-if="rowCount === 1" class="queue-lead" />
          <input
            v-if="editing === item.queue_item_id"
            v-model="editDraft"
            class="queue-edit-input"
            :aria-label="$t('编辑排队消息')"
            @keydown.enter="saveEdit(item)"
            @keydown.escape="cancelEdit()"
          />
          <span v-else class="queue-preview">{{ item.content }}</span>
          <div class="queue-actions">
            <template v-if="editing === item.queue_item_id">
              <Tooltip :title="$t('保存排队消息')" placement="bottom">
                <button class="queue-action" :aria-label="$t('保存排队消息')" :disabled="busyId || !editDraft.trim()" @click="saveEdit(item)"><CheckOutlined /></button>
              </Tooltip>
              <Tooltip :title="$t('取消编辑')" placement="bottom">
                <button class="queue-action" :aria-label="$t('取消编辑')" :disabled="busyId" @click="cancelEdit()"><CloseOutlined /></button>
              </Tooltip>
            </template>
            <template v-else>
              <Tooltip :title="$t('编辑排队消息')" placement="bottom">
                <button class="queue-action" :aria-label="$t('编辑排队消息')" :disabled="busyId" @click="startEdit(item)"><EditOutlined /></button>
              </Tooltip>
              <Tooltip :title="$t('删除排队消息')" placement="bottom">
                <button class="queue-action" :aria-label="$t('删除排队消息')" :disabled="busyId" @click="removeItem(item)"><DeleteOutlined /></button>
              </Tooltip>
              <Tooltip :title="running ? $t('插话发送（立即打断当前执行）') : $t('插话发送')" placement="bottom">
                <button class="queue-action queue-steer" :aria-label="$t('插话发送')" :disabled="busyId" @click="steerItem(item)"><SendOutlined /></button>
              </Tooltip>
            </template>
          </div>
        </li>
      </ul>
    </div>
  </div>
</template>

<style scoped>
.queue-dock {
  padding: 0 0 8px 0;
}
.queue-panel {
  font-size: 12px;
  color: #475569;
  background: #fbfcfe;
  border: 1px dashed #d7e0ec;
  border-radius: 6px;
  overflow: hidden;
}
.queue-header {
  display: flex;
  align-items: center;
  gap: 6px;
  width: 100%;
  padding: 6px 10px;
  border: none;
  background: transparent;
  color: #475569;
  cursor: pointer;
  font-size: 12px;
  text-align: left;
}
.queue-header:hover {
  background: #f1f5f9;
}
.queue-count {
  flex: 1;
}
.queue-chevron {
  color: #94a3b8;
}
.queue-list {
  list-style: none;
  margin: 0;
  padding: 0 10px 8px;
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 4px;
}
.queue-row {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}
.queue-lead {
  color: #6366f1;
  flex-shrink: 0;
}
.queue-preview {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.queue-edit-input {
  flex: 1;
  min-width: 0;
  font-size: 12px;
  border: 1px solid #6366f1;
  border-radius: 4px;
  padding: 2px 6px;
  outline: none;
}
.queue-actions {
  flex-shrink: 0;
  display: flex;
  gap: 2px;
}
.queue-action {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 22px;
  height: 22px;
  border: none;
  background: transparent;
  color: #94a3b8;
  border-radius: 4px;
  cursor: pointer;
  font-size: 13px;
}
.queue-action:hover:not(:disabled) {
  background: #e2e8f0;
  color: #475569;
}
.queue-action.queue-steer:hover:not(:disabled) {
  background: #e0e7ff;
  color: #4f46e5;
}
.queue-action:disabled {
  opacity: 0.4;
  cursor: default;
}
</style>