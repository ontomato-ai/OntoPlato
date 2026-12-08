import { parseAppTimestamp } from './time.js'

const ACTIVE = new Set(['pending', 'queued', 'running'])
const SOURCE_STAGES = new Set(['source_prepare', 'source_write', 'write_objects'])

export const isSyncActive = run => ACTIVE.has(String(run?.status || '').toLowerCase())

export function syncOverviewPercent(run) {
  if (run?.status === 'completed') return 100
  if (!isSyncActive(run)) return null
  const percent = run.batch_progress_percent ?? run.progress_percent
  return Number.isFinite(percent) && percent >= 0 ? Math.min(99, Math.round(percent)) : null
}

export function rowProgressPercent(processed, total) {
  if (count(processed) === null || count(total) === null || total === 0) return null
  return Math.min(100, Math.floor(processed * 100 / total))
}

const count = value => (Number.isFinite(value) && value >= 0 ? value : null)

function sumKnown(rows, field) {
  if (!Array.isArray(rows) || !rows.length) return null
  const counts = rows.map(row => count(row?.[field]))
  return counts.some(value => value === null) ? null : counts.reduce((sum, value) => sum + value, 0)
}

export function syncStepPayload(step) {
  const summary = step?.summary || {}
  const result = step?.result_payload || {}
  const merged = { ...summary, ...result }
  for (const key of ['class_progresses', 'recent_activity', 'logs']) {
    if (!result[key]?.length && Array.isArray(summary[key])) merged[key] = summary[key]
  }
  if (summary.progress_stage || result.progress_stage) {
    merged.progress_stage = { ...summary.progress_stage, ...result.progress_stage }
  }
  return merged
}

const stageTime = stage => Math.max(parseAppTimestamp(stage.activity_at, 0), parseAppTimestamp(stage.updated_at, 0))

export function syncProgressView(run, payloads = Array.isArray(run?.steps) ? run.steps.map(syncStepPayload) : []) {
  const stages = [...payloads, run].map(payload => payload?.progress_stage || payload).filter(stage => stage?.key)
  const stage = stages.sort((a, b) => stageTime(b) - stageTime(a))[0]
  const source = { ...stage, ...stage?.source_progress }
  const recordProgress = stages.find(candidate => candidate.record_progress)?.record_progress
  const sourceRead = count(stage?.source_rows_read ?? source.source_rows_read)
  const active = isSyncActive(run)
  const sourceTable = active && (!stage?.relation_substage || stage.relation_substage === 'resolve_contexts') && SOURCE_STAGES.has(stage?.key) && source.source_table ? {
    name: source.source_table,
    index: count(source.source_table_index),
    count: count(source.source_table_total),
    read: count(source.source_processed_rows),
    total: count(source.source_total_rows) || null,
    estimated: source.source_total_estimated !== false,
  } : null
  const apiPage = count(source.api_page ?? run?.api_page)
  const apiReceived = count(source.api_rows_received ?? run?.api_rows_received)
  const apiTotal = count(source.api_source_total ?? run?.api_source_total)
  return {
    apiProgress: active && apiPage !== null && apiReceived !== null
      ? `API 第 ${apiPage.toLocaleString()} 页 · 上游已返回 ${apiReceived.toLocaleString()}${apiTotal === null ? '' : ' / ' + apiTotal.toLocaleString()} 行`
      : null,
    label: stage?.relation_substage_label || stage?.label || run?.current_stage_label || null,
    detail: stage?.detail || run?.current_stage_detail || null,
    activityAt: stage?.activity_at || stage?.updated_at || null,
    sourceRead,
    sourceTable,
    recordProgress,
    extraction: extractionProgressText(stage?.extraction_progress || run?.extraction_progress || run?.ai_structuring_summary),
    staged: { objects: sumKnown(recordProgress?.objects, 'processed'), relations: sumKnown(recordProgress?.relations, 'processed') },
    released: { objects: sumKnown(recordProgress?.objects, 'released'), relations: sumKnown(recordProgress?.relations, 'released') },
    written: { objects: sumKnown(recordProgress?.objects, 'synced'), relations: sumKnown(recordProgress?.relations, 'synced') },
  }
}

function extractionProgressText(summary) {
  if (!summary || summary.status === 'not_executed' || count(summary.processed_rows) === null) return null
  const parts = [`AI 抽取已处理 ${summary.processed_rows.toLocaleString()}` +
    (summary.total_rows_known === true && count(summary.total_rows) !== null
      ? ` / ${summary.total_rows.toLocaleString()} 行` : ' 行')]
  if (count(summary.llm_call_count) !== null) parts.push(`模型调用 ${summary.llm_call_count.toLocaleString()} 次`)
  if (summary.cache_hits > 0) parts.push(`复用 ${summary.cache_hits.toLocaleString()} 次`)
  if (summary.restored_rows > 0) parts.push(`含断点恢复 ${summary.restored_rows.toLocaleString()} 行`)
  if (summary.failed_rows > 0) parts.push(`失败 ${summary.failed_rows.toLocaleString()} 行`)
  return parts.join(' · ')
}
