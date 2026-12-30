<script setup>
import { connectView } from '../view-state.mjs'
import WorkbenchGovernanceTodoCenter from '@/views/project-workbench/WorkbenchGovernanceTodoCenter.vue'
const props = defineProps({ context: { type: Object, required: true } })
const {
  governanceTodoCenterOpen,
  governanceCenterTab,
  governanceTodoState,
  governanceCheckPending,
  governanceCheckState,
  releaseCanPublish,
  releasePendingCandidateVersion,
  releasePendingCandidatePhase,
  releasePendingCandidateReady,
  releaseLatestPublishedVersion,
  governanceRates,
  governanceAttributeCoverage,
  changeGovernanceTopTab,
  runGovernanceCheck,
  handleGovernanceTodoAction,
  prefillGovernanceBatchAi,
  openReleasePublishModal,
  openGovernanceVersionTab
} = props.context

connectView('checkTab',governanceCenterTab,changeGovernanceTopTab,key=>key==='check'||key==='version')
connectView('checksOpen',governanceTodoCenterOpen,open=>{governanceTodoCenterOpen.value=open},value=>typeof value==='boolean')
</script>

<template>
  <WorkbenchGovernanceTodoCenter
    :open="governanceTodoCenterOpen"
    :active-top-tab="governanceCenterTab"
    :items="governanceTodoState.items"
    :blocking-count="governanceTodoState.blockingCount"
    :ignored-count="governanceTodoState.ignoredCount"
    :loading="governanceCheckPending"
    :active-ai="governanceCheckState?.active_ai===true"
    :check-state="governanceCheckState"
    :stats="governanceTodoState.stats"
    :can-publish="releaseCanPublish"
    :publish-steps="governanceTodoState.publishSteps"
    :pending-candidate-version="releasePendingCandidateVersion"
    :pending-candidate-phase="releasePendingCandidatePhase"
    :pending-candidate-ready="releasePendingCandidateReady"
    :latest-published-version="releaseLatestPublishedVersion"
    :field-coverage-rate="governanceRates.fieldCoverageRate"
    :attribute-mapping-rate="governanceRates.attributeMappingRate"
    :source-disposition-rate="governanceRates.sourceDispositionRate"
    :source-disposition-unhandled-count="governanceRates.unhandledCount"
    :attribute-coverage="governanceAttributeCoverage"
    @update:open="governanceTodoCenterOpen=$event"
    @update:active-top-tab="changeGovernanceTopTab"
    @refresh="runGovernanceCheck"
    @action="handleGovernanceTodoAction"
    @batch-ai="prefillGovernanceBatchAi"
    @publish="openReleasePublishModal"
    @view-candidate="openGovernanceVersionTab('candidates')">
  <template #version-panel>
   <slot name="versions" />
  </template>
 </WorkbenchGovernanceTodoCenter>
</template>
