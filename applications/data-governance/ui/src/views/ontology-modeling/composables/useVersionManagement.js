/**
 * 版本管理 composable
 * 管理本体模型的版本发布、回滚、对比等操作
 */
import { computed, onUnmounted, ref } from 'vue'
import { message } from 'ant-design-vue'
import { ontology } from '@/api'
import { t } from '@/i18n'


export function useVersionManagement(currentProjectId, currentOntologyId, ontologyStore) {
  const publishingModel = ref(false)
  const versionHistory = ref([])
  // 回退记录（release_kind=checkpoint）：回退只改工作稿、不改已固化版本，
  // 因此必须单独取出来展示，否则用户看不出发生过回退。
  const restoreHistory = ref([])
  const loadingVersionHistory = ref(false)
  const selectedVersionForDiff = ref(null)
  const versionDiffData = ref(null)
  const loadingVersionDiff = ref(false)
  const releaseCandidates = ref([])
  const lifecycleSummary = ref(null)
  const lifecycleError = ref('')
  // 最近一次回退（未发生回退 / 已被后续发布覆盖时为 null）：来自 lifecycle-summary.latest_rollback。
  const latestRollback = computed(() => (
    lifecycleSummary.value?.latest_rollback && typeof lifecycleSummary.value.latest_rollback === 'object'
      ? lifecycleSummary.value.latest_rollback
      : null
  ))
  const validationSnapshots = ref([])
  const activeValidationSnapshot = ref(null)
  const validationFindings = ref([])
  const validationFindingTotal = ref(0)
  const validationFindingsByCandidate = ref({})
  const validationSnapshotIdsByCandidate = ref({})
  const validationLoadingByCandidate = ref({})
  const validationErrorsByCandidate = ref({})
  const validationLoading = ref(false)
  const validationError = ref('')
  const validationCandidateId = ref(null)
  let validationRequestToken = 0

  function unwrapResponse(response) {
    return response?.data !== undefined ? response.data : response
  }

  /** 回退记录 → 版本面板可直接消费的形状（字段名与已固化版本记录对齐，展示层无需分支）。 */
  function normalizeRestoreRecords(response) {
    const payload = unwrapResponse(response)
    const items = Array.isArray(payload) ? payload : (Array.isArray(payload?.items) ? payload.items : [])
    return items.map((item, index) => ({
      version_id: item.id ?? item.version_id ?? index,
      version: item.version || '',
      release_kind: 'checkpoint',
      status: 'rollback',
      change_summary: item.summary || item.change_summary || '',
      change_details: {
        rollback_source_version: item.source_version || item.change_details?.rollback_source_version,
        rollback_source_version_id: item.source_version_id || item.change_details?.rollback_source_version_id,
      },
      published_at: item.rolled_back_at || item.published_at || null,
      created_at: item.rolled_back_at || item.published_at || null,
    }))
  }

  function normalizeSnapshots(response) {
    const payload = unwrapResponse(response)
    if (Array.isArray(payload)) return payload
    if (Array.isArray(payload?.items)) return payload.items
    return []
  }

  function normalizeFindings(response) {
    const payload = unwrapResponse(response)
    const items = Array.isArray(payload) ? payload : (Array.isArray(payload?.items) ? payload.items : [])
    return {
      items,
      total: Number(payload?.total ?? items.length),
      page: Number(payload?.page || 1),
      pageSize: Number(payload?.page_size || items.length || 0),
    }
  }

  function sleep(milliseconds) {
    return new Promise(resolve => setTimeout(resolve, milliseconds))
  }

  async function loadAllValidationFindings(snapshotId, filters = {}) {
    const all = []
    let page = 1
    let total = Infinity
    const baseFilters = { ...(filters || {}) }
    delete baseFilters.page
    delete baseFilters.page_size
    while (all.length < total && page <= 1000) {
      const response = await ontology.listValidationFindings(
        currentProjectId.value,
        Number(snapshotId),
        { ...baseFilters, page, page_size: 200 },
      )
      const normalized = normalizeFindings(response)
      all.push(...normalized.items)
      total = normalized.total
      if (!normalized.items.length) break
      page += 1
    }
    validationFindingTotal.value = Number.isFinite(total) ? total : all.length
    return all
  }

  async function loadCandidateValidationFindings(candidate, options = {}) {
    const candidateId = Number(candidate?.id || candidate || 0)
    const snapshotId = Number(candidate?.active_validation_snapshot_id || 0)
    if (!candidateId || !snapshotId || !currentProjectId.value) return []
    const existing = validationFindingsByCandidate.value[candidateId]
    const cachedSnapshotId = Number(validationSnapshotIdsByCandidate.value[candidateId] || 0)
    if (!options.force && cachedSnapshotId === snapshotId && Array.isArray(existing)) return existing

    validationLoadingByCandidate.value = { ...validationLoadingByCandidate.value, [candidateId]: true }
    validationErrorsByCandidate.value = { ...validationErrorsByCandidate.value, [candidateId]: '' }
    try {
      const findings = await loadAllValidationFindings(snapshotId)
      validationFindingsByCandidate.value = {
        ...validationFindingsByCandidate.value,
        [candidateId]: findings,
      }
      validationSnapshotIdsByCandidate.value = {
        ...validationSnapshotIdsByCandidate.value,
        [candidateId]: snapshotId,
      }
      return findings
    } catch (error) {
      validationErrorsByCandidate.value = {
        ...validationErrorsByCandidate.value,
        [candidateId]: error?.response?.data?.detail || error?.message || t('检查结果读取失败'),
      }
      return []
    } finally {
      validationLoadingByCandidate.value = {
        ...validationLoadingByCandidate.value,
        [candidateId]: false,
      }
    }
  }

  async function pollValidationUntilComplete(candidateId, candidate = null, options = {}) {
    const maxAttempts = Math.max(Number(options.maxAttempts || 40), 1)
    const intervalMs = Math.max(Number(options.intervalMs || 500), 100)
    const afterValidationNo = Number(options.afterValidationNo || 0)
    let snapshots = []
    for (let attempt = 0; attempt < maxAttempts; attempt += 1) {
      const response = await ontology.listValidationSnapshots(currentProjectId.value, Number(candidateId))
      snapshots = normalizeSnapshots(response)
      const candidateSnapshots = snapshots.filter(item => Number(item?.validation_no || 0) > afterValidationNo)
      let snapshot = candidateSnapshots[0] || (afterValidationNo > 0 ? null : snapshots[0])
      const status = String(snapshot?.status || '').toLowerCase()
      if (snapshot && ['completed', 'failed'].includes(status)) {
        return { snapshots, snapshot, timedOut: false }
      }
      // A cache hit intentionally reuses the previous immutable snapshot. In
      // that case the candidate lifecycle is the completion signal.
      try {
        const candidateResponse = await ontology.listReleaseCandidates(
          currentProjectId.value,
          currentOntologyId.value,
        )
        const candidates = unwrapResponse(candidateResponse)
        const current = (Array.isArray(candidates) ? candidates : candidates?.items || [])
          .find(item => Number(item?.id) === Number(candidateId))
        const candidateStatus = String(current?.status || '').toLowerCase()
        const validationStatus = String(current?.validation_status || '').toLowerCase()
        if (current && !['validating', 'running'].includes(candidateStatus) && validationStatus !== 'running') {
          snapshot = snapshots[0] || null
          if (snapshot && ['completed', 'failed'].includes(String(snapshot.status || '').toLowerCase())) {
            return { snapshots, snapshot, timedOut: false }
          }
        }
      } catch {
        // Snapshot polling remains authoritative when the candidate list is unavailable.
      }
      if (attempt < maxAttempts - 1) await sleep(intervalMs)
    }
    return { snapshots, snapshot: null, timedOut: true }
  }

  function clearValidationReport() {
    validationRequestToken += 1
    validationCandidateId.value = null
    validationSnapshots.value = []
    activeValidationSnapshot.value = null
    validationFindings.value = []
    validationFindingTotal.value = 0
    validationError.value = ''
  }

  async function loadValidationReport(candidateId, candidate = null, options = {}) {
    const normalizedCandidateId = Number(candidateId || 0)
    if (!currentProjectId.value || normalizedCandidateId <= 0) {
      clearValidationReport()
      return null
    }
    const requestToken = ++validationRequestToken
    validationCandidateId.value = normalizedCandidateId
    validationLoading.value = true
    validationError.value = ''
    try {
      let snapshots = normalizeSnapshots(await ontology.listValidationSnapshots(
        currentProjectId.value,
        normalizedCandidateId,
      ))
      validationSnapshots.value = snapshots
      if (options.waitForCompletion) {
        const baseline = Number(options.afterValidationNo || 0)
        const initialCandidateSnapshot = snapshots.find(item => Number(item?.validation_no || 0) > baseline)
        const initialStatus = String(initialCandidateSnapshot?.status || '').toLowerCase()
        if (!initialCandidateSnapshot || !['completed', 'failed'].includes(initialStatus)) {
          const polled = await pollValidationUntilComplete(normalizedCandidateId, candidate, options)
          if (requestToken !== validationRequestToken) return null
          snapshots = polled.snapshots
          validationSnapshots.value = snapshots
          if (polled.timedOut) {
            validationError.value = t('发布校验任务仍在运行，请稍后刷新报告')
            activeValidationSnapshot.value = null
            validationFindings.value = []
            validationFindingTotal.value = 0
            return { snapshot: null, findings: [], timedOut: true }
          }
        }
      }
      if (requestToken !== validationRequestToken) return null
      const candidateSnapshots = snapshots.filter(item => Number(item?.validation_no || 0) > Number(options.afterValidationNo || 0))
      const requestedSnapshotId = Number(
        options.snapshotId
        || candidateSnapshots[0]?.id
        || (Number(options.afterValidationNo || 0) > 0 ? 0 : candidate?.active_validation_snapshot_id)
        || snapshots[0]?.id
        || 0,
      )
      if (requestedSnapshotId <= 0) {
        activeValidationSnapshot.value = null
        validationFindings.value = []
        return { snapshot: null, findings: [] }
      }
      const [detailResponse, findings] = await Promise.all([
        ontology.getValidationSnapshot(currentProjectId.value, requestedSnapshotId),
        loadAllValidationFindings(requestedSnapshotId, options.filters || {}),
      ])
      if (requestToken !== validationRequestToken) return null
      activeValidationSnapshot.value = unwrapResponse(detailResponse) || snapshots.find(item => Number(item?.id) === requestedSnapshotId) || null
      validationFindings.value = findings
      return {
        snapshot: activeValidationSnapshot.value,
        findings: validationFindings.value,
      }
    } catch (error) {
      if (requestToken !== validationRequestToken) return null
      validationError.value = error?.response?.data?.detail || error?.message || t('发布校验报告加载失败')
      return null
    } finally {
      if (requestToken === validationRequestToken) validationLoading.value = false
    }
  }

  async function refreshValidation(candidateId, candidate = null) {
    if (!currentProjectId.value || !candidateId) return null
    try {
      const before = normalizeSnapshots(await ontology.listValidationSnapshots(
        currentProjectId.value,
        Number(candidateId),
      ))
      const afterValidationNo = before.reduce(
        (max, item) => Math.max(max, Number(item?.validation_no || 0)),
        0,
      )
      await ontology.runReleaseValidation(currentProjectId.value, Number(candidateId), {})
      return await loadValidationReport(candidateId, candidate, {
        waitForCompletion: true,
        afterValidationNo,
      })
    } catch (error) {
      validationError.value = error?.response?.data?.detail || error?.message || t('重新执行发布校验失败')
      return null
    }
  }

  async function refreshCandidateValidation(candidateId, candidate = null) {
    const result = await refreshValidation(candidateId, candidate)
    if (result?.findings) {
      validationFindingsByCandidate.value = {
        ...validationFindingsByCandidate.value,
        [Number(candidateId)]: result.findings,
      }
      const snapshotId = Number(result.snapshot?.id || candidate?.active_validation_snapshot_id || 0)
      if (snapshotId) {
        validationSnapshotIdsByCandidate.value = {
          ...validationSnapshotIdsByCandidate.value,
          [Number(candidateId)]: snapshotId,
        }
      }
    } else if (candidate) {
      await loadCandidateValidationFindings(candidate, { force: true })
    }
    return result
  }

  async function createReleaseWaiver(candidateId, payload) {
    if (!currentProjectId.value || !candidateId) return null
    const response = await ontology.createReleaseWaiver(
      currentProjectId.value,
      Number(candidateId),
      payload,
    )
    await fetchVersionHistory()
    return unwrapResponse(response)
  }

  async function loadReleaseWaiver(waiverId) {
    if (!currentProjectId.value || !waiverId) return null
    try {
      return unwrapResponse(await ontology.getReleaseWaiver(
        currentProjectId.value,
        Number(waiverId),
      ))
    } catch (error) {
      validationError.value = error?.response?.data?.detail || error?.message || t('豁免申请加载失败')
      return null
    }
  }

  // 获取版本历史
  let candidateListRequest = 0
  async function refreshCandidates() {
    const pid = currentProjectId.value, oid = currentOntologyId.value
    const token = ++candidateListRequest
    const payload = unwrapResponse(await ontology.listReleaseCandidates(pid, oid))
    if (token !== candidateListRequest || pid !== currentProjectId.value || oid !== currentOntologyId.value) return null
    releaseCandidates.value = Array.isArray(payload) ? payload : payload?.items || []
    return releaseCandidates.value
  }

  async function fetchVersionHistory({ forPublish = false } = {}) {
    if (!currentProjectId.value || !currentOntologyId.value) {
      return
    }

    try {
      loadingVersionHistory.value = true
      lifecycleError.value = ''
      const [versionResponse, , summaryResponse, rollbackResponse] = await Promise.all([
        // 已固化版本列表口径不变（保持原请求：不带 checkpoint）。
        ontology.getVersions(currentProjectId.value, currentOntologyId.value),
        refreshCandidates(),
        forPublish ? Promise.resolve(null) : ontology.getLifecycleSummary(currentProjectId.value, currentOntologyId.value),
        // 回退记录走独立轻量接口：只取元数据。不要改成 include_checkpoints=true——
        // 那会把每个版本的 model_snapshot 全量带出（实测 40MB+，含 checkpoint 翻倍到 80MB、逼近 30s 超时）。
        forPublish ? Promise.resolve(null) : ontology.getRollbackRecords(currentProjectId.value, currentOntologyId.value).catch(() => null),
      ])
      const versionPayload = Array.isArray(versionResponse)
        ? versionResponse
        : (versionResponse?.data || versionResponse || [])
      versionHistory.value = Array.isArray(versionPayload) ? versionPayload : []
      if (!forPublish) restoreHistory.value = normalizeRestoreRecords(rollbackResponse)
      if (!forPublish) lifecycleSummary.value = summaryResponse?.data || summaryResponse || null
    } catch (error) {
      console.error('Failed to fetch version history:', error)
      lifecycleError.value = error?.response?.data?.detail || error?.message || t('治理信息加载失败')
      throw error
    } finally {
      loadingVersionHistory.value = false
    }
  }

  async function submitVersion(versionData, saveForLater) {
    if (!currentProjectId.value || !currentOntologyId.value) {
      message.error(t('缺少项目或本体信息'))
      return false
    }

    try {
      publishingModel.value = true

      const submit = saveForLater ? ontology.createReleaseCandidate : ontology.publishVersion
      await submit(
        currentProjectId.value,
        currentOntologyId.value,
        versionData
      )

      await ontologyStore.fetchModel(
        String(currentProjectId.value),
        String(currentOntologyId.value)
      )

      await fetchVersionHistory()

      message.success(t(saveForLater ? '已保存待提交版本' : '本体版本已发布'))
      return true
    } catch (error) {
      console.error('Failed to publish version:', error)
      message.error(error.response?.data?.detail || t('创建待提交版本失败'))
      return false
    } finally {
      publishingModel.value = false
    }
  }

  // 回滚到指定版本
  async function rollbackVersion(targetVersion, targetVersionId) {
    if (!currentProjectId.value || !currentOntologyId.value) {
      message.error(t('缺少项目或本体信息'))
      return false
    }

    try {
      const result = await ontology.rollbackVersion(
        currentProjectId.value,
        currentOntologyId.value,
        targetVersion,
        targetVersionId
      )

      await ontologyStore.fetchModel(
        String(currentProjectId.value),
        String(currentOntologyId.value)
      )

      message.success(t('版本回滚成功'))
      return result.data
    } catch (error) {
      console.error('Failed to rollback version:', error)
      message.error(error.response?.data?.detail || t('版本回滚失败'))
      return null
    }
  }

  // 对比当前草稿与指定历史快照
  async function compareVersions(targetVersion, targetVersionId) {
    if (!currentProjectId.value || !currentOntologyId.value) {
      message.error(t('缺少项目或本体信息'))
      return null
    }

    try {
      loadingVersionDiff.value = true

      const response = await ontology.getVersionDiff(
        currentProjectId.value,
        currentOntologyId.value,
        targetVersion,
        targetVersionId
      )

      versionDiffData.value = response?.data || response
      return versionDiffData.value
    } catch (error) {
      console.error('Failed to compare versions:', error)
      message.error(t('版本对比失败'))
      return null
    } finally {
      loadingVersionDiff.value = false
    }
  }

  onUnmounted(() => {
    validationRequestToken += 1
  })

  return {
    // 状态
    publishingModel,
    versionHistory,
    restoreHistory,
    latestRollback,
    releaseCandidates,
    lifecycleSummary,
    lifecycleError,
    loadingVersionHistory,
    selectedVersionForDiff,
    versionDiffData,
    loadingVersionDiff,
    validationSnapshots,
    activeValidationSnapshot,
    validationFindings,
    validationFindingTotal,
    validationFindingsByCandidate,
    validationLoadingByCandidate,
    validationErrorsByCandidate,
    validationLoading,
    validationError,
    validationCandidateId,

    // 方法
    fetchVersionHistory,
    refreshCandidates,
    createReleaseCandidate: versionData => submitVersion(versionData, true),
    publishVersion: versionData => submitVersion(versionData, false),
    rollbackVersion,
    compareVersions
    ,loadValidationReport
    ,refreshValidation
    ,loadCandidateValidationFindings
    ,refreshCandidateValidation
    ,createReleaseWaiver
    ,loadReleaseWaiver
    ,clearValidationReport
  }
}
