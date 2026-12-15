import { defineStore } from 'pinia'
import { ref } from 'vue'

export const useArtifactPreviewStore = defineStore('artifact-preview', () => {
  const open = ref(false)
  const artifact = ref(null)

  function openArtifact(value) {
    if (!value || typeof value !== 'object') return
    artifact.value = { ...value }
    open.value = true
  }

  function closePreview() {
    open.value = false
    artifact.value = null
  }

  return {
    open,
    artifact,
    openArtifact,
    closePreview,
  }
})
