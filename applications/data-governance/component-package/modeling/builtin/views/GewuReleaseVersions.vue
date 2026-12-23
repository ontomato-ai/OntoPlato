<script setup>
import WorkbenchGovernanceModal from '@/views/project-workbench/WorkbenchGovernanceModal.vue'
const props = defineProps({ context: { type: Object, required: true } })
const {
  governanceCenterTab,
  releaseProjectId,
  releaseOntologyVersionLabel,
  releaseOntologyDraftStateLabel,
  releaseOntologyVersionHint,
  releaseModalTabs,
  governanceVersionTab,
  releaseGovernanceSections,
  releaseVersionTabBadge,
  releaseLoading,
  releaseError,
  releaseCanPublish,
  governanceTodoState,
  releasePendingCandidatePhase,
  releasePendingCandidateVersion,
  governanceTodoCenterOpen,
  openGovernanceVersionTab,
  loadReleaseChainState,
  handleReleaseSectionAction,
  handleReleaseRowAction,
  changeGovernanceTopTab,
  loadCandidateValidation
} = props.context
</script>

<template>
  <WorkbenchGovernanceModal embedded
    :open="governanceCenterTab==='version'"
    :project-id="releaseProjectId"
    :ontology-version-label="releaseOntologyVersionLabel"
    :ontology-draft-state-label="releaseOntologyDraftStateLabel"
    :ontology-version-hint="releaseOntologyVersionHint"
    :tabs="releaseModalTabs"
    :active-tab="governanceVersionTab"
    :sections="releaseGovernanceSections"
    :get-tab-badge="releaseVersionTabBadge"
    :loading="releaseLoading"
    :error="releaseError"
    :publish-ready="releaseCanPublish"
    :publish-blocking-count="governanceTodoState.blockingCount"
    :publish-candidate-phase="releasePendingCandidatePhase"
    :publish-pending-version="releasePendingCandidateVersion"
    @update:open="governanceTodoCenterOpen=$event"
    @open-tab="openGovernanceVersionTab"
    @retry="loadReleaseChainState"
    @section-action="handleReleaseSectionAction"
    @row-action="handleReleaseRowAction"
    @open-todos="changeGovernanceTopTab('check')"
    @go-to-publish-check="changeGovernanceTopTab('check')"
    @view-candidate-check="loadCandidateValidation" />
</template>
