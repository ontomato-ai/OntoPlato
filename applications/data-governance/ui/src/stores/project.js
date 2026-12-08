import { browserStorage as localStorage } from '@/utils/browserStorage.js'
/**
 * 项目 Store - 对接后端 API
 */
import { defineStore } from 'pinia'
import { ref, computed } from 'vue'
import api from '@/api'
import { useAuthzStore } from '@/stores/authz'
import { useDataAccessStore } from '@/stores/data-access'
import { useOntologyStore } from '@/stores/ontology'

export const useProjectStore = defineStore('project', () => {
  // ========== 状态 ==========
  const projects = ref([])
  const currentProjectId = ref(null)
  const currentProject = ref(null)
  const switchingProjectId = ref(null)
  const loading = ref(false)
  const error = ref(null)
  let sessionVersion = 0

  // ========== 计算属性 ==========
  const activeProjects = computed(() => {
    return projects.value.filter(p => p.status === 'active')
  })
  const projectSwitchPending = computed(() => switchingProjectId.value !== null)

  function beginProjectSwitch(projectId) {
    const nextProjectId = Number(projectId)
    if (!Number.isInteger(nextProjectId) || nextProjectId <= 0) return
    if (nextProjectId === Number(currentProjectId.value)) {
      switchingProjectId.value = null
      return
    }
    switchingProjectId.value = nextProjectId
  }

  function finishProjectSwitch(projectId) {
    if (switchingProjectId.value !== Number(projectId)) return
    switchingProjectId.value = null
  }

  function cancelProjectSwitch(projectId) {
    finishProjectSwitch(projectId)
  }

  function resetProjectScopedStores() {
    try { useOntologyStore().reset() } catch (err) { console.warn('Failed to reset ontology store on project switch:', err) }
    try { useDataAccessStore().reset() } catch (err) { console.warn('Failed to reset data access store on project switch:', err) }
  }

  // ========== 项目列表 ==========

  /**
   * 获取项目列表
   */
  async function fetchProjects(params = {}) {
    const requestSessionVersion = sessionVersion
    loading.value = true
    error.value = null
    try {
      const response = await api.projects.list(params)
      if (requestSessionVersion !== sessionVersion) return projects.value
      // response 已经是 response.data（由 request.ts 拦截器处理）
      // 如果后端返回数组，直接使用；如果返回 { projects: [...] }，提取 projects
      projects.value = Array.isArray(response) ? response : (response.projects || [])
      // 校验当前路由建立的项目状态，避免继续引用已删除或无权访问的项目。
      if (currentProjectId.value) {
        const selectedProject = projects.value.find(
          project => Number(project.id) === Number(currentProjectId.value)
        )
        if (!selectedProject) {
          setCurrentProject(null)
        } else if (!currentProject.value || currentProject.value.id !== currentProjectId.value) {
          currentProject.value = selectedProject
        }
      }
      return projects.value
    } catch (err) {
      if (requestSessionVersion !== sessionVersion) return projects.value
      error.value = err.message
      console.error('Failed to fetch projects:', err)
      throw err
    } finally {
      if (requestSessionVersion === sessionVersion) loading.value = false
    }
  }

  /**
   * 获取单个项目
   */
  async function fetchProject(projectId) {
    const requestedProjectId = Number(projectId)
    const requestSessionVersion = sessionVersion
    loading.value = true
    error.value = null
    try {
      const response = await api.projects.get(projectId)
      if (requestSessionVersion !== sessionVersion) return null
      // response 已经是 response.data（由 request.ts 拦截器处理）
      if (Number(currentProjectId.value) === requestedProjectId) {
        currentProject.value = response
      }
      return response
    } catch (err) {
      if (requestSessionVersion !== sessionVersion) return null
      error.value = err.message
      console.error('Failed to fetch project:', err)
      throw err
    } finally {
      if (requestSessionVersion === sessionVersion) loading.value = false
    }
  }

  /**
   * 创建项目
   */
  async function createProject(projectData) {
    loading.value = true
    error.value = null
    try {
      const response = await api.projects.create(projectData)
      // response 已经是 response.data（由 request.ts 拦截器处理）
      projects.value.unshift(response)
      await useAuthzStore().loadPermissionSnapshot(true)
      return response
    } catch (err) {
      error.value = err.message
      console.error('Failed to create project:', err)
      throw err
    } finally {
      loading.value = false
    }
  }

  /**
   * 更新项目
   */
  async function updateProject(projectId, projectData) {
    loading.value = true
    error.value = null
    try {
      const response = await api.projects.update(projectId, projectData)
      // response 已经是 response.data（由 request.ts 拦截器处理）
      const index = projects.value.findIndex(p => p.id === projectId)
      if (index !== -1) {
        projects.value[index] = response
      }
      if (currentProject.value?.id === projectId) {
        currentProject.value = response
      }
      return response
    } catch (err) {
      error.value = err.message
      console.error('Failed to update project:', err)
      throw err
    } finally {
      loading.value = false
    }
  }

  /**
   * 收藏/取消收藏项目
   */
  async function toggleFavorite(projectId, isFavorite) {
    try {
      const response = await api.projects.toggleFavorite(projectId, isFavorite)
      const index = projects.value.findIndex(p => p.id === projectId)
      if (index !== -1) {
        projects.value[index] = response
      }
      if (currentProject.value?.id === projectId) {
        currentProject.value = response
      }
      return response
    } catch (err) {
      console.error('Failed to toggle favorite:', err)
      throw err
    }
  }

  /**
   * 删除项目
   */
  async function deleteProject(projectId) {
    loading.value = true
    error.value = null
    try {
      await api.projects.delete(projectId)
      projects.value = projects.value.filter(p => p.id !== projectId)
      if (currentProjectId.value === projectId) {
        setCurrentProject(null)
      }
    } catch (err) {
      error.value = err.message
      console.error('Failed to delete project:', err)
      throw err
    } finally {
      loading.value = false
    }
  }

  // ========== 项目成员 ==========

  /**
   * 获取项目成员
   */
  async function fetchMembers(projectId) {
    loading.value = true
    error.value = null
    try {
      const response = await api.projects.getMembers(projectId)
      // response 已经是 response.data（由 request.ts 拦截器处理）
      return Array.isArray(response) ? response : (response.members || [])
    } catch (err) {
      error.value = err.message
      console.error('Failed to fetch members:', err)
      throw err
    } finally {
      loading.value = false
    }
  }

  /**
   * 添加项目成员
   */
  async function addMember(projectId, memberData) {
    loading.value = true
    error.value = null
    try {
      const response = await api.projects.addMember(projectId, memberData)
      // response 已经是 response.data（由 request.ts 拦截器处理）
      return response
    } catch (err) {
      error.value = err.message
      console.error('Failed to add member:', err)
      throw err
    } finally {
      loading.value = false
    }
  }

  /**
   * 移除项目成员
   */
  async function removeMember(projectId, userId) {
    loading.value = true
    error.value = null
    try {
      await api.projects.removeMember(projectId, userId)
    } catch (err) {
      error.value = err.message
      console.error('Failed to remove member:', err)
      throw err
    } finally {
      loading.value = false
    }
  }

  // ========== 当前项目 ==========

  /**
   * 设置当前项目
   */
  function setCurrentProject(projectId, verifiedProject = null) {
    const previousProjectId = currentProjectId.value ? Number(currentProjectId.value) : null
    const nextProjectId = projectId ? Number(projectId) : null
    localStorage.removeItem('currentProjectId')
    if (previousProjectId !== nextProjectId) {
      resetProjectScopedStores()
    }

    currentProjectId.value = nextProjectId
    if (nextProjectId) {
      // 尝试从缓存获取项目详情
      const cached = verifiedProject
        || (Number(currentProject.value?.id) === nextProjectId ? currentProject.value : null)
        || projects.value.find(p => Number(p.id) === nextProjectId)
      if (cached) {
        currentProject.value = cached
        return Promise.resolve(cached)
      } else {
        // 如果缓存中没有，尝试从后端获取
        return fetchProject(nextProjectId).catch((err) => {
          console.error(err)
          return null
        })
      }
    } else {
      currentProject.value = null
      return Promise.resolve(null)
    }
  }

  function forgetUnavailableProject(projectId) {
    projects.value = projects.value.filter(project => Number(project.id) !== Number(projectId))
  }

  /**
   * 清理旧版本遗留的浏览器级项目缓存。
   */
  function clearLegacyProjectSelection() {
    localStorage.removeItem('currentProjectId')
  }

  // ========== 工具方法 ==========

  /**
   * 清除错误
   */
  function clearError() {
    error.value = null
  }

  /**
   * 重置状态
   */
  function reset() {
    sessionVersion += 1
    localStorage.removeItem('currentProjectId')
    resetProjectScopedStores()
    projects.value = []
    currentProjectId.value = null
    currentProject.value = null
    switchingProjectId.value = null
    loading.value = false
    error.value = null
  }

  return {
    // 状态
    projects,
    currentProjectId,
    currentProject,
    switchingProjectId,
    loading,
    error,

    // 计算属性
    activeProjects,
    projectSwitchPending,

    // 项目
    fetchProjects,
    fetchProject,
    createProject,
    updateProject,
    toggleFavorite,
    deleteProject,

    // 成员
    fetchMembers,
    addMember,
    removeMember,

    // 当前项目
    setCurrentProject,
    forgetUnavailableProject,
    clearLegacyProjectSelection,
    beginProjectSwitch,
    finishProjectSwitch,
    cancelProjectSwitch,

    // 工具
    clearError,
    reset
  }
})
