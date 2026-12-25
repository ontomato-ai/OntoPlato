// Structured controller for the native workbench's unsettled GeWu writes.
// Records come only from the authenticated host list; no chat text or free-form
// intent ID is accepted for reconciliation.

const DIGEST = /^[a-f0-9]{64}$/u

const cloneRow = row => ({
  ...row,
  counts: row?.counts && typeof row.counts === 'object'
    ? { objects: Number(row.counts.objects || 0), attributes: Number(row.counts.attributes || 0),
        relationships: Number(row.counts.relationships || 0), domains: Number(row.counts.domains || 0) }
    : { objects: 0, attributes: 0, relationships: 0, domains: 0 },
})

const cloneItems = items => (Array.isArray(items) ? items : []).map(cloneRow)

export function trustedUnsettledWriteTarget(items, intentId) {
  if (!Array.isArray(items) || typeof intentId !== 'string' || !intentId.trim()) return null
  const target = items.find(item => item && item.intentId === intentId)
  if (!target || target.scopeValid !== true || target.state !== 'unknown'
      || target.canReconcile !== true || target.action !== 'batch_write'
      || typeof target.effectDigest !== 'string' || !DIGEST.test(target.effectDigest)) return null
  return target
}

export function unsettledWriteSummary(row) {
  if (!row || row.scopeValid !== true) {
    return '未结算写入范围无法识别，请刷新并人工只读核对当前本体；不要重复提交。'
  }
  const counts = row.counts || {}
  const scope = `本体 ${Number(row.ontologyId) || 0} · 本批 ${Number(counts.objects) || 0} 个对象、${Number(counts.attributes) || 0} 个属性、${Number(counts.relationships) || 0} 条关系`
  if (row.state === 'in-flight') return `${scope} · 仍在执行，请等待原请求结束并刷新；不会自动重试。`
  if (row.canReconcile === true && row.action === 'batch_write') {
    return `${scope} · 结果未核实，需由本人核对当前本体；平台不会重放。`
  }
  return `${scope} · 该动作尚不支持可信回读结清，请人工只读核对当前本体；不要重复提交。`
}

export function unsettledWriteFailureNotice(error) {
  const code = typeof error?.code === 'string' ? error.code
    : typeof error?.problem?.code === 'string' ? error.problem.code
      : typeof error?.payload?.error?.code === 'string' ? error.payload.error.code : ''
  const details = error?.details ?? error?.payload?.details ?? error?.problem?.details
  const matched = Number(details?.evidence?.matchedKeyCount)
  if (code === 'GEWU_WRITE_IN_FLIGHT') {
    return '原写入仍在执行，尚未解除阻止。请等待原请求结束并刷新；不要重复提交。'
  }
  if (code === 'FORBIDDEN' || code === 'GEWU_PREVIEW_READ_ONLY') {
    return '当前身份无权执行可信回读，尚未解除阻止。请使用本人实时会话核对当前本体。'
  }
  if (code === 'GEWU_WRITE_RECONCILIATION_TARGET_CHANGED') {
    return '目标本体或归属已变化，尚未解除阻止。请刷新并人工只读核对当前本体，不要重复提交。'
  }
  if (code === 'NOT_FOUND' || code === 'GEWU_WRITE_RECONCILIATION_UNAVAILABLE') {
    return '该记录已不属于当前用户的可核对状态，尚未解除阻止；请刷新清单并人工只读核对当前本体。'
  }
  if (code === 'GEWU_WRITE_RECONCILIATION_UNCERTAIN' && Number.isFinite(matched) && matched > 0) {
    return `可信回读仍包含本批目标（已命中 ${matched} 项），可能已部分或全部写入，尚未解除阻止。请人工只读核对当前本体，不要重复提交。`
  }
  if (code === 'GEWU_WRITE_RECONCILIATION_UNCERTAIN') {
    return '可信回读未能证明本批未写入（可能目标变化、权限不足或回读不完整），尚未解除阻止。请刷新并人工只读核对当前本体。'
  }
  return '核对未完成，仍未解除阻止。请刷新后由本人只读核对当前本体，不要重复提交。'
}

export function createUnsettledWriteController({
  read,
  reconcile,
  onChange = () => {},
  schedule = (fn, ms) => globalThis.setTimeout(fn, ms),
  cancel = handle => globalThis.clearTimeout(handle),
  pollMs = 5000,
}) {
  let items = [], loading = false, error = '', disposed = false
  let readSequence = 0, appliedSequence = 0, pollHandle = null
  const reconciling = new Set()

  const snapshot = () => ({
    items: items.map(cloneRow),
    loading,
    error,
    reconciling: [...reconciling],
  })
  const publish = () => onChange(snapshot())

  function cancelPoll() {
    if (pollHandle == null) return
    cancel(pollHandle)
    pollHandle = null
  }
  function schedulePoll() {
    if (disposed || pollHandle != null || !items.some(item => item.state === 'in-flight')) return
    pollHandle = schedule(() => {
      pollHandle = null
      if (!disposed) void refresh({ quiet: true })
    }, pollMs)
  }

  async function refresh({ quiet = false } = {}) {
    if (disposed) return false
    const sequence = ++readSequence
    if (!quiet) { loading = true; error = ''; publish() }
    try {
      const response = await read()
      if (disposed || sequence !== readSequence || sequence < appliedSequence) return false
      appliedSequence = sequence
      const incoming = cloneItems(response?.items)
      if (response?.complete === true) items = incoming
      else {
        const merged = new Map(items.map(row => [row.intentId, row]))
        for (const row of incoming) merged.set(row.intentId, row)
        items = [...merged.values()]
      }
      loading = false; error = ''
      publish(); schedulePoll()
      return true
    } catch {
      if (disposed || sequence !== readSequence) return false
      loading = false
      error = '未结算写入清单刷新失败，当前记录仍保留；请稍后重试。'
      publish(); schedulePoll()
      return false
    }
  }

  async function reconcileWrite(intentId) {
    if (disposed) return { ok: false, reason: 'disposed' }
    const target = trustedUnsettledWriteTarget(items, intentId)
    if (!target) return { ok: false, reason: 'not-trusted' }
    if (reconciling.has(intentId)) return { ok: false, reason: 'in-progress' }
    reconciling.add(intentId); error = ''; publish()
    try {
      const result = await reconcile(intentId)
      const resolution = result?.resolution
      const verified = result?.intentId === intentId
        && resolution?.code === 'GEWU_WRITE_NOT_APPLIED_VERIFIED'
        && resolution?.method === 'trusted-ontology-readback'
        && resolution?.evidence?.matchedKeyCount === 0
      if (!verified) {
        error = '核对回执未证明本批未写入，仍未解除阻止。请人工只读核对当前本体，不要重复提交。'
        publish(); return { ok: false, reason: 'unverified' }
      }
      const refreshed = await refresh({ quiet: true })
      error = refreshed ? '' : '已完成未写入核验，但清单刷新失败；请手动刷新，不要重复提交。'
      publish()
      return { ok: true, result, refreshed }
    } catch (failure) {
      error = unsettledWriteFailureNotice(failure)
      publish()
      return { ok: false, reason: 'error', notice: error }
    } finally {
      reconciling.delete(intentId); publish()
    }
  }

  return {
    refresh,
    reconcile: reconcileWrite,
    dispose() {
      disposed = true
      readSequence += 1
      cancelPoll()
    },
    state: snapshot,
  }
}