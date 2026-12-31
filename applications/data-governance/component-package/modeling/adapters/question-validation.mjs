// Trusted business-question validation completion rules. The bridge only
// returns server-persisted validation records; completion is never inferred
// from a status label on an old record or from the send acknowledgement alone.

export const VALIDATION_BATCH_LIMIT = 200
export const VALIDATION_POLL_FIRST_DELAY_MS = 2000
export const VALIDATION_POLL_INTERVAL_MS = 5000
export const VALIDATION_TIMEOUT_MS = 120000
export const VALIDATION_CLOCK_SKEW_MS = 5 * 60 * 1000

const TERMINAL_VALIDATION_STATUSES = new Set([
  'answerable',
  'partially_answerable',
  'partial',
  'not_answerable',
  'unanswerable',
  'ambiguous',
])

function text(value) {
  return String(value ?? '').trim()
}

export function normalizeValidationStatus(value) {
  return text(value).toLowerCase()
}

export function isTerminalValidationStatus(value) {
  return TERMINAL_VALIDATION_STATUSES.has(normalizeValidationStatus(value))
}

// Bind validation work to the actual ontology id and business version read
// from the ontology row. Never use a component-local revision as identity.
export function businessValidationContext(nativeModelContext, nativeOntologyModel) {
  const context = nativeModelContext?.value ?? nativeModelContext
  const model = nativeOntologyModel?.value ?? nativeOntologyModel
  if (!context || typeof context !== 'object' || !model || typeof model !== 'object') return null
  const projectId = Number(context.projectId)
  const ontologyId = Number(context.ontologyId)
  const modelId = Number(model.id ?? model.ontology_id)
  const modelProjectId = Number(model.project_id)
  const businessVersion = text(model.version)
  if (context.loaded !== true || !Number.isSafeInteger(projectId) || projectId < 1
      || !Number.isSafeInteger(ontologyId) || ontologyId < 1
      || modelId !== ontologyId || modelProjectId !== projectId || !businessVersion) return null
  return { projectId, ontologyId, businessVersion }
}

export function sameBusinessValidationContext(left, right) {
  return Boolean(left && right
    && Number(left.projectId) === Number(right.projectId)
    && Number(left.ontologyId) === Number(right.ontologyId)
    && text(left.businessVersion) === text(right.businessVersion))
}

export function validationQuestionId(item = {}) {
  const direct = text(item?.question_id ?? item?.questionId)
  const ref = text(item?.question_ref ?? item?.questionRef)
  if (direct && ref && direct !== ref) return ''
  return direct || ref
}

export function validationRecordId(item = {}) {
  return text(item?.validation_id ?? item?.validationId ?? item?.id)
}

export function validationRecordVersion(item = {}) {
  const value = Number(item?.ontology_version_id ?? item?.ontologyVersionId)
  return Number.isSafeInteger(value) && value > 0 ? value : 0
}

export function validationValidatedAtMs(item = {}) {
  const raw = item?.validated_at ?? item?.validatedAt
  if (raw == null || raw === '') return null
  const parsed = typeof raw === 'number' ? raw : Date.parse(String(raw))
  return Number.isFinite(parsed) ? parsed : null
}

export function validationItems(payload) {
  const body = payload?.data && typeof payload.data === 'object' ? payload.data : payload
  return body && Array.isArray(body.items) ? body.items : null
}

function newerRecord(current, candidate) {
  if (!current) return candidate
  const currentTime = validationValidatedAtMs(current)
  const candidateTime = validationValidatedAtMs(candidate)
  if (candidateTime != null && (currentTime == null || candidateTime > currentTime)) return candidate
  return current
}

export function latestValidationRecords(payload) {
  const items = validationItems(payload)
  const records = {}
  if (!items) return records
  for (const item of items) {
    const questionId = validationQuestionId(item)
    if (!questionId || !validationRecordId(item)) continue
    records[questionId] = newerRecord(records[questionId], item)
  }
  return records
}

export function validationSummaryFromRecords(records = {}) {
  const summary = { total: 0, answerable: 0, partially_answerable: 0, not_answerable: 0, ambiguous: 0 }
  for (const record of Object.values(records || {})) {
    const status = normalizeValidationStatus(record?.validation_status ?? record?.validationStatus)
    if (!isTerminalValidationStatus(status)) continue
    summary.total += 1
    if (status === 'answerable') summary.answerable += 1
    else if (status === 'partially_answerable' || status === 'partial') summary.partially_answerable += 1
    else if (status === 'not_answerable' || status === 'unanswerable') summary.not_answerable += 1
    else if (status === 'ambiguous') summary.ambiguous += 1
  }
  return summary
}

