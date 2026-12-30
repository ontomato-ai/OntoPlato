<script setup>
import WorkbenchChangeTodoCenter from '@/views/project-workbench/WorkbenchChangeTodoCenter.vue'
import WorkbenchSourceChangeDetailDrawer from '@/views/project-workbench/WorkbenchSourceChangeDetailDrawer.vue'
const props = defineProps({ context: { type: Object, required: true } })
const {
  changeTodoCenterOpen,
  changeTodoInitialTab,
  workbenchChanges,
  changeProjectId,
  workbenchChangesLoading,
  changeTodoScopeIds,
  sourceTreeChangeProjection,
  locateSourceStructureChange,
  ontologyPendingPublishTodo,
  refreshChangeTodoCenter,
  handleSourceChangeDetailChanged,
  handleChangeCenterAiMerge,
  handleChangeCenterGotoPublish,
  sourceChangeDetailOpen,
  selectedSourceChange
} = props.context
</script>

<template>
  <WorkbenchChangeTodoCenter
    v-model:open="changeTodoCenterOpen"
    :initial-tab="changeTodoInitialTab"
    :changes="workbenchChanges"
    :project-id="changeProjectId"
    :loading="workbenchChangesLoading"
    :scope-ids="changeTodoScopeIds"
    :source-paths="sourceTreeChangeProjection.paths"
    @clear-scope="changeTodoScopeIds = []"
    @locate-source="locateSourceStructureChange"
    :ontology-pending-change="ontologyPendingPublishTodo"
    @refresh="refreshChangeTodoCenter"
    @changed="handleSourceChangeDetailChanged"
    @ai-merge="handleChangeCenterAiMerge"
    @goto-publish="handleChangeCenterGotoPublish"
  />
  <WorkbenchSourceChangeDetailDrawer
    v-model:open="sourceChangeDetailOpen"
    :project-id="changeProjectId"
    :change="selectedSourceChange"
    @changed="handleSourceChangeDetailChanged"
  />
</template>
