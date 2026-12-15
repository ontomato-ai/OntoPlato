<template>
  <div
    v-if="resolvedActions.length"
    class="workbench-empty-actions"
  >
    <a-button
      v-for="action in resolvedActions"
      :key="action.key"
      :type="action.primary ? 'primary' : 'default'"
      size="small"
      :aria-label="action.ariaLabel || action.label"
      :title="action.tooltip || action.label"
      @click="emit('action', action)"
    >
      <component :is="actionIcon(action.iconKey)" />
      <span>{{ action.label }}</span>
    </a-button>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import {
  FolderAddOutlined,
  PlusOutlined,
  ThunderboltOutlined,
  UploadOutlined,
} from '@ant-design/icons-vue'
import { getWorkbenchPrimaryActions } from '../workbenchConfig'

const props = defineProps({
  tab: { type: String, default: '' },
  actions: { type: Array, default: null },
})

const emit = defineEmits(['action'])

const resolvedActions = computed(() => (
  Array.isArray(props.actions)
    ? props.actions
    : getWorkbenchPrimaryActions(props.tab)
))

function actionIcon(iconKey = '') {
  if (iconKey === 'upload') return UploadOutlined
  if (iconKey === 'plus') return PlusOutlined
  if (iconKey === 'folder-add') return FolderAddOutlined
  return ThunderboltOutlined
}
</script>

<style scoped>
.workbench-empty-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-top: 16px;
}

.workbench-empty-actions :deep(.ant-btn) {
  min-height: 32px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  padding-inline: 13px;
}

.workbench-empty-actions :deep(.ant-btn > span) {
  line-height: 20px;
}
</style>
