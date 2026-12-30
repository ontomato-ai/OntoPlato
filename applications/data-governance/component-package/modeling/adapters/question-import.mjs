// Helpers for idempotent requirement-card question import. A requirement-card
// retry must never duplicate rows that already saved, and an uncertain send
// result must remain visibly unknown instead of being treated as failure.

function normalizedText(value) {
  return String(value ?? '').trim()
}

function normalizedField(value) {
  if (Array.isArray(value)) return value.map(normalizedField)
  return normalizedText(value)
}

const QUESTION_IMPORT_FIELDS = [
  'question_set_id', 'question_set_ref', 'question_set_name', 'title', 'question_text',
  'question_type', 'complexity_level', 'scenario_type', 'priority', 'notes',
  'expected_entities', 'expected_relations', 'expected_attributes', 'expected_datasources',
]
const QUESTION_READBACK_FIELDS = [
  'question_set_id', 'question_set_name', 'title', 'question_text', 'question_type',
  'complexity_level', 'scenario_type', 'priority', 'notes',
  'expected_entities', 'expected_relations', 'expected_attributes', 'expected_datasources',
]
const QUESTION_ID_PATTERN = /^[A-Za-z0-9_-]{1,160}$/

function aliasedId(primary, alias) {
  const first = normalizedText(primary)
  const second = normalizedText(alias)
  if (first && second && first !== second) return { id: '', conflict: true }
  return { id: first || second, conflict: false }
}

function rowQuestionId(row = {}) {
  const aliases = aliasedId(row.question_id, row.questionId)
  if (aliases.conflict || aliases.id) return aliases
  return aliasedId(row.id, undefined)
}

export function questionImportSnapshot(row = {}) {
  const snapshot = {}
  const id = rowQuestionId(row)
  if (!id.conflict && QUESTION_ID_PATTERN.test(id.id)) snapshot.question_id = id.id
  for (const field of QUESTION_READBACK_FIELDS) {
    if (!Object.hasOwn(row, field)) continue
    const value = normalizedField(row[field])
    if (Array.isArray(value) || normalizedText(value)) snapshot[field] = value
  }
  return snapshot
}

export function questionImportKey(row = {}) {
  const idResult = rowQuestionId(row)
  const id = idResult.conflict ? '' : idResult.id
  // Include every saved field so editing a row cannot inherit an earlier
  // success/unknown outcome from a different payload, including an update of
  // an existing question id.
  const payload = QUESTION_IMPORT_FIELDS.map(key => [key, normalizedField(row[key])])
  return (id ? `id:${id}:` : 'row:') + JSON.stringify(payload)
}

export function keyedQuestionImportRows(rows) {
  const counts = new Map()
  return (Array.isArray(rows) ? rows : []).map((row, index) => {
    const base = questionImportKey(row)
    const occurrence = (counts.get(base) || 0) + 1
    counts.set(base, occurrence)
    return { key: `${base}#${occurrence}`, index, row }
  })
}

// Reuse an earlier outcome only for the exact question id or the complete
// submitted snapshot. A title alone is never enough to inherit a saved,
// failed or unknown outcome.
export function questionImportRowState(entry, outcomes) {
  const exact = outcomes?.[entry?.key]
  if (exact?.state) return { state: exact.state, outcome: exact, exact: true }
  const row = entry?.row || {}
  const idResult = rowQuestionId(row)
  const id = idResult.conflict ? '' : idResult.id
  const candidates = Object.entries(outcomes || {}).filter(([, outcome]) => {
    if (!outcome || typeof outcome !== 'object') return false
    const priorIdResult = aliasedId(outcome.questionId ?? outcome.snapshot?.question_id, undefined)
    const priorId = priorIdResult.conflict ? '' : priorIdResult.id
    if (id) return priorId === id
    return questionReadbackMatchesSnapshot(outcome.snapshot, row)
  })
  if (candidates.length === 1) {
    return { state: candidates[0][1].state, outcome: candidates[0][1], exact: false, previousKey: candidates[0][0] }
  }
  if (candidates.length > 1) return { state: 'ambiguous', outcome: null, exact: false }
  return { state: 'new', outcome: null, exact: false }
}

export function questionReadbackMatchesSnapshot(snapshot, row) {
  if (!snapshot || typeof snapshot !== 'object' || Array.isArray(snapshot) || !row || typeof row !== 'object' || Array.isArray(row)) return false
  const snapshotId = normalizedText(snapshot.question_id)
  const rowId = aliasedId(row.question_id, row.questionId)
  if (rowId.conflict) return false
  if (snapshotId) {
    if (rowId.id !== snapshotId) return false
  } else if (!normalizedText(snapshot.title) || !normalizedText(snapshot.question_text)) {
    // Without a stable id, require both title and body. Matching a title alone
    // could claim another question as this write.
    return false
  }
  let compared = snapshotId ? 1 : 0
  for (const field of QUESTION_READBACK_FIELDS) {
    if (!Object.hasOwn(snapshot, field)) continue
    compared += 1
    const expected = normalizedField(snapshot[field])
    const actual = normalizedField(row[field])
    if (Array.isArray(expected)) {
      if (!Array.isArray(actual) || JSON.stringify(actual) !== JSON.stringify(expected)) return false
    } else if (normalizedText(actual) !== normalizedText(expected)) {
      return false
    }
  }
  return compared > 0
}

