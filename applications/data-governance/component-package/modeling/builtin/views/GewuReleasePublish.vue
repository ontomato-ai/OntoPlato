<script setup>
import WorkbenchFirstPublishModal from '@/views/project-workbench/WorkbenchFirstPublishModal.vue'
const props = defineProps({ context: { type: Object, required: true } })
const {
  releaseFirstPublishOpen,
  releaseFirstPublishVersion,
  releaseFirstPublishSubmitting,
  releaseFirstPublishPreparing,
  releaseFirstPublishError,
  releaseLatestPublishedVersion,
  releaseFirstPublishPublishedVersion,
  releaseFirstPublishBlockedHint,
  releaseFirstPublishBlockedKind,
  releasePublishedDelivery,
  platformOntologyPublish,
  publishPlatformOntologyDefinition,
  refreshPlatformPublishPreview,
  confirmFirstPublish,
  openReleasePublishModal,
  goToSyncFromPublish,
  goToGovernanceFromFirstPublish,
  initializeReleaseTarget
} = props.context
</script>

<template>
  <WorkbenchFirstPublishModal
    v-model:open="releaseFirstPublishOpen"
    :version="releaseFirstPublishVersion"
    :submitting="releaseFirstPublishSubmitting"
    :preparing="releaseFirstPublishPreparing"
    :prepare-error="releaseFirstPublishError"
    :first-publish="!releaseLatestPublishedVersion"
    :published-version="releaseFirstPublishPublishedVersion"
    :blocked-hint="releaseFirstPublishBlockedHint"
    :blocked-kind="releaseFirstPublishBlockedKind"
    :delivery="releasePublishedDelivery"
    :platform-publish="platformOntologyPublish"
    @publish-platform="publishPlatformOntologyDefinition"
    @check-platform-publish="refreshPlatformPublishPreview"
    @confirm="confirmFirstPublish"
    @retry="openReleasePublishModal"
    @go-to-sync="goToSyncFromPublish"
    @go-to-governance="goToGovernanceFromFirstPublish"
    @initialize-target="initializeReleaseTarget" />
</template>
