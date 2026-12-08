import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import api from '@/api'

export const useTaskStore = defineStore('task', () => {
  const tasks = ref([])
  const panelItems = ref([])
  const projectOverviewItems = ref([])
  const currentTask = ref(null)
  const pagination = ref({
    total: 0,
    page: 1,
    page_size: 20
  })
  const stats = ref({
    total_count: 0,
    in_progress_count: 0,
    failed_count: 0,
    attention_required_count: 0,
    succeeded_count: 0
  })
  const loading = ref(false)
  const error = ref(null)
  let sessionVersion = 0

  const inProgressCount = computed(() => stats.value.in_progress_count || 0)
  const failedCount = computed(() => stats.value.failed_count || 0)

  const addTask = (task) => {
    tasks.value.push(task)
  }

  const updateTask = (taskId, updates) => {
    const index = tasks.value.findIndex(t => t.id === taskId)
    if (index !== -1) {
      tasks.value[index] = { ...tasks.value[index], ...updates }
    }
  }

  const removeTask = (taskId) => {
    tasks.value = tasks.value.filter(t => t.id !== taskId)
  }

  const getTask = (taskId) => {
    return tasks.value.find(t => t.id === taskId)
  }

  const normalizeTaskItem = (item) => ({
    ...item,
    id: item.task_ref,
    unread: false
  })

  async function fetchPanel(params = {}, config = {}) {
    const requestSessionVersion = sessionVersion
    loading.value = true
    error.value = null
    try {
      const response = await api.taskCenter.getPanel(params, config)
      if (requestSessionVersion !== sessionVersion) return panelItems.value
      const payload = response.data || response || {}
      panelItems.value = (payload.items || []).map(normalizeTaskItem)
      stats.value = {
        ...stats.value,
        total_count: payload.total_count || 0,
        in_progress_count: payload.in_progress_count || 0,
        failed_count: payload.failed_count || 0,
        attention_required_count: payload.attention_required_count || 0
      }
      return panelItems.value
    } catch (err) {
      if (requestSessionVersion !== sessionVersion) return panelItems.value
      error.value = err.message
      console.error('Failed to fetch task panel:', err)
      throw err
    } finally {
      if (requestSessionVersion === sessionVersion) loading.value = false
    }
  }

  async function fetchProjectOverview(projectId, params = {}, config = {}) {
    if (!projectId) {
      projectOverviewItems.value = []
      return []
    }
    const requestSessionVersion = sessionVersion
    loading.value = true
    error.value = null
    try {
      const response = await api.taskCenter.getProjectOverview(projectId, params, config)
      if (requestSessionVersion !== sessionVersion) return projectOverviewItems.value
      const payload = response.data || response || {}
      projectOverviewItems.value = (payload.items || []).map(normalizeTaskItem)
      return projectOverviewItems.value
    } catch (err) {
      if (requestSessionVersion !== sessionVersion) return projectOverviewItems.value
      error.value = err.message
      console.error('Failed to fetch project task overview:', err)
      throw err
    } finally {
      if (requestSessionVersion === sessionVersion) loading.value = false
    }
  }

  async function fetchItems(params = {}) {
    const requestSessionVersion = sessionVersion
    loading.value = true
    error.value = null
    try {
      const response = await api.taskCenter.listItems(params)
      if (requestSessionVersion !== sessionVersion) return tasks.value
      const payload = response.data || response || {}
      tasks.value = (payload.items || []).map(normalizeTaskItem)
      pagination.value = {
        total: payload.total ?? tasks.value.length,
        page: payload.page ?? params.page ?? 1,
        page_size: payload.page_size ?? params.page_size ?? params.limit ?? 20
      }
      return tasks.value
    } catch (err) {
      if (requestSessionVersion !== sessionVersion) return tasks.value
      error.value = err.message
      console.error('Failed to fetch task center items:', err)
      throw err
    } finally {
      if (requestSessionVersion === sessionVersion) loading.value = false
    }
  }

  async function fetchStats(params = {}) {
    const requestSessionVersion = sessionVersion
    try {
      const response = await api.taskCenter.getStats(params)
      if (requestSessionVersion !== sessionVersion) return stats.value
      stats.value = response.data || response || stats.value
      return stats.value
    } catch (err) {
      if (requestSessionVersion !== sessionVersion) return stats.value
      console.error('Failed to fetch task stats:', err)
      throw err
    }
  }

  async function fetchItem(taskRef, params = {}) {
    const requestSessionVersion = sessionVersion
    loading.value = true
    error.value = null
    try {
      const response = await api.taskCenter.getItem(taskRef, params)
      if (requestSessionVersion !== sessionVersion) return currentTask.value
      // 拦截器已将 BaseResponse 解包为 data 字段，所以 response 已经是 DTO 对象
      currentTask.value = response.data || response || null
      return currentTask.value
    } catch (err) {
      if (requestSessionVersion !== sessionVersion) return currentTask.value
      error.value = err.message
      console.error('Failed to fetch task detail:', err)
      throw err
    } finally {
      if (requestSessionVersion === sessionVersion) loading.value = false
    }
  }

  async function retryItem(taskRef, params = {}) {
    const requestSessionVersion = sessionVersion
    const response = await api.taskCenter.retryItem(taskRef, params)
    if (requestSessionVersion !== sessionVersion) return null
    return response.data || response || null
  }

  async function cancelItem(taskRef, params = {}) {
    const requestSessionVersion = sessionVersion
    const response = await api.taskCenter.cancelItem(taskRef, params)
    if (requestSessionVersion !== sessionVersion) return null
    return response.data || response || null
  }

  async function deleteItem(taskRef, params = {}) {
    const requestSessionVersion = sessionVersion
    const response = await api.taskCenter.deleteItem(taskRef, params)
    if (requestSessionVersion !== sessionVersion) return null
    tasks.value = tasks.value.filter(t => t.task_ref !== taskRef)
    panelItems.value = panelItems.value.filter(t => t.task_ref !== taskRef)
    return response.data || response || null
  }

  function reset() {
    sessionVersion += 1
    tasks.value = []
    panelItems.value = []
    projectOverviewItems.value = []
    currentTask.value = null
    loading.value = false
    pagination.value = { total: 0, page: 1, page_size: 20 }
    error.value = null
    stats.value = {
      total_count: 0,
      in_progress_count: 0,
      failed_count: 0,
      attention_required_count: 0,
      succeeded_count: 0
    }
  }

  return {
    tasks,
    panelItems,
    projectOverviewItems,
    currentTask,
    stats,
    loading,
    error,
    pagination,
    inProgressCount,
    failedCount,
    addTask,
    updateTask,
    removeTask,
    getTask,
    fetchPanel,
    fetchProjectOverview,
    fetchItems,
    fetchItem,
    fetchStats,
    retryItem,
    cancelItem,
    deleteItem,
    reset
  }
})
