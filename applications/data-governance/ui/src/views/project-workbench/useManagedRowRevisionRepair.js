import { computed, ref } from 'vue'
import { createUuid } from '../../utils/uuid.js'

export function useManagedRowRevisionRepair({ preview: fetchPreview, apply, onApplied }) {
  const open = ref(false)
  const loading = ref(false)
  const applying = ref(false)
  const preview = ref(null)
  const result = ref(null)
  const reason = ref('')
  const error = ref(null)
  let scope
  let generation = 0
  let attempt

  const canApply = computed(() => (
    open.value && !loading.value && !applying.value && !result.value &&
    preview.value?.can_apply === true && Array.isArray(preview.value.blockers) &&
    preview.value.blockers.length === 0 && preview.value.missing_row_revision_count > 0 &&
    /^[0-9a-f]{64}$/.test(preview.value.preview_fingerprint) &&
    reason.value.trim().length > 0 && reason.value.trim().length <= 2000
  ))

  function close() {
    generation += 1
    open.value = false
    scope = undefined
    preview.value = null
    result.value = null
    error.value = null
    loading.value = false
    applying.value = false
    attempt = undefined
    reason.value = ''
  }

  async function refresh() {
    if (!open.value || loading.value || applying.value || result.value) return
    const current = ++generation
    const { datasourceId, tableName, projectId } = scope
    preview.value = null
    error.value = null
    attempt = undefined
    loading.value = true
    try {
      const response = await fetchPreview(datasourceId, tableName, projectId)
      if (current === generation) preview.value = response
    } catch (err) {
      if (current === generation) error.value = err
    } finally {
      if (current === generation) loading.value = false
    }
  }

  async function start(target) {
    close()
    scope = { ...target }
    open.value = true
    await refresh()
  }

  async function confirm() {
    if (!canApply.value) return
    const current = generation
    const { datasourceId, tableName, projectId } = scope
    const trimmedReason = reason.value.trim()
    // 结果不明时重试原请求，允许服务端按幂等键返回已完成的修复回执。
    if (!attempt || attempt.reason !== trimmedReason) {
      attempt = {
        expected_preview_fingerprint: preview.value.preview_fingerprint,
        reason: trimmedReason,
        idempotency_key: createUuid(),
      }
    }
    applying.value = true
    error.value = null
    try {
      const response = await apply(datasourceId, tableName, projectId, attempt)
      if (current !== generation) return
      result.value = response
    } catch (err) {
      if (current !== generation) return
      error.value = err
      if (err?.response?.status === 409) {
        preview.value = null
        attempt = undefined
      }
      return
    } finally {
      if (current === generation) applying.value = false
    }
    onApplied?.()
  }

  return { open, loading, applying, preview, result, reason, error, canApply, start, refresh, confirm, close }
}
