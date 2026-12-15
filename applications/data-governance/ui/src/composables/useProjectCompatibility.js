import { ref, shallowRef, watch } from 'vue'

const statuses = new Set(['current', 'queued', 'running', 'needs_review', 'failed', 'not_checked', 'unavailable'])

export function projectCompatibilityNotice(result) {
  if (result?.status === 'queued' || result?.status === 'running') return 'pending'
  if (result?.status === 'needs_review' && Number.isInteger(result.issue_count) && result.issue_count > 0) return 'review'
  return ''
}

export function canRetryProjectCompatibility(status) {
  return status === 'failed' || status === 'needs_review'
}

export function useProjectCompatibility(projectId, { load, read, retry: retryRequest, pollInterval = 5000 }) {
  const result = shallowRef(null)
  const retrying = ref(false)
  const retryFailed = ref(false)
  let activeVisit

  function scheduleRead(visit) {
    if (!read || projectCompatibilityNotice(result.value) !== 'pending') return
    if (Date.now() >= visit.pollUntil) {
      result.value = null
      return
    }
    visit.timer = setTimeout(() => void loadStatus(visit, read), pollInterval)
  }

  async function loadStatus(visit, request) {
    try {
      const status = await request(visit.id)
      if (activeVisit === visit && statuses.has(status?.status)) result.value = status
    } catch {
      // 仅展示已知结果，后台读写失败不打断项目操作。
    }
    if (activeVisit === visit) scheduleRead(visit)
  }

  watch(projectId, (id, _previousId, onCleanup) => {
    result.value = null
    retrying.value = false
    retryFailed.value = false
    if (!id) return

    const visit = { id, timer: undefined, pollUntil: Date.now() + 120000 }
    activeVisit = visit
    onCleanup(() => {
      activeVisit = undefined
      clearTimeout(visit.timer)
    })
    void loadStatus(visit, load)
  }, { immediate: true, flush: 'sync' })

  async function retry() {
    const visit = activeVisit
    if (!retryRequest || !visit || retrying.value || !canRetryProjectCompatibility(result.value?.status)) return false

    retrying.value = true
    retryFailed.value = false
    try {
      const status = await retryRequest(visit.id)
      if (activeVisit !== visit) return false
      if (!statuses.has(status?.status) || status.status === 'unavailable' || status.status === 'not_checked') {
        retryFailed.value = true
        return false
      }
      result.value = status
      visit.pollUntil = Date.now() + 120000
      scheduleRead(visit)
      return true
    } catch {
      if (activeVisit === visit) retryFailed.value = true
      return false
    } finally {
      if (activeVisit === visit) retrying.value = false
    }
  }

  return { result, retrying, retryFailed, retry }
}
