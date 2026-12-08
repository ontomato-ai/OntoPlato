import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import api from '@/api'
import {
  extractQualityFindingItems,
  normalizeQualityFinding,
  normalizeQualityRun,
  normalizeQualityRunProgress,
} from './qualityRunModel.js'

export const useQualityRunStore = defineStore('qualityRun', () => {
  const activeRun = ref(null)
  const findings = ref([])
  const loading = ref(false)
  const error = ref(null)

  const isRunning = computed(() => ['queued', 'running'].includes(activeRun.value?.status))
  const blockingIssueCount = computed(() => activeRun.value?.blockingIssueCount || 0)

  async function createRun(payload) {
    loading.value = true
    error.value = null
    try {
      const response = await api.quality.createRun(payload)
      activeRun.value = normalizeQualityRun(response?.data || response || {})
      return activeRun.value
    } catch (requestError) {
      error.value = requestError
      throw requestError
    } finally {
      loading.value = false
    }
  }

  async function startRun(payload) {
    loading.value = true
    error.value = null
    try {
      const response = await api.quality.startRun(payload)
      activeRun.value = normalizeQualityRun(response?.data || response || {})
      return activeRun.value
    } catch (requestError) {
      error.value = requestError
      throw requestError
    } finally {
      loading.value = false
    }
  }

  async function loadRun(runId) {
    const response = await api.quality.getRun(runId)
    const normalized = normalizeQualityRun(response?.data || response || {})
    if (!activeRun.value || activeRun.value.runId !== runId) return null
    activeRun.value = normalized
    return activeRun.value
  }

  function adoptRun(raw) {
    const normalized = normalizeQualityRun(raw || {})
    if (normalized.runId !== activeRun.value?.runId) findings.value = []
    activeRun.value = normalized
    return activeRun.value
  }

  async function cancelRun(runId = activeRun.value?.runId) {
    if (!runId) return null
    const response = await api.quality.cancelRun(runId)
    activeRun.value = normalizeQualityRun(response?.data || response || {})
    return activeRun.value
  }

  async function pauseRun(runId = activeRun.value?.runId) {
    if (!runId) return null
    const response = await api.quality.pauseRun(runId)
    activeRun.value = normalizeQualityRun(response?.data || response || {})
    return activeRun.value
  }

  async function resumeRun(runId = activeRun.value?.runId) {
    if (!runId) return null
    const response = await api.quality.resumeRun(runId)
    activeRun.value = normalizeQualityRun(response?.data || response || {})
    return activeRun.value
  }

  async function loadFindings(params = {}, { expectedRunId = params.quality_run_id } = {}) {
    const response = await api.quality.listFindings(params)
    if (expectedRunId && activeRun.value?.runId !== expectedRunId) return findings.value
    findings.value = extractQualityFindingItems(response).map(normalizeQualityFinding)
    return findings.value
  }

  function applyProgress(payload) {
    const progress = normalizeQualityRunProgress(payload)
    if (!activeRun.value || progress.runId !== activeRun.value.runId) return null
    activeRun.value = normalizeQualityRun({
      ...activeRun.value,
      progress: progress.progress,
      completed_partitions: progress.processedPartitions,
      total_partitions: progress.totalPartitions,
      summary: {
        ...activeRun.value.summary,
        issue_count: progress.issueCount,
      },
      scan_scope: progress.scanScope,
      status: progress.error ? 'failed' : activeRun.value.status,
      error: progress.error,
    })
    return activeRun.value
  }

  function reset() {
    activeRun.value = null
    findings.value = []
    loading.value = false
    error.value = null
  }

  return {
    activeRun,
    findings,
    loading,
    error,
    isRunning,
    blockingIssueCount,
    createRun,
    startRun,
    loadRun,
    adoptRun,
    cancelRun,
    pauseRun,
    resumeRun,
    loadFindings,
    applyProgress,
    reset,
  }
})
