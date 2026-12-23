<script setup>
import WorkbenchOntologyLockModal from '@/views/project-workbench/WorkbenchOntologyLockModal.vue'
const props = defineProps({ context: { type: Object, required: true } })
const {
  ontologyLockModal,
  nativeLockRows,
  ontologyLockSaving,
  nativeModelContext,
  submitNativeLock,
  submitNativeUnlock
} = props.context
</script>

<template>
  <WorkbenchOntologyLockModal
    :open="ontologyLockModal.open"
    :mode="ontologyLockModal.mode"
    :targets="ontologyLockModal.targets"
    :locks="nativeLockRows"
    :loading="ontologyLockSaving"
    :can-edit="nativeModelContext.canEditStructure"
    @update:open="ontologyLockModal.open=$event"
    @submit-lock="submitNativeLock"
    @submit-unlock="submitNativeUnlock" />
</template>