export function captureValidationBaseline(payload, context, expectedIds) {
  const items = validationItems(payload)
  const ids = [...new Set((Array.isArray(expectedIds) ? expectedIds : []).map(text).filter(Boolean))]
  if (!context || !ids.length || !items) return null
  const baseline = { ontologyId: Number(context.ontologyId), businessVersion: text(context.businessVersion), expectedIds: ids, recordIdsByQuestion: {}, latestByQuestion: {} }
  for (const id of ids) {
    baseline.recordIdsByQuestion[id] = []
    baseline.latestByQuestion[id] = null
  }
  for (const item of items) {
    if (!item || typeof item !== 'object') return null
    const direct = text(item.question_id ?? item.questionId)
    const ref = text(item.question_ref ?? item.questionRef)
    if (direct && ref && direct !== ref) return null
    const questionId = validationQuestionId(item)
    if (!questionId || !ids.includes(questionId)) continue
    const recordId = validationRecordId(item)
    if (!recordId) return null
    const recordVersion = validationRecordVersion(item)
    if (recordVersion && recordVersion !== baseline.ontologyId) continue
    if (!baseline.recordIdsByQuestion[questionId].includes(recordId)) baseline.recordIdsByQuestion[questionId].push(recordId)
    baseline.latestByQuestion[questionId] = newerRecord(baseline.latestByQuestion[questionId], item)
  }
  for (const id of ids) {
    baseline.latestByQuestion[id] = validationValidatedAtMs(baseline.latestByQuestion[id])
  }
  return baseline
}

export function evaluateValidationCompletion({ payload, context, expectedIds, baseline, submittedAtMs }) {
  const items = validationItems(payload)
  const ids = [...new Set((Array.isArray(expectedIds) ? expectedIds : []).map(text).filter(Boolean))]
  const result = {
    complete: false,
    partial: false,
    unprovable: true,
    completedIds: [],
    unresolvedIds: [...ids],
    completedRecords: {},
    conflicts: [],
    reason: 'invalid_payload',
  }
  if (!items || !context || !ids.length || !baseline
      || Number(baseline.ontologyId) !== Number(context.ontologyId)
      || text(baseline.businessVersion) !== text(context.businessVersion)) return result
  const baselineIds = new Set(Object.values(baseline.recordIdsByQuestion || {}).flat())
  const expectedSet = new Set(ids)
  const conflicts = new Set()
  for (const item of items) {
    if (!item || typeof item !== 'object') return { ...result, reason: 'malformed_record' }
    const direct = text(item.question_id ?? item.questionId)
    const ref = text(item.question_ref ?? item.questionRef)
    if (direct && ref && direct !== ref && (expectedSet.has(direct) || expectedSet.has(ref))) conflicts.add(direct || ref)
  }
  for (const questionId of ids) {
    const candidates = []
    for (const item of items) {
      if (validationQuestionId(item) !== questionId) continue
      if (conflicts.has(questionId)) continue
      const recordId = validationRecordId(item)
      const recordVersion = validationRecordVersion(item)
      const status = normalizeValidationStatus(item.validation_status ?? item.validationStatus)
      const validatedAt = validationValidatedAtMs(item)
      if (!recordId || baselineIds.has(recordId) || recordVersion !== Number(context.ontologyId)) continue
      if (!isTerminalValidationStatus(status) || validatedAt == null) continue
      const priorTime = Number(baseline.latestByQuestion?.[questionId] ?? NaN)
      if (Number.isFinite(priorTime)) {
        if (validatedAt < priorTime) continue
      } else if (Number.isFinite(Number(submittedAtMs)) && validatedAt < Number(submittedAtMs) - VALIDATION_CLOCK_SKEW_MS) {
        continue
      }
      candidates.push({ item, validatedAt })
    }
    candidates.sort((a, b) => b.validatedAt - a.validatedAt)
    if (candidates.length) {
      result.completedIds.push(questionId)
      result.completedRecords[questionId] = candidates[0].item
    }
  }
  result.unresolvedIds = ids.filter(id => !result.completedIds.includes(id))
  result.conflicts = [...conflicts]
  result.reason = conflicts.size ? 'question_id_conflict' : 'incomplete'
  result.unprovable = false
  result.partial = result.completedIds.length > 0 && result.unresolvedIds.length > 0
  result.complete = result.completedIds.length === ids.length && conflicts.size === 0
  if (result.complete) result.reason = 'complete'
  return result
}