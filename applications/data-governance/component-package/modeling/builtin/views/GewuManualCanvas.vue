<script setup>
import ManualWorkspace from 'gewu-manual-workspace'
const props = defineProps({ context: { type: Object, required: true } })
const {
  manualOpen,
  manualMountKey,
  canvasSession,
  manualHostRootStyle,
  syncWorking,
  notice,
  handleSelectPanel
} = props.context
</script>

<template>
  <ManualWorkspace
    v-if="manualOpen"
    :key="manualMountKey"
    :session="canvasSession"
    :bounds="manualHostRootStyle"
    @leave="manualOpen=false;canvasSession=null;syncWorking().catch(e=>notice=e.message)"
    @sources="manualOpen=false;canvasSession=null;handleSelectPanel('ontology.data')" />
</template>
