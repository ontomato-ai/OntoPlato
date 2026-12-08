import { defineStore } from 'pinia'
import { computed, ref } from 'vue'

function resolveInitialProjectId() {
  const params = new URLSearchParams(window.location.search)
  return Number(params.get('projectId') || params.get('project_id') || localStorage.getItem('currentProjectId') || 0) || null
}

export const useProjectStore = defineStore('project', () => {
  const currentProjectId = ref(resolveInitialProjectId())
  const currentProject = ref(currentProjectId.value ? { id: currentProjectId.value } : null)
  const projects = ref([])

  const hasCurrentProject = computed(() => Boolean(currentProjectId.value))

  function setCurrentProject(projectOrId) {
    const id = Number(typeof projectOrId === 'object' ? projectOrId?.id : projectOrId)
    currentProjectId.value = id || null
    currentProject.value = id ? { ...(typeof projectOrId === 'object' ? projectOrId : {}), id } : null
    if (id) localStorage.setItem('currentProjectId', String(id))
  }

  function clearCurrentProject() {
    currentProjectId.value = null
    currentProject.value = null
    localStorage.removeItem('currentProjectId')
  }

  return {
    currentProjectId,
    currentProject,
    projects,
    hasCurrentProject,
    setCurrentProject,
    clearCurrentProject,
  }
})