export function matchQuestionImportReadback(snapshot, rows, context = {}) {
  const expectedProjectId = Number(context.projectId)
  if (!Number.isSafeInteger(expectedProjectId) || expectedProjectId < 1) {
    return { state: 'unavailable', reason: 'missing_project_context' }
  }
  const expectedOntologyId = Number(context.ontologyId)
  const expectedBusinessVersion = normalizedText(context.businessVersion)
  const matches = []
  let malformed = 0
  for (const row of Array.isArray(rows) ? rows : []) {
    if (!row || typeof row !== 'object' || Array.isArray(row)) continue
    if (Number(row.project_id ?? row.projectId) !== expectedProjectId) continue
    if (Number.isSafeInteger(expectedOntologyId) && expectedOntologyId > 0) {
      const rowOntologyValue = row.ontology_id ?? row.ontologyId
      if (rowOntologyValue !== undefined && rowOntologyValue !== null && Number(rowOntologyValue) !== expectedOntologyId) continue
      const rowVersionValue = row.ontology_version_id ?? row.ontologyVersionId
      if (rowVersionValue !== undefined && rowVersionValue !== null && Number(rowVersionValue) !== expectedOntologyId) continue
    }
    if (expectedBusinessVersion) {
      const rowBusinessVersion = normalizedText(row.business_version ?? row.businessVersion ?? row.version)
      if (rowBusinessVersion && rowBusinessVersion !== expectedBusinessVersion) continue
    }
    if (!questionReadbackMatchesSnapshot(snapshot, row)) continue
    const questionId = aliasedId(row.question_id, row.questionId)
    if (questionId.conflict || !QUESTION_ID_PATTERN.test(questionId.id)) {
      malformed += 1
      continue
    }
    matches.push({ questionId: questionId.id, row })
  }
  if (malformed > 0 || matches.length > 1) return { state: 'ambiguous', matches: matches.length, malformed }
  if (matches.length === 1) return { state: 'verified', questionId: matches[0].questionId, row: matches[0].row }
  return { state: 'not_found' }
}

export function classifyQuestionImportError(error) {
  const outcome = error?.outcome ?? error?.response?.outcome
  const kind = String(error?.outcomeKind ?? outcome?.kind ?? '').trim().toLowerCase()
  const code = String(error?.code ?? error?.problem?.code ?? error?.payload?.error?.code ?? outcome?.code ?? '').trim().toUpperCase()
  if (kind === 'unknown' || [
    'ACTION_OUTCOME_UNKNOWN', 'GEWU_WRITE_UNVERIFIED', 'GEWU_WRITE_UNSETTLED', 'GEWU_WRITE_IN_FLIGHT',
    'QUESTION_SAVE_UNVERIFIED', 'QUESTION_READBACK_FAILED', 'QUESTION_DELETE_UNVERIFIED',
  ].includes(code) || code.includes('CONFLICT')) {
    return 'unknown'
  }
  const status = Number(error?.status ?? error?.statusCode ?? error?.response?.status ?? error?.problem?.status)
  if (Number.isFinite(status) && status >= 400 && status < 500 && ![408, 409, 425, 429].includes(status)) {
    return 'definite_failure'
  }
  if (kind === 'refusal' || kind === 'failure' || /^(INVALID_|FORBIDDEN$|NOT_FOUND$|UNAUTHORIZED$|PERMISSION_DENIED$)/.test(code)) {
    return 'definite_failure'
  }
  // Timeout, socket, 5xx, 409 and transport errors can happen after the server
  // accepted the save. Never turn them into a retryable success/failure claim.
  return 'unknown'
}

