<template>
  <a-popconfirm v-if="canCancel" title="取消这次同步？已提交的数据和续跑位置会保留。"
    ok-text="取消同步" cancel-text="继续同步" @confirm="apply('cancel')">
    <a-button size="small" type="link" danger :loading="busy">取消同步</a-button>
  </a-popconfirm>
  <span v-if="batch?.scope_config?.checkpoint_expired">断点已过期，请发起新同步</span>
  <span v-else-if="batch?.needs_new_source_plan">修正来源数据或关系定义后，请发起新同步</span>
  <a-button v-if="canResume" size="small" type="link" :loading="busy" @click="apply('resume')">从断点续跑</a-button>
</template>

<script setup>
import { computed, ref } from 'vue'
import { message } from 'ant-design-vue'
import api from '@/api'

const props = defineProps({ projectId: [Number, String], batch: Object })
const emit = defineEmits(['changed'])
const busy = ref(false)
const canCancel = computed(() => ['draft', 'pending', 'queued', 'running', 'paused'].includes(props.batch?.status))
const canResume = computed(() => ['cancelled', 'failed', 'paused'].includes(props.batch?.status)
  && props.batch?.source_type === 'data_sync' && !props.batch?.scope_config?.checkpoint_expired && !props.batch?.needs_new_source_plan)

async function apply(action) {
  if (busy.value || !props.batch?.id) return
  busy.value = true
  try {
    const method = action === 'cancel' ? api.application.cancelReleaseBatch : api.application.resumeReleaseBatch
    await method(props.projectId, props.batch.id)
    message.success(action === 'cancel' ? '同步已取消' : '已按原计划排队续跑')
    emit('changed')
  } catch (error) {
    message.error(error.message || '同步操作失败')
  } finally {
    busy.value = false
  }
}
</script>
