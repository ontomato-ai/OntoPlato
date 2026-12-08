/** Write acknowledgements have the same meaning in live and terminal payloads. */
function stepPayload(step = {}) {
  return { ...(step.summary || {}), ...(step.result_payload || {}) }
}

function numberFrom(value, keys) {
  for (const key of keys) {
    if (value?.[key] !== undefined && value[key] !== null && Number.isFinite(Number(value[key]))) {
      return Math.max(0, Number(value[key]))
    }
  }
  return undefined
}

function countRecords(payload) {
  if (payload.record_counts) return payload.record_counts
  if (payload.records) return payload.records
  const records = (payload.tasks || []).map(task => task.runtime_summary?.record_counts || task.runtime_summary?.records).filter(Boolean)
  if (records.length) {
    return Object.fromEntries(['objects_written', 'relations_written', 'failure_count', 'failed_row_count', 'schema_operation_error_count'].flatMap(key => {
      const values = records.map(row => numberFrom(row, [key])).filter(value => value !== undefined)
      return values.length ? [[key, values.reduce((sum, value) => sum + value, 0)]] : []
    }))
  }
  return payload
}

function failureAccounting(payload, records) {
  const known = { ...records }
  for (const key of ['failed_row_count', 'schema_operation_error_count']) {
    if (payload[key] !== undefined && payload[key] !== null) known[key] = payload[key]
  }
  const quality = payload.data_quality_bypass
  const samples = quality?.records
  const total = numberFrom(quality, ['failure_count'])
  if (total !== undefined && Array.isArray(samples) && samples.length === total && samples.every(row => row?.code)) {
    const schema = samples.filter(row => row.code === 'target_schema_error').length
    known.failed_row_count ??= total - schema
    known.schema_operation_error_count ??= schema
  }
  return known
}

function accountingSteps(run) {
  return run.steps?.length ? run.steps : [{ result_payload: run }]
}

export function runCounts(run = {}) {
  const counts = { objects: 0, relations: 0, published: 0, failures: 0 }
  for (const step of accountingSteps(run)) {
    const payload = stepPayload(step)
    const records = countRecords(payload)
    const rows = payload.class_progresses || []
    const snapshot = payload.progress_stage?.record_progress || payload.record_receipts
    for (const [kind, field, keys] of [
      ['object', 'objects', ['objects_written', 'object_written', 'object_write_total']],
      ['relation', 'relations', ['relations_written', 'relation_written', 'relation_write_total']],
    ]) {
      const subset = rows.filter(row => row.class_type === kind)
      const acknowledged = numberFrom(records, keys)
      if (acknowledged !== undefined) counts[field] += acknowledged
      else if (snapshot?.[field]?.length) counts[field] += snapshot[field].reduce((sum, row) => sum + (numberFrom(row, ['synced']) ?? 0), 0)
      else counts[field] += subset.reduce((sum, row) => sum + (numberFrom(row, ['synced_rows']) ?? 0), 0)
    }
    counts.published += numberFrom(payload, ['published_count']) ?? 0
    counts.failures += numberFrom(failureAccounting(payload, records), ['failed_row_count', 'failure_count', 'failed_records', 'failed_count', 'failed'])
      ?? rows.reduce((sum, row) => sum + Number(row.failed_rows || 0), 0)
  }
  return counts
}

export function runSchemaOperationErrors(run = {}) {
  let count = 0
  const records = []
  for (const step of accountingSteps(run)) {
    const payload = stepPayload(step)
    count += numberFrom(failureAccounting(payload, countRecords(payload)), ['schema_operation_error_count']) ?? 0
    const samples = payload.data_quality_bypass?.records || payload.records?.failures || []
    records.push(...samples.filter(row => row?.code === 'target_schema_error'))
  }
  return { count, records }
}

export function runWriteNotice(run = {}) {
  const errors = new Set()
  const addError = value => {
    if (typeof value === 'string' && value.trim()) errors.add(value.trim().split('\n')[0])
  }
  addError(run.error_message)
  let partial = false
  let unknown = false
  for (const step of accountingSteps(run)) {
    const payload = stepPayload(step)
    const facts = [payload, payload.failure, payload.records, ...(payload.tasks || []).flatMap(task => (
      [task.runtime_summary, task.runtime_summary?.failure, task.runtime_summary?.records]
    )), ...(payload.results || []).map(result => result.verification_summary?.failure)].filter(Boolean)
    addError(step.error_message || payload.error_message || payload.error)
    for (const task of payload.tasks || []) addError(task.error_message || task.runtime_summary?.records?.error)
    for (const item of payload.results || []) addError(item.verification_summary?.error || item.error_summary?.message)
    if (step.status === 'failed') addError(payload.message)
    unknown ||= facts.some(fact => fact.write_outcome === 'commit_unknown' || fact.counts_scope === 'acknowledged_lower_bound')
    partial ||= facts.some(fact => fact.partial_commit === true)
  }
  const counts = runCounts(run)
  partial ||= ['failed', 'cancelled'].includes(String(run.status || '').toLowerCase()) && counts.objects + counts.relations > 0
  const reason = [...errors].join('。')
  const confirmed = `${counts.objects} 个对象、${counts.relations} 个关系`
  if (unknown) return `已确认至少写入 ${confirmed}；部分提交结果尚未确认。${reason}`
  if (partial) return `已确认写入 ${confirmed}，已提交的数据保留。${reason}`
  if (reason) return `已确认写入 ${confirmed}。${reason}`
  return ''
}
