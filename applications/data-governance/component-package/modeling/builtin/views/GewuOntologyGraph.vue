<script setup>
import { useMember, useMemberOutput } from '@ontomato/sdk/panel'
import { connectView } from '../view-state.mjs'
import NativeWorkbench from '../../adapters/NativeWorkbench.vue'
import { message as antMessage } from 'ant-design-vue'
const props = defineProps({ context: { type: Object, required: true } })
const {
  graphKey,
  directPreview,
  graphRef,
  graph,
  graphTree,
  treeExpanded,
  nativeTreeSelectedKeys,
  graphViewMode,
  relationDomainFilter,
  graphSavedPositions,
  domainFrames,
  current,
  nativeLocks,
  nativeModelContext,
  nativeOntologyModel,
  nativeDetailNode,
  safeSections,
  selectTree,
  changeGraphView,
  handleNativeSelectNode,
  handleNativeSelectRelation,
  handleNativeOpenDetail,
  manualAction,
  openModelReport,
  openGraphDataPreview,
  openReportCoverage,
  handleNativeExternalSync,
  handleGraphSaveLayout,
  handleNativeOntologyRowAction,
  handleNativeTreeAction,
  handleNativeModuleAction,
  handleNativePublishVersion,
  handleNativeCreateObject,
  handleNativeCreateRelation,
  handleNativeDeleteGraphTarget,
  handleNativeReloadLayout,
  handleNativeOntologyLockSelection,
  handleNativeOntologyLockBatch,
  handleNativeOntologyLockManage,
  handleNativeStructureUpdated,
  handleNativeEditObject,
  handleNativeDeleteObject,
  handleNativeDetailAction,
  detailKey,
  selected
} = props.context

connectView('graphView',graphViewMode,changeGraphView,key=>['semantic','process'].includes(key))
// These keys identify DataGov items, not platform ontology records.
const member = useMember()
for (const [key,type] of [['selectedNode','ontology_object'],['selectedEdge','ontology_relationship']]) {
  if (member.projection.outputs?.[key]?.kind === 'scalar') {
    useMemberOutput(key, () => current.value?.type === type ? current.value.id : null)
  }
}
</script>

<template>
  <NativeWorkbench
    :key="graphKey"
    :draft-view="!!directPreview"
    @draft-blocked="antMessage.warning('当前为只读会话视图，请先返回工作稿。')"
    ref="graphRef"
    :graph="graph"
    :graph-tree="graphTree"
    :expanded-keys="treeExpanded"
    :selected-keys="nativeTreeSelectedKeys"
    :view-mode="graphViewMode"
    :relation-domain-filter="relationDomainFilter"
    :saved-positions="directPreview?{}:graphSavedPositions"
    :domain-frames="domainFrames"
    :selected-object-name="current?.focus||''"
    :selected-relation-key="current?.type==='ontology_relationship'?current.id:''"
    :selected-relation-group-key="''"
    :relation-neighborhood-depth="0"
    :governance-issue-flags="{}"
    :ontology-locks="directPreview?[]:nativeLocks"
    :affected-class-names="[]"
    :ontology-id="!directPreview && nativeModelContext.loaded ? nativeModelContext.ontologyId : 0"
    :ontology-model="directPreview?null:nativeOntologyModel"
    :detail-open="Boolean(nativeDetailNode)"
    :detail-node="nativeDetailNode"
    :detail-sections="safeSections"
    :detail-title="nativeDetailNode?.title||''"
    :can-edit-structure="!directPreview && nativeModelContext.loaded && nativeModelContext.canEditStructure"
    :can-create-object="!directPreview && nativeModelContext.loaded && nativeModelContext.canCreateObject"
    :relation-editing-supported="!directPreview && nativeModelContext.relationEditingSupported"
    :modeling-scope-can-edit="!directPreview && nativeModelContext.modelingScopeCanEdit"
    :project-id="nativeModelContext.loaded ? nativeModelContext.projectId : 0"
    @tree-expand="treeExpanded=$event"
    @tree-select="selectTree"
    @update:view-mode="changeGraphView"
    @update:relation-domain-filter="relationDomainFilter=$event"
    @update:domain-frames="domainFrames=$event"
    @select-node="handleNativeSelectNode"
    @select-relation="handleNativeSelectRelation"
    @open-detail="handleNativeOpenDetail"
    @open-modeling-canvas="manualAction('manual-modeling-canvas')"
    @open-modeling-report="openModelReport"
    @open-data-preview="openGraphDataPreview"
    @open-business-questions="openReportCoverage('问答支撑')"
    @external-ontology-sync="handleNativeExternalSync"
    @save-layout-request="handleGraphSaveLayout"
    @open-field-coverage="openReportCoverage('字段覆盖')"
    @open-mapping-coverage="openReportCoverage('映射覆盖')"
    @ontology-row-action="handleNativeOntologyRowAction"
    @modeling-action="manualAction"
    @tree-action="handleNativeTreeAction"
    @module-action="handleNativeModuleAction"
    @publish-version="handleNativePublishVersion"
    @create-object="handleNativeCreateObject"
    @create-relation="handleNativeCreateRelation"
    @delete-graph-target="handleNativeDeleteGraphTarget"
    @reload-layout="handleNativeReloadLayout"
    @ontology-lock-selection="handleNativeOntologyLockSelection"
    @ontology-lock-batch="handleNativeOntologyLockBatch"
    @ontology-lock-manage="handleNativeOntologyLockManage"
    @ontology-structure-updated="handleNativeStructureUpdated"
    @open-edit-object="handleNativeEditObject"
    @edit-object="handleNativeEditObject"
    @delete-object="handleNativeDeleteObject"
    @detail-action="handleNativeDetailAction"
    @close-detail="detailKey='';selected=null"
 />
</template>
