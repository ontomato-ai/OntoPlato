const reviewableStatuses = new Set(['detected', 'classified', 'waiting_approval', 'auto_approved', 'blocked', 'failed'])

// 仅提示同一结构版本对中的增删。可提交候选和快照一致性仍由后端校验。
export function groupPossibleColumnRenames(changes) {
  const groups = new Map()
  for (const change of changes) {
    const row = change.raw || change
    const side = { column_added: 'added', column_removed: 'removed' }[row.change_type]
    if (!side || !reviewableStatuses.has(row.status) || !row.column_name?.trim()) continue
    const scope = [row.project_id, row.data_source_id, row.table_name, row.snapshot_before_id, row.snapshot_after_id]
    if (!scope.every(Boolean)) continue
    const key = JSON.stringify([...scope, row.fingerprint_before ?? '', row.fingerprint_after ?? ''])
    if (!groups.has(key)) groups.set(key, { key, table: row.table_name, added: [], removed: [] })
    groups.get(key)[side].push(change)
  }
  return [...groups.values()].filter(group => group.added.length && group.removed.length)
}