// The native bridge contract is
// { question_id, changed: 'created'|'updated', question: readback }. Both the
// top-level id and nested readback id must exist and agree with the submitted
// project and content. An empty/partial/conflicting receipt stays unknown.
export function questionSaveReceiptOutcome(row = {}, receipt, context = {}) {
  if (!receipt || typeof receipt !== 'object' || Array.isArray(receipt)) {
    return { state: 'unknown', message: '保存回执为空或格式异常，不能判定已保存' }
  }
  if (receipt.success === false || receipt.ok === false || receipt.error || receipt.code) {
    return { state: 'unknown', message: '保存回执包含未处理状态，不能判定已保存' }
  }
  const contextProjectId = Number(context?.projectId)
  const rowProjectId = Number(row?.project_id ?? row?.context?.projectId)
  const expectedProjectId = Number.isSafeInteger(contextProjectId) && contextProjectId > 0 ? contextProjectId : rowProjectId
  if (!Number.isSafeInteger(expectedProjectId) || expectedProjectId < 1) {
    return { state: 'unknown', message: '保存回执缺少可信项目上下文，不能判定已保存' }
  }
  const requestedId = aliasedId(row?.question_id, row?.questionId)
  if (requestedId.conflict) {
    return { state: 'unknown', conflict: true, message: '提交行的问题编号字段互相冲突，不能判定已保存' }
  }
  const savedId = aliasedId(receipt?.question_id, receipt?.questionId)
  if (savedId.conflict) {
    return { state: 'unknown', conflict: true, message: '保存回执顶层问题编号字段互相冲突，不能判定已保存' }
  }
  if (!QUESTION_ID_PATTERN.test(savedId.id)) {
    return { state: 'unknown', message: '保存回执缺少有效顶层问题编号，不能判定已保存' }
  }
  if (requestedId.id && savedId.id !== requestedId.id) {
    return { state: 'unknown', conflict: true, message: '保存回执顶层问题编号与请求不一致，不能判定已保存' }
  }
  const changed = normalizedText(receipt?.changed).toLowerCase()
  if (!['created', 'updated'].includes(changed)) {
    return { state: 'unknown', message: '保存回执缺少可信的新增/更新结果，不能判定已保存' }
  }
  if ((requestedId.id && changed !== 'updated') || (!requestedId.id && changed !== 'created')) {
    return { state: 'unknown', conflict: true, message: '保存回执的变更类型与请求冲突，不能判定已保存' }
  }
  const readback = receipt?.question
  if (!readback || typeof readback !== 'object' || Array.isArray(readback)) {
    return { state: 'unknown', message: '保存回执缺少完整回读问题，不能判定已保存' }
  }
  const readbackId = aliasedId(readback?.question_id, readback?.questionId)
  if (readbackId.conflict) {
    return { state: 'unknown', conflict: true, message: '回读问题编号字段互相冲突，不能判定已保存' }
  }
  if (!readbackId.id || readbackId.id !== savedId.id) {
    return { state: 'unknown', conflict: true, message: '回读问题编号与顶层保存编号缺失或不一致，不能判定已保存' }
  }
  const readbackProjectId = Number(readback?.project_id ?? readback?.projectId)
  if (!Number.isSafeInteger(readbackProjectId) || readbackProjectId !== expectedProjectId) {
    return { state: 'unknown', conflict: true, message: '回读项目上下文与保存上下文不一致，不能判定已保存' }
  }
  if (!questionReadbackMatchesSnapshot(questionImportSnapshot(row), readback)) {
    return { state: 'unknown', conflict: true, message: '回读内容与原提交快照不一致，不能判定已保存' }
  }
  return { state: 'saved', questionId: savedId.id }
}

export async function runQuestionImport(keyedRows, previousOutcomes, save, options = {}) {
  const outcomes = { ...(previousOutcomes || {}) }
  const canContinue = typeof options.canContinue === 'function' ? options.canContinue : () => true
  const outcomeLabel = entry => normalizedText(entry?.row?.title) || normalizedText(entry?.row?.question_text).slice(0, 80) || normalizedText(entry?.key)
  const contextSnapshot = options.contextSnapshot && typeof options.contextSnapshot === 'object' ? { ...options.contextSnapshot } : null
  let savedThisAttempt = 0
  let failed = 0
  let unknown = 0
  let aborted = false
  for (const entry of Array.isArray(keyedRows) ? keyedRows : []) {
    if (!canContinue()) {
      aborted = true
      break
    }
    const previous = outcomes[entry.key]
    if (previous?.state === 'saved') continue
    if (previous?.state === 'unknown') {
      unknown += 1
      continue
    }
    const snapshot = questionImportSnapshot(entry.row)
    try {
      const receipt = await save(entry.row)
      const verification = questionSaveReceiptOutcome(entry.row, receipt, { projectId: contextSnapshot?.projectId })
      if (verification.state === 'saved') {
        outcomes[entry.key] = { state: 'saved', questionId: verification.questionId, label: outcomeLabel(entry), snapshot, context: contextSnapshot }
        savedThisAttempt += 1
      } else {
        outcomes[entry.key] = {
          state: 'unknown', message: verification.message, conflict: verification.conflict === true,
          label: outcomeLabel(entry), snapshot, context: contextSnapshot,
        }
        unknown += 1
      }
    } catch (error) {
      const classification = classifyQuestionImportError(error)
      if (classification === 'unknown') {
        outcomes[entry.key] = {
          state: 'unknown', message: normalizedText(error?.message),
          conflict: error?.code ? String(error.code).toUpperCase().includes('CONFLICT') : false,
          label: outcomeLabel(entry), snapshot, context: contextSnapshot,
        }
        unknown += 1
      } else {
        outcomes[entry.key] = { state: 'failed', message: normalizedText(error?.message), label: outcomeLabel(entry), snapshot, context: contextSnapshot }
        failed += 1
      }
    }
    if (!canContinue()) {
      aborted = true
      break
    }
  }
  return { outcomes, savedThisAttempt, failed, unknown, aborted }
}
