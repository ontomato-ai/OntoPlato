// A confirmed terminal result belongs to one candidate and one active check, not to the modal.
export function releaseCheckPhase(candidate = {}, snapshot = null) {
  const active = Number(candidate.active_validation_snapshot_id || 0)
  const bound = snapshot && Number(snapshot.candidate_id) === Number(candidate.id)
    && (!active || Number(snapshot.id) === active) ? snapshot : null
  const status = String(bound?.status || candidate.validation_status || '').toLowerCase()
  const quality = String(bound?.quality_status || candidate.release_quality_status || '').toLowerCase()
  if (status === 'failed') return 'failed'
  if (status === 'completed') {
    if (quality === 'blocked') return 'blocked'
    if (quality === 'waiver_required') return 'waiver'
    if (['passed', 'released_with_waiver'].includes(quality) && (active || bound?.id)) return 'passed'
    return 'unknown'
  }
  return status === 'running' || candidate.status === 'validating' ? 'running' : 'unknown'
}

export function mustFixFindings(findings = []) {
  return findings.filter(row => ['failed', 'skipped'].includes(row.status) && row.waivable === false
    && (row.blocks_version_publish === true || (row.blocks_version_publish == null && ['fatal', 'error'].includes(row.severity))))
}

export const phaseLabels = {
  running: '检查正在进行，完成后会更新结果。', blocked: '检查已完成，有必须处理的问题。',
  failed: '检查执行失败。请查看版本记录并重新检查。', waiver: '检查已完成，需要在版本记录中确认风险。',
  passed: '检查已通过。', unknown: '暂时没有可确认的检查结果，请查看版本记录。',
}
