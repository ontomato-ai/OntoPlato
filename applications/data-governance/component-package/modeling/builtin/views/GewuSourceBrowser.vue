<script setup>
import ModelingSource from './ModelingSource.vue'
const props = defineProps({ context: { type: Object, required: true } })
const {
  workbenchChanges,
  openChangeTodoCenter,
  openTreeStructureChanges,
  refreshChangeTodoCenter,
  rightActivePanel,
  sourcePage,
  bridge,
  resources,
  fromTable,
  locate,
  handleSourceAiAction
} = props.context
</script>

<template>
  <ModelingSource
    :changes="workbenchChanges"
    @records="openChangeTodoCenter([], 'records')"
    @structure="openTreeStructureChanges"
    @reload-changes="refreshChangeTodoCenter"
    :active="rightActivePanel==='ontology.data'"
    ref="sourcePage"
    :bridge="bridge"
    :resources="resources"
    @model="fromTable"
    @locate="locate"
    @action="handleSourceAiAction" />
</template>
