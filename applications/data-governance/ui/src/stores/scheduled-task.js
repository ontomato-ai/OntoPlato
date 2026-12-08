import { computed, reactive, ref, watch } from 'vue'
import { defineStore } from 'pinia'
import api from '@/api'
import { useUserStore } from '@/stores/user'
import { t } from '@/i18n'


function unwrap(response) {
  return response?.data?.data ?? response?.data ?? response ?? {}
}

function projectKey(projectId) {
  const value = Number(projectId)
  if (!Number.isInteger(value) || value <= 0) throw new Error(t('定时任务需要有效项目'))
  return String(value)
}

function createProjectState() {
  return {
    templates: [],
    plans: [],
    runsByPlan: {},
    pagination: { total: 0, page: 1, page_size: 20 },
    runPaginationByPlan: {},
    preview: null,
    loading: false,
    saving: false,
    error: '',
    planRequestVersion: 0,
    templateRequestVersion: 0,
    previewRequestVersion: 0,
    runRequestVersionByPlan: {},
  }
}

export const useScheduledTaskStore = defineStore('scheduled-task', () => {
  const states = reactive({})
  const activeProjectId = ref(0)
  const userStore = useUserStore()

  function stateFor(projectId) {
    const key = projectKey(projectId)
    if (!states[key]) states[key] = createProjectState()
    return states[key]
  }

  const current = computed(() => activeProjectId.value ? stateFor(activeProjectId.value) : createProjectState())
  const plans = computed(() => current.value.plans)
  const templates = computed(() => current.value.templates)
  const loading = computed(() => current.value.loading)
  const saving = computed(() => current.value.saving)

  function activateProject(projectId) {
    activeProjectId.value = Number(projectId)
    return stateFor(projectId)
  }

  async function fetchTemplates(projectId) {
    const state = stateFor(projectId)
    const version = ++state.templateRequestVersion
    const payload = unwrap(await api.scheduledTasks.listTemplates(projectId))
    if (version !== state.templateRequestVersion) return state.templates
    state.templates = payload.items || []
    return state.templates
  }

  async function previewSchedule(projectId, schedule) {
    const state = stateFor(projectId)
    const version = ++state.previewRequestVersion
    const payload = unwrap(await api.scheduledTasks.previewSchedule(projectId, { schedule, count: 5 }))
    if (version !== state.previewRequestVersion) return state.preview
    state.preview = payload
    return payload
  }

  async function fetchPlans(projectId, params = {}) {
    const state = stateFor(projectId)
    const version = ++state.planRequestVersion
    state.loading = true
    state.error = ''
    try {
      const payload = unwrap(await api.scheduledTasks.list(projectId, params))
      if (version !== state.planRequestVersion) return state.plans
      state.plans = payload.items || []
      state.pagination = {
        total: payload.total ?? state.plans.length,
        page: payload.page ?? params.page ?? 1,
        page_size: payload.page_size ?? params.page_size ?? 20,
      }
      return state.plans
    } catch (error) {
      if (version === state.planRequestVersion) state.error = error?.message || t('加载定时任务失败')
      throw error
    } finally {
      if (version === state.planRequestVersion) state.loading = false
    }
  }

  async function getPlan(projectId, planId) {
    return unwrap(await api.scheduledTasks.get(projectId, planId))
  }

  async function savePlan(projectId, payload, planId = '') {
    const state = stateFor(projectId)
    state.saving = true
    try {
      const response = planId
        ? await api.scheduledTasks.update(projectId, planId, payload)
        : await api.scheduledTasks.create(projectId, payload)
      const plan = unwrap(response)
      const index = state.plans.findIndex(item => item.plan_id === plan.plan_id)
      if (index >= 0) state.plans[index] = plan
      else state.plans.unshift(plan)
      return plan
    } finally {
      state.saving = false
    }
  }

  async function applyPlanAction(projectId, planId, action) {
    const state = stateFor(projectId)
    const payload = unwrap(await api.scheduledTasks[action](projectId, planId))
    const index = state.plans.findIndex(item => item.plan_id === planId)
    if (index >= 0 && payload?.plan_id) state.plans[index] = payload
    return payload
  }

  const pausePlan = (projectId, planId) => applyPlanAction(projectId, planId, 'pause')
  const resumePlan = (projectId, planId) => applyPlanAction(projectId, planId, 'resume')
  const validatePlan = (projectId, planId) => applyPlanAction(projectId, planId, 'validate')

  async function deletePlan(projectId, planId) {
    const state = stateFor(projectId)
    const payload = unwrap(await api.scheduledTasks.delete(projectId, planId))
    state.plans = state.plans.filter(item => item.plan_id !== planId)
    return payload
  }

  async function runNow(projectId, planId, data = {}) {
    return unwrap(await api.scheduledTasks.runNow(projectId, planId, data))
  }

  async function fetchRuns(projectId, planId, params = {}) {
    const state = stateFor(projectId)
    const version = (state.runRequestVersionByPlan[planId] || 0) + 1
    state.runRequestVersionByPlan[planId] = version
    const payload = unwrap(await api.scheduledTasks.listRuns(projectId, planId, params))
    if (version !== state.runRequestVersionByPlan[planId]) return state.runsByPlan[planId] || []
    state.runsByPlan[planId] = payload.items || []
    state.runPaginationByPlan[planId] = {
      total: payload.total ?? state.runsByPlan[planId].length,
      page: payload.page ?? params.page ?? 1,
      page_size: payload.page_size ?? params.page_size ?? 20,
    }
    return state.runsByPlan[planId]
  }

  async function getRun(projectId, planId, runId) {
    return unwrap(await api.scheduledTasks.getRun(projectId, planId, runId))
  }

  async function cancelRun(projectId, planId, runId, data = {}) {
    return unwrap(await api.scheduledTasks.cancelRun(projectId, planId, runId, data))
  }

  async function retryRun(projectId, planId, runId, data = {}) {
    return unwrap(await api.scheduledTasks.retryRun(projectId, planId, runId, data))
  }

  function reset(projectId) {
    if (projectId) {
      const state = stateFor(projectId)
      invalidateState(state)
      delete states[projectKey(projectId)]
      if (Number(activeProjectId.value) === Number(projectId)) activeProjectId.value = 0
      return
    }
    Object.keys(states).forEach(key => {
      invalidateState(states[key])
      delete states[key]
    })
    activeProjectId.value = 0
  }

  function invalidateState(state) {
    state.planRequestVersion += 1
    state.templateRequestVersion += 1
    state.previewRequestVersion += 1
    Object.keys(state.runRequestVersionByPlan).forEach(planId => {
      state.runRequestVersionByPlan[planId] += 1
    })
  }

  watch(
    () => userStore.userInfo?.id || null,
    (userId, previousUserId) => {
      if (userId !== previousUserId) reset()
    },
  )

  return {
    states,
    activeProjectId,
    current,
    plans,
    templates,
    loading,
    saving,
    stateFor,
    activateProject,
    fetchTemplates,
    previewSchedule,
    fetchPlans,
    getPlan,
    savePlan,
    pausePlan,
    resumePlan,
    validatePlan,
    deletePlan,
    runNow,
    fetchRuns,
    getRun,
    cancelRun,
    retryRun,
    reset,
  }
})
