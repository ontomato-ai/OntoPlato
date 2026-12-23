<script setup>
import WorkbenchReleaseWaiverModal from '@/views/project-workbench/WorkbenchReleaseWaiverModal.vue'
const props = defineProps({ context: { type: Object, required: true } })
const {
  releaseWaiverOpen,
  releaseSelectedCandidate,
  releaseActiveSnapshot,
  releaseFindings,
  releaseWaiverSubmitting,
  submitReleaseWaiver
} = props.context
</script>

<template>
  <WorkbenchReleaseWaiverModal
    v-model:open="releaseWaiverOpen"
    :candidate="releaseSelectedCandidate"
    :snapshot="releaseActiveSnapshot"
    :findings="releaseFindings"
    :loading="releaseWaiverSubmitting"
    @submit="submitReleaseWaiver" />
</template>
