<template>
  <div class="v2-target-actions" :class="{ 'is-compact': compact }">
    <a-tooltip v-if="showDataSync" title="发起数据同步" placement="bottom">
      <a-button
        type="text"
        size="small"
        class="v2-target-icon-btn is-primary"
        aria-label="发起数据同步"
        @click="emit('sync')"
      >
        <SyncOutlined />
      </a-button>
    </a-tooltip>
    <a-tooltip v-if="showSemanticSync" title="发起语义同步" placement="bottom">
      <a-button
        type="text"
        size="small"
        class="v2-target-icon-btn is-primary"
        aria-label="发起语义同步"
        @click="emit('semantic')"
      >
        <SendOutlined />
      </a-button>
    </a-tooltip>
    <a-tooltip v-if="showIndexes" title="查看索引维护状态" placement="bottom">
      <a-button
        type="text"
        size="small"
        class="v2-target-icon-btn"
        aria-label="索引维护"
        @click="emit('indexes')"
      >
        <PartitionOutlined />
      </a-button>
    </a-tooltip>
    <a-tooltip title="测试连接" placement="bottom">
      <a-button
        type="text"
        size="small"
        class="v2-target-icon-btn"
        :class="{ 'is-testing': testing }"
        :loading="testing"
        :disabled="testing"
        aria-label="测试连接"
        @click="emit('test')"
      >
        <ApiOutlined v-if="!testing" />
      </a-button>
    </a-tooltip>
    <a-tooltip title="编辑目标" placement="bottom">
      <a-button
        type="text"
        size="small"
        class="v2-target-icon-btn"
        aria-label="编辑目标"
        @click="emit('edit')"
      >
        <EditOutlined />
      </a-button>
    </a-tooltip>
    <a-popconfirm
      title="删除这个目标系统？已有同步记录的目标会要求二次确认。"
      ok-text="删除"
      cancel-text="取消"
      @confirm="emit('delete')"
    >
      <a-tooltip title="删除目标" placement="bottom">
        <a-button
          type="text"
          size="small"
          danger
          class="v2-target-icon-btn"
          aria-label="删除目标"
        >
          <DeleteOutlined />
        </a-button>
      </a-tooltip>
    </a-popconfirm>
  </div>
</template>

<script setup>
import {
  ApiOutlined,
  DeleteOutlined,
  EditOutlined,
  PartitionOutlined,
  SendOutlined,
  SyncOutlined,
} from '@ant-design/icons-vue'

defineProps({
  testing: { type: Boolean, default: false },
  showDataSync: { type: Boolean, default: false },
  showSemanticSync: { type: Boolean, default: false },
  showIndexes: { type: Boolean, default: false },
  compact: { type: Boolean, default: false },
})
const emit = defineEmits(['sync', 'semantic', 'test', 'edit', 'delete', 'indexes'])
</script>

<style scoped>
.v2-target-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 3px;
  margin-top: 3px;
}
.v2-target-actions.is-compact {
  margin-top: 0;
  flex-wrap: nowrap;
}
.v2-target-icon-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 26px;
  min-width: 26px;
  height: 26px;
  padding: 0;
  border-radius: 7px;
  color: #64748b;
  font-size: 15px;
}
.v2-target-icon-btn.is-primary {
  background: #eef2ff;
  color: #4338ca;
}
.v2-target-icon-btn.is-primary:hover {
  background: #e0e7ff !important;
  color: #3730a3 !important;
}
.v2-target-icon-btn.is-testing,
.v2-target-icon-btn.is-testing:hover {
  background: #eef2ff !important;
  color: #4338ca !important;
  cursor: wait;
}
.v2-target-icon-btn.is-testing :deep(.ant-btn-loading-icon) {
  margin-inline-end: 0 !important;
}
</style>
