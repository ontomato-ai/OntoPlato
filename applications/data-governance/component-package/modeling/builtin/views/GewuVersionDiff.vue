<script setup>
import WorkbenchVersionDiffCanvas from '@/views/project-workbench/WorkbenchVersionDiffCanvas.vue'
const props = defineProps({ context: { type: Object, required: true } })
const {
  releaseDiffOpen,
  releaseDiffLoading,
  releaseDiffData
} = props.context
</script>

<template>
  <WorkbenchVersionDiffCanvas
    v-model:open="releaseDiffOpen"
    :loading="releaseDiffLoading"
    :draft-graph="releaseDiffData.draftGraph"
    :target-graph="releaseDiffData.targetGraph"
    :source-label="releaseDiffData.sourceLabel||'当前草稿'"
    :target-label="releaseDiffData.targetLabel"
    :diff="releaseDiffData.diff" />
</template>
