import { t } from '@/i18n'
function positiveInteger(value) {
  const number = Number(value)
  return Number.isInteger(number) && number > 0 ? number : null
}

function revisionLabel(item = {}) {
  const number = item.revision_no ?? item.revisionNo ?? item.id
  return t('本体版本 {0}', [number])
}

export function buildSyntheticRevisionOptions({ revisions = [], candidates = [], releases = [] } = {}) {
  const options = []
  for (const item of revisions || []) {
    const revisionId = positiveInteger(item.id || item.ontology_revision_id)
    if (!revisionId) continue
    options.push({
      value: `revision:${revisionId}`,
      label: revisionLabel(item),
      sourceType: 'revision',
      ontologyRevisionId: revisionId,
      ontologyReleaseId: null,
      mappingBundleId: null,
      raw: item,
    })
  }
  for (const item of candidates || []) {
    const candidateId = positiveInteger(item.id || item.candidate_id)
    const revisionId = positiveInteger(item.semantic_revision_id)
    if (!candidateId || !revisionId) continue
    const version = String(item.version || item.version_label || `#${candidateId}`)
    options.push({
      value: `candidate:${candidateId}`,
      label: t('待提交版本 {0}', [version]),
      sourceType: 'candidate',
      ontologyRevisionId: revisionId,
      ontologyReleaseId: null,
      mappingBundleId: null,
      raw: item,
    })
  }
  for (const item of releases || []) {
    if (item.release_kind && String(item.release_kind) !== 'published') continue
    const releaseId = positiveInteger(item.version_id || item.id || item.ontology_release_id)
    const revisionId = positiveInteger(item.semantic_revision_id)
    if (!releaseId || !revisionId) continue
    const version = String(item.version || item.version_label || `#${releaseId}`)
    options.push({
      value: `release:${releaseId}`,
      label: t('已固化版本 {0}', [version]),
      sourceType: 'release',
      ontologyRevisionId: revisionId,
      ontologyReleaseId: releaseId,
      mappingBundleId: positiveInteger(item.mapping_bundle_id),
      raw: item,
    })
  }
  return options
}

export function resolveSyntheticRevisionSelection(value, options = []) {
  const selected = (options || []).find(item => item.value === value)
  if (!selected) return null
  return {
    sourceType: selected.sourceType,
    ontologyRevisionId: selected.ontologyRevisionId,
    ontologyReleaseId: selected.ontologyReleaseId,
    mappingBundleId: selected.mappingBundleId,
  }
}
