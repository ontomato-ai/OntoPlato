const PENDING_SEMANTIC_STATES = new Set([
  'local_only',
  'different',
  'remote_missing',
  'unbound_remote_match',
  'identity_conflict',
  'ambiguous_name',
])

export function isPendingSemanticState(state) {
  return PENDING_SEMANTIC_STATES.has(String(state || ''))
}

export function pendingSemanticCount(rows = []) {
  return rows.filter(row => isPendingSemanticState(row?.visible_sync_state || row?.sync_state)).length
}
