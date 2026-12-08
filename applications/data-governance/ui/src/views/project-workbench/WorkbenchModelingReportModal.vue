<template>
  <a-drawer
    :open="open"
    width="min(1180px, 82vw)"
    placement="right"
    :body-style="{ padding: 0, background: '#f8fafc' }"
    :destroy-on-close="false"
    root-class-name="workbench-modeling-report-modal"
    @close="$emit('update:open', false)"
  >
    <template #title>
      <div class="modeling-report-modal-title">
        <strong>{{ $t('建模报告') }}</strong>
        <span>{{ $t('查看当前本体模型的健康度、完整性和待处理问题') }}</span>
      </div>
    </template>

    <div class="modeling-report-modal-body">
      <WorkbenchModelingReportPanel
        :report="report"
        @generate-report="$emit('report-action', $event)"
        @report-action="$emit('report-action', $event)"
      />
    </div>
  </a-drawer>
</template>

<script setup>
import WorkbenchModelingReportPanel from './WorkbenchModelingReportPanel.vue'

defineProps({
  open: {
    type: Boolean,
    default: false,
  },
  report: {
    type: Object,
    default: () => ({}),
  },
})

defineEmits(['update:open', 'report-action'])
</script>

<style scoped>
.modeling-report-modal-title {
  min-width: 0;
  display: flex;
  align-items: baseline;
  gap: 10px;
}

.modeling-report-modal-title strong {
  color: #0f172a;
  font-size: 16px;
}

.modeling-report-modal-title span {
  color: #64748b;
  font-size: 12px;
  font-weight: 400;
}

.modeling-report-modal-body {
  padding: 12px;
  overflow: auto;
  background: #f8fafc;
}

@media (max-width: 720px) {
  .modeling-report-modal-title {
    align-items: flex-start;
    flex-direction: column;
    gap: 2px;
  }
}
</style>
