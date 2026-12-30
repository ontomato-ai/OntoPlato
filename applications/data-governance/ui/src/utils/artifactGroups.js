/**
 * Normalize runtime artifact references into user-facing delivery groups.
 * The runtime may emit artifacts on a tool step, completion event, or both;
 * this helper keeps the UI independent from the producing tool or agent role.
 */
import { t } from '@/i18n'

export function groupArtifactsForTurn(turn) {
  const items = collectTurnArtifacts(turn)
  const groups = new Map()

  for (const artifact of items) {
    if (!isDeliverableReference(artifact)) continue
    const groupId = String(
      artifact.artifact_group_id
      || artifact.bundle_id
      || artifact.group_id
      || '',
    ).trim()
    const id = groupId || `artifact:${artifact.artifact_id || artifact.id || artifact.file_name || artifact.title}`
    if (!groups.has(id)) {
      groups.set(id, {
        id,
        title: groupTitle(artifact),
        summary: String(artifact.group_summary || artifact.bundle_summary || '').trim(),
        artifacts: [],
      })
    }
    const group = groups.get(id)
    const normalized = normalizeArtifact(artifact)
    if (!normalized) continue
    if (!group.artifacts.some((entry) => artifactIdentity(entry) === artifactIdentity(normalized))) {
      group.artifacts.push(normalized)
    }
    if (!group.title || group.title === '治理产物') group.title = groupTitle(normalized)
    if (!group.summary && normalized.summary) group.summary = normalized.summary
  }

  const orderedGroups = [...groups.values()]
  const latestQualityGroupBySource = new Map()

  // A single assistant turn can first publish a report and then publish a
  // corrected report for the same datasource. Keep the latest revision in the
  // delivery area while preserving the full event history in the timeline.
  for (const group of orderedGroups) {
    const sourceKey = qualityReportSourceKey(group)
    if (sourceKey) latestQualityGroupBySource.set(sourceKey, group.id)
  }

  return orderedGroups
    .filter((group) => {
      const sourceKey = qualityReportSourceKey(group)
      return !sourceKey || latestQualityGroupBySource.get(sourceKey) === group.id
    })
    .filter((group) => group.artifacts.length)
    .map((group) => ({
      ...group,
      title: group.title || t('治理产物'),
      summary: group.summary || '',
    }))
}

function isDeliverableReference(artifact) {
  return Boolean(
    artifact?.download_url
    || artifact?.downloadUrl
    || artifact?.preview_url
    || artifact?.previewUrl,
  )
}

function collectTurnArtifacts(turn) {
  const sections = Array.isArray(turn?.sections) ? turn.sections : []
  const result = [
    ...(Array.isArray(turn?.artifacts) ? turn.artifacts : []),
    ...(Array.isArray(turn?.artifact_refs) ? turn.artifact_refs : []),
  ]
  for (const section of sections) {
    for (const item of Array.isArray(section?.items) ? section.items : []) {
      const artifacts = Array.isArray(item?.artifacts)
        ? item.artifacts
        : Array.isArray(item?.artifact_refs) ? item.artifact_refs : []
      result.push(...artifacts)
    }
  }
  return result.filter((item) => item && typeof item === 'object')
}

function normalizeArtifact(artifact) {
  const artifactId = String(artifact.artifact_id || artifact.id || '').trim()
  const fileName = String(artifact.file_name || artifact.name || '').trim()
  const title = String(artifact.title || fileName || artifact.artifact_type || '').trim()
  if (!artifactId && !fileName && !title) return null
  return {
    ...artifact,
    artifact_id: artifactId || undefined,
    title: title || t('治理产物'),
    file_name: fileName || undefined,
    summary: String(artifact.summary || '').trim(),
    mime_type: String(artifact.mime_type || artifact.mimeType || '').trim(),
    preview_url: artifact.preview_url || artifact.previewUrl || '',
    download_url: artifact.download_url || artifact.downloadUrl || '',
  }
}

function artifactIdentity(artifact) {
  return String(
    artifact?.artifact_id
    || artifact?.id
    || artifact?.download_url
    || artifact?.preview_url
    || artifact?.file_name
    || artifact?.title
    || '',
  ).trim()
}

function groupTitle(artifact) {
  const explicit = String(artifact.group_title || artifact.bundle_title || '').trim()
  if (explicit) return explicit
  const datasourceName = String(
    artifact.datasource_name
    || artifact.datasourceName
    || artifact.source_name
    || '',
  ).trim()
  const type = String(artifact.artifact_type || '').toLowerCase()
  if (type.includes('quality') || type.includes('report')) {
    return datasourceName ? t('{0} · 质量评估报告', [datasourceName]) : t('数据来源质量评估报告')
  }
  return t('治理产物')
}

function qualityReportSourceKey(group) {
  const qualityArtifacts = (group?.artifacts || []).filter(isQualityReportArtifact)
  if (!qualityArtifacts.length) return ''

  const datasourceId = qualityArtifacts
    .map((artifact) => String(artifact.datasource_id ?? artifact.datasourceId ?? '').trim())
    .find(Boolean)
  if (datasourceId) return `id:${datasourceId}`

  const datasourceName = qualityArtifacts
    .map((artifact) => String(
      artifact.datasource_name
      || artifact.datasourceName
      || artifact.source_name
      || '',
    ).trim())
    .find(Boolean)
  return datasourceName ? `name:${datasourceName}` : ''
}

function isQualityReportArtifact(artifact) {
  const type = String(artifact?.artifact_type || '').toLowerCase()
  const title = String(artifact?.group_title || artifact?.bundle_title || artifact?.title || '')
  return type.includes('quality_report')
    || type.includes('quality-report')
    || (type.includes('quality') && type.includes('report'))
    || title.includes('质量评估报告')
}
