<script setup>
import WorkbenchModelingReportModal from '@/views/project-workbench/WorkbenchModelingReportModal.vue'
const props = defineProps({ context: { type: Object, required: true } })
const {
  reportOpen,
  reportData,
  handleModelReportAction
} = props.context
</script>

<template>
  <WorkbenchModelingReportModal
    v-if="reportOpen&&reportData"
    v-model:open="reportOpen"
    :report="reportData"
    @report-action="handleModelReportAction" />
</template>
