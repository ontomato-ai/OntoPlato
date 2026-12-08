import { changeStatusKey, isDataBatchChange, isPendingChange } from './changePresentation'

function sourceChangeRow(change = {}) {
  return change?.raw && typeof change.raw === 'object' ? change.raw : change
}

// isActiveWorkbenchChange 保留为兼容别名：顶部徽标与变更待办中心共用 isPendingChange 单一口径。
export function isActiveWorkbenchChange(change = {}) {
  return isPendingChange(change)
}

export function canCreateIncrementalSync(change = {}) {
  const row = sourceChangeRow(change)
  const changeId = String(change?.id || row?.id || '')
  const status = changeStatusKey(change)
  if (isDataBatchChange(change)) {
    const approvalStatus = String(row?.approval_status || change?.approvalStatus || '')
      .trim()
      .toLowerCase()
    return approvalStatus === 'approved'
      && ['committed', 'release_queued', 'release_running'].includes(status)
  }
  const type = String(row?.change_type || row?.type || '').trim().toLowerCase()
  const kind = String(row?.kind || change?.kind || '').trim().toLowerCase()
  const isDataChange = ['data_batch', 'data_event', 'row_insert', 'row_update', 'row_delete'].includes(type)
    || ['data_batch', 'data_event'].includes(kind)
    || changeId.startsWith('event:')
  return !isDataChange && status === 'applied'
}

export function summarizeWorkbenchChanges(changes = []) {
  const rows = Array.isArray(changes) ? changes : []
  const activeRows = rows.filter(isActiveWorkbenchChange)
  return {
    total: rows.length,
    activeTotal: activeRows.length,
    historyTotal: rows.length - activeRows.length,
    structure: activeRows.filter(item => item?.category === '结构变更').length,
    data: activeRows.filter(item => item?.category === '数据变更').length,
    high: activeRows.filter(item => item?.severity === 'high').length,
    pending: activeRows.length,
  }
}
