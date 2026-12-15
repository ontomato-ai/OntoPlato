/**
 * Dashboard Store - 仪表盘状态管理
 * 使用 Composition API 风格
 */
import { defineStore } from 'pinia'
import { ref, computed } from 'vue'
import { get, post } from '@/utils/request'
import { getIntlLocale } from '@/i18n'

export interface DashboardStats {
  totalProjects: number
  activeProjects: number
  totalDataSources: number
  totalOntologies: number
  total_mapping_rules: number
  qualityScore: number
}

export interface QualityTrend {
  report_id: string
  overall_score: number
  quality_level: string
  total_issues: number
  completed_at: string
}

export interface ProjectHealth {
  project_id: string
  project_name: string
  health_status: 'healthy' | 'warning' | 'critical'
  quality_score: number
  last_sync_time: string
  issues_count: number
}

export interface ActivityLog {
  id: string
  type: string
  action: string
  project_id?: string
  project_name?: string
  user_id: number
  user_name: string
  timestamp: string
  details?: Record<string, any>
}

export const useDashboardStore = defineStore('dashboard', () => {
  // State
  const stats = ref<DashboardStats | null>(null)
  const projectHealth = ref<ProjectHealth[]>([])
  const qualityTrends = ref<QualityTrend[]>([])
  const activityLogs = ref<ActivityLog[]>([])
  const loading = ref(false)
  const error = ref<string | null>(null)
  const viewMode = ref<'overview' | 'detailed'>('overview')
  const timeRange = ref<'7d' | '30d' | '90d'>('30d')

  // 任务待办列表（合并自 dashboard.js）
  const tasks = ref<Array<{
    id: string
    type: string
    title: string
    summary: string
    priority: 'high' | 'medium' | 'low'
    status: 'pending' | 'completed' | 'cancelled'
    assignee: { name: string }
    createdAt: string
    updatedAt: string
  }>>([])

  // 计算属性
  const pendingTasks = computed(() => tasks.value.filter(t => t.status === 'pending'))

  // Getters
  const healthyProjects = computed(() => {
    return projectHealth.value.filter(p => p.health_status === 'healthy').length
  })

  const warningProjects = computed(() => {
    return projectHealth.value.filter(p => p.health_status === 'warning').length
  })

  const criticalProjects = computed(() => {
    return projectHealth.value.filter(p => p.health_status === 'critical').length
  })

  const qualityTrendChartData = computed(() => {
    return qualityTrends.value.map(t => ({
      date: t.completed_at,
      score: t.overall_score,
      level: t.quality_level,
      issues: t.total_issues
    }))
  })

  // Actions
  async function fetchStats() {
    loading.value = true
    error.value = null

    try {
      const response = await get<{ data: DashboardStats }>(
        '/v1/dashboard/stats'
      )
      stats.value = response.data
      return stats.value
    } catch (err: any) {
      error.value = err.message
      console.error('Failed to fetch dashboard stats:', err)
      throw err
    } finally {
      loading.value = false
    }
  }

  async function fetchProjectHealth() {
    try {
      const response = await get<{ data: ProjectHealth[] }>(
        '/v1/dashboard/project-health'
      )
      projectHealth.value = response.data || []
      return projectHealth.value
    } catch (err: any) {
      error.value = err.message
      console.error('Failed to fetch project health:', err)
      throw err
    }
  }

  async function fetchQualityTrends(params: { project_id?: string; limit?: number } = {}) {
    try {
      const response = await get<{ data: QualityTrend[] }>(
        '/v1/quality/trends',
        { params }
      )
      qualityTrends.value = response.data || []
      return qualityTrends.value
    } catch (err: any) {
      error.value = err.message
      console.error('Failed to fetch quality trends:', err)
      throw err
    }
  }

  async function fetchActivityLogs(params: {
    project_id?: string
    limit?: number
    offset?: number
  } = {}) {
    try {
      const response = await get<{ data: ActivityLog[] }>(
        '/v1/dashboard/activities',
        { params }
      )
      activityLogs.value = response.data || []
      return activityLogs.value
    } catch (err: any) {
      error.value = err.message
      console.error('Failed to fetch activity logs:', err)
      throw err
    }
  }

  async function refreshAll() {
    loading.value = true
    try {
      await Promise.all([
        fetchStats(),
        fetchProjectHealth(),
        fetchQualityTrends(),
        fetchActivityLogs()
      ])
    } finally {
      loading.value = false
    }
  }

  function setViewMode(mode: 'overview' | 'detailed') {
    viewMode.value = mode
  }

  function setTimeRange(range: '7d' | '30d' | '90d') {
    timeRange.value = range
  }

  function clearError() {
    error.value = null
  }

  function reset() {
    stats.value = null
    projectHealth.value = []
    qualityTrends.value = []
    activityLogs.value = []
    loading.value = false
    error.value = null
    viewMode.value = 'overview'
    timeRange.value = '30d'
    tasks.value = []
  }

  function updateTaskStatus(taskId: string, newStatus: 'pending' | 'completed' | 'cancelled') {
    const task = tasks.value.find(t => t.id === taskId)
    if (task) {
      task.status = newStatus
      task.updatedAt = new Date().toLocaleString(getIntlLocale())
    }
  }

  return {
    // State
    stats,
    projectHealth,
    qualityTrends,
    activityLogs,
    loading,
    error,
    viewMode,
    timeRange,
    tasks,

    // Getters
    healthyProjects,
    warningProjects,
    criticalProjects,
    qualityTrendChartData,
    pendingTasks,

    // Actions
    fetchStats,
    fetchProjectHealth,
    fetchQualityTrends,
    fetchActivityLogs,
    refreshAll,
    setViewMode,
    setTimeRange,
    clearError,
    reset,
    updateTaskStatus
  }
})
