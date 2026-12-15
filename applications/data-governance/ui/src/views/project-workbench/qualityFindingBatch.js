export function buildQualityFindingBatchRequest({ datasourceId, scope, issueKind, qualityRunId, status, note } = {}) {
  const datasource_id = Number(datasourceId)
  if (!Number.isSafeInteger(datasource_id) || datasource_id <= 0) return null
  if (status !== 'acknowledged' && status !== 'ignored') return null

  const request = { datasource_id, status }
  if (scope === 'kind') {
    request.issue_kind = String(issueKind ?? '').trim()
    if (!request.issue_kind) return null
  } else if (scope === 'run') {
    request.quality_run_id = String(qualityRunId ?? '').trim()
    if (!request.quality_run_id) return null
  } else if (scope !== 'datasource') {
    return null
  }

  const normalizedNote = String(note ?? '').trim()
  if (normalizedNote) request.note = normalizedNote
  return request
}

export function confirmQualityFindingBatchRequest(request, preview) {
  if (!request || !Number.isSafeInteger(preview?.count) || preview.count <= 0 || !preview.confirmation_token) return null
  return { ...request, confirmation_token: preview.confirmation_token, confirmed: true }
}
