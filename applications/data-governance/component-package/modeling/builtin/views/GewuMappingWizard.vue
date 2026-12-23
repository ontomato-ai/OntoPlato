<script setup>
import WorkbenchManualModelingWorkbench from '@/views/project-workbench/WorkbenchManualModelingWorkbench.vue'
const props = defineProps({ context: { type: Object, required: true } })
const {
  directMappingOpen,
  nativeModelContext,
  nativeReportSourceTables,
  workingGraph,
  syncWorking,
  openWizardCanvas,
  openWizardScope
} = props.context
</script>

<template>
  <WorkbenchManualModelingWorkbench
    v-model:open="directMappingOpen" mode="prefill"
    :project-id="nativeModelContext.projectId"
    :ontology-id="nativeModelContext.ontologyId"
    :source-schema-tables="nativeReportSourceTables"
    :initial-step="0"
    :initial-entities="workingGraph.classes"
    @committed="syncWorking"
    @deleted="syncWorking"
    @open-canvas="openWizardCanvas"
    @open-modeling-scope="openWizardScope" />
</template>
