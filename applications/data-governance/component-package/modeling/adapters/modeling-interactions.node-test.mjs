import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { classifyQuestionImportError, keyedQuestionImportRows, matchQuestionImportReadback, questionReadbackMatchesSnapshot, questionSaveReceiptOutcome, runQuestionImport } from './question-import.mjs'

const build = await readFile(new URL('../build.mjs', import.meta.url), 'utf8')

test('editing attributes from an object opens the first existing attribute instead of create mode', () => {
  const block = build.match(/function editWorkingAttributes\(\)\{[\s\S]*?\n\}/)?.[0] || ''
  assert.match(block, /const attributes=\(Array\.isArray\(editingObject\.value\?\.attributes\)/)
  assert.match(block, /name_en/)
  assert.match(block, /findNativeAttributeResource/)
  assert.match(block, /openEditor\('attr',\{className:key\},row\)/)
  assert.match(block, /records|record:first/)
})

function resumeHarness(bindAnswers) {
  const start = build.indexOf("const bindAnswers=inject('gewu.answer',null)")
  const end = build.indexOf('async function handleGraphRelayout', start)
  assert.ok(start >= 0 && end > start)
  const ref = value => ({value})
  const context = {
    inject: () => bindAnswers,
    question: ref({requestId: 'q-behavior'}),
    id: ref('session-behavior'),
    askSubmittingId: ref(''),
    savingMode: ref(false),
    askError: ref({requestId: 'old', message: 'stale error'}),
    notice: ref(''),
    decisionAnswer: () => ({message: '执行这项操作', selectedOption: 1}),
    refreshHistory: async () => {},
  }
  const evaluate = Function(...Object.keys(context),
    build.slice(start, end) + ';return {resumeDecision,settledConfirmationNotice,confirmationSettlementFromError};')
  return {...evaluate(...Object.values(context)), ...context}
}

const CONTRADICTORY_TEXTS = [
  '操作已完成，无需重复提交',
  '此操作已執行過',
  'This operation was already executed.',
  'Opération déjà exécutée',
]
const outerContradiction = '外层：' + CONTRADICTORY_TEXTS.join(' / ')
const innerContradiction = '内层：' + CONTRADICTORY_TEXTS.join(' / ')
const SUCCESS_NOTICE = '操作已完成，无需重复提交'
const MISSING_NOTICE = '确认状态未核实，请只读核对当前状态后再决定是否继续。'
const UNKNOWN_NOTICE = '这项操作已经提交，但结果尚未核实。请先只读核对当前状态，不要重复提交。'
const REFUSED_NOTICE = '操作被拒绝，未完成。请核对原因后再决定是否重新发起。'
const FAILED_NOTICE = '操作未完成。请核对失败原因后再决定是否重新发起。'
const PARTIAL_NOTICE = '操作仅部分完成，请核对已写入与未写入项，不要盲目重试。'
const TRUSTED_REASONS = {
  ontology_not_editable: '当前可编辑本体已变化或已发布，本次写入未执行。',
  PRODUCT_FORBIDDEN: '当前用户没有执行该操作的权限。',
  GEWU_WRITE_UNVERIFIED: '写入后未能完成可信回读核验，结果尚未核实。',
}

async function resolveNotice(path, settlement) {
  const harness = path === 'callback'
    ? resumeHarness((_deliver, settled) => async () => {
        settled(outerContradiction, {...settlement, message: innerContradiction})
        return true
      })
    : resumeHarness(() => async () => {
        const error = Object.assign(new Error(outerContradiction), {
          code: 'CONFIRMATION_ALREADY_SETTLED',
          payload: {details: {...settlement, message: innerContradiction}},
        })
        throw error
      })
  await harness.resumeDecision({})
  return harness.notice.value
}

function assertSafeNotice(notice, expected, label) {
  assert.equal(notice, expected, label)
  assert.equal(notice.includes(outerContradiction), false, label + ' outer free text leaked')
  assert.equal(notice.includes(innerContradiction), false, label + ' inner free text leaked')
  if (expected !== SUCCESS_NOTICE) {
    for (const text of CONTRADICTORY_TEXTS) assert.equal(notice.includes(text), false, label + ' leaked ' + text)
  } else {
    for (const text of CONTRADICTORY_TEXTS.slice(1)) assert.equal(notice.includes(text), false, label + ' leaked ' + text)
  }
  for (const code of ['ontology_not_editable', 'PRODUCT_FORBIDDEN', 'GEWU_WRITE_UNVERIFIED', 'SECRET_RAW_CODE', 'ACTION_OUTCOME_UNKNOWN']) {
    assert.equal(notice.includes(code), false, label + ' raw code leaked ' + code)
  }
}

for (const path of ['callback', 'exception']) {
  test(`settled confirmation ${path} uses strict status and static trusted notices only`, async () => {
    const cases = [
      ['executed', {status: 'executed', code: 'ALREADY_DISPATCHED'}, SUCCESS_NOTICE],
      ['unknown', {status: 'unknown', code: 'ACTION_OUTCOME_UNKNOWN'}, UNKNOWN_NOTICE],
      ['refused-known-code', {status: 'refused', code: 'ontology_not_editable'},
        REFUSED_NOTICE.replace('请核对原因后再决定是否重新发起。', '原因：' + TRUSTED_REASONS.ontology_not_editable)],
      ['refused-unknown-code', {status: 'refused', code: 'SECRET_RAW_CODE'}, REFUSED_NOTICE],
      ['failed-known-code', {status: 'failed', code: 'PRODUCT_FORBIDDEN'},
        FAILED_NOTICE.replace('请核对失败原因后再决定是否重新发起。', '原因：' + TRUSTED_REASONS.PRODUCT_FORBIDDEN)],
      ['failed-unknown-code', {status: 'failed', code: 'SECRET_RAW_CODE'}, FAILED_NOTICE],
      ['partial-known-code', {status: 'partial', code: 'GEWU_WRITE_UNVERIFIED'},
        PARTIAL_NOTICE + '原因：' + TRUSTED_REASONS.GEWU_WRITE_UNVERIFIED],
      ['partial-unknown-code', {status: 'partial', code: 'SECRET_RAW_CODE'}, PARTIAL_NOTICE],
      ['missing-status', {}, MISSING_NOTICE],
      ['invalid-status-success', {status: 'success', code: 'ontology_not_editable'}, MISSING_NOTICE],
      ['invalid-status-uppercase', {status: 'EXECUTED', code: 'PRODUCT_FORBIDDEN'}, MISSING_NOTICE],
      ['invalid-status-boxed', {status: new String('executed'), code: 'GEWU_WRITE_UNVERIFIED'}, MISSING_NOTICE],
    ]
    for (const [name, settlement, expected] of cases) {
      const notice = await resolveNotice(path, settlement)
      assertSafeNotice(notice, expected, path + ':' + name)
    }
  })
}

test('requirement-card import retries skip saved rows and never auto-retry unknown outcomes', async () => {
  const rows = [
    { title: '工单分布', question_text: '各责任方的工单数量如何？' },
    { title: '工单分布', question_text: '各责任方的工单数量如何？' },
    { question_id: 'q_existing', title: '已有问题', question_text: '已有问题正文' },
  ]
  const keyed = keyedQuestionImportRows(rows)
  assert.equal(new Set(keyed.map(entry => entry.key)).size, keyed.length)
  assert.deepEqual(keyedQuestionImportRows(rows).map(entry => entry.key), keyed.map(entry => entry.key))
  assert.equal(classifyQuestionImportError({ status: 403, code: 'FORBIDDEN' }), 'definite_failure')
  assert.equal(classifyQuestionImportError(Object.assign(new Error('unknown'), { outcomeKind: 'unknown' })), 'unknown')
  assert.equal(classifyQuestionImportError(Object.assign(new Error('socket closed'), { status: 503 })), 'unknown')
  assert.equal(classifyQuestionImportError(new Error('fetch failed')), 'unknown')
  let calls = []
  let row2Unknown = true
  let row3Fails = true
  const save = async row => {
    calls.push(row.title)
    if (row.title === '结果未知' && row2Unknown) {
      row2Unknown = false
      throw Object.assign(new Error('socket closed after submit'), { outcomeKind: 'unknown' })
    }
    if (row.title === '明确失败' && row3Fails) {
      row3Fails = false
      throw Object.assign(new Error('validation refused'), { status: 422 })
    }
    const questionId = 'q_' + calls.length
    return {
      question_id: questionId,
      changed: 'created',
      question: { question_id: questionId, project_id: 7, title: row.title, question_text: row.question_text },
    }
  }
  const retryRows = keyedQuestionImportRows([
    { title: '已保存', question_text: 'A' },
    { title: '结果未知', question_text: 'B' },
    { title: '明确失败', question_text: 'C' },
  ])
  const contextSnapshot = { projectId: 7, ontologyId: 9, businessVersion: 'v1' }
  const first = await runQuestionImport(retryRows, {}, save, { contextSnapshot })
  assert.equal(first.savedThisAttempt, 1)
  assert.equal(first.unknown, 1)
  assert.equal(first.failed, 1)
  assert.equal(first.outcomes[retryRows[0].key].state, 'saved')
  assert.equal(first.outcomes[retryRows[1].key].state, 'unknown')
  assert.equal(first.outcomes[retryRows[2].key].state, 'failed')
  const beforeRetry = calls.length
  const second = await runQuestionImport(retryRows, first.outcomes, save, { contextSnapshot })
  assert.deepEqual(calls.slice(beforeRetry), ['明确失败'])
  assert.equal(second.savedThisAttempt, 1)
  assert.equal(second.unknown, 1)
  assert.equal(second.failed, 0)
  const view = await readFile(new URL('../builtin/views/GewuBusinessQuestions.vue', import.meta.url), 'utf8')
  assert.match(view, /keyedQuestionImportRows\(rows\)/)
  assert.match(view, /runQuestionImport\(keyedRows, state\.outcomes/)
  assert.match(view, /未知项不会自动重试/)
  assert.match(view, /已保存项全部跳过；本次没有重复保存/)
  assert.match(view, /未知项不会自动重试/)
  assert.match(view, /已保存项全部跳过；本次没有重复保存/)
  const submitted = { title: '桥接问题', question_text: '完整正文' }
  const readback = { question_id: 'q_ok', project_id: 7, title: '桥接问题', question_text: '完整正文' }
  const validReceipt = { question_id: 'q_ok', changed: 'created', question: readback }
  assert.equal(questionSaveReceiptOutcome(submitted, validReceipt, { projectId: 7 }).state, 'saved')
  const missingNestedId = { project_id: 7, title: '桥接问题', question_text: '完整正文' }
  for (const [name, receipt, context] of [
    ['empty', {}, { projectId: 7 }],
    ['missing question', { question_id: 'q_ok', changed: 'created' }, { projectId: 7 }],
    ['missing top-level id', { changed: 'created', question: readback }, { projectId: 7 }],
    ['missing nested id', { question_id: 'q_ok', changed: 'created', question: missingNestedId }, { projectId: 7 }],
    ['conflicting ids', { ...validReceipt, question: { ...readback, question_id: 'q_other' } }, { projectId: 7 }],
    ['conflicting top-level aliases', { ...validReceipt, questionId: 'q_other' }, { projectId: 7 }],
    ['missing project context', validReceipt, {}],
    ['project mismatch', { ...validReceipt, question: { ...readback, project_id: 8 } }, { projectId: 7 }],
    ['content mismatch', { ...validReceipt, question: { ...readback, question_text: '另一段正文' } }, { projectId: 7 }],
  ]) {
    const outcome = questionSaveReceiptOutcome(submitted, receipt, context)
    assert.equal(outcome.state, 'unknown', name)
    assert.ok(outcome.message, name)
  }
  assert.equal(questionReadbackMatchesSnapshot({}, readback), false)
  assert.equal(matchQuestionImportReadback({ title: '桥接问题' }, [readback], { projectId: 7 }).state, 'not_found')
})
test('ontology and business-version switches isolate late question and resource responses', async () => {
  const project = await readFile(new URL('../../../ui/src/views/project-workbench/ProjectWorkbench.vue', import.meta.url), 'utf8')
  const view = await readFile(new URL('../builtin/views/GewuBusinessQuestions.vue', import.meta.url), 'utf8')
  assert.match(project, /function isWorkbenchContextCurrent/)
  assert.match(project, /let workbenchQuestionRequestId/)
  assert.match(project, /generation === workbenchRailGeneration/)
  assert.match(project, /watch\(currentOntologyId/)
  assert.match(project, /requestId === workbenchQuestionRequestId && isWorkbenchContextCurrent/)
  assert.match(view, /let loadSequence/)
  assert.match(view, /let validationSequence/)
  assert.match(view, /sequence !== loadSequence \|\| !isCurrentContext/)
  assert.match(view, /sequence !== validationSequence \|\| !sameBusinessValidationContext/)
  assert.match(view, /selectedIds\.value = \[\]/)
})
test('business questions are wired into the existing GeWu shell as a right-hand module', async () => {
  const { fusionWorkbenchPanelMetadata } = await import('./fusion-panels.mjs')
  const panel = fusionWorkbenchPanelMetadata(text => text).find(entry => entry.key === 'ontology.questions')
  assert.equal(panel?.layout, 'workbench')
  assert.equal(panel?.routeBacked, true)
  assert.match(build, /<GewuBusinessQuestions :context="viewPorts[.]questions"/)
  assert.match(build, /<slot name="questions" :context="viewPorts[.]questions"/)
})

test('business questions use the shared chat bridge for answerability validation and reload persisted results', async () => {
  const view = await readFile(new URL('../builtin/views/GewuBusinessQuestions.vue', import.meta.url), 'utf8')
  assert.match(view, /readQuestionValidations/)
  assert.match(view, /requestQuestionValidation/)
  assert.doesNotMatch(view, /saveQuestionValidation\(\{/)
  assert.match(view, /校验由格物助手读取当前本体后保存结果/)
  assert.match(build, /question_ids:ids,ontology_id:oid/)
  assert.match(build, /async function requestQuestionValidation/)
  assert.match(build, /const started=await submitChat\(prompt/)
  assert.match(build, /submitted:false,message:String\(notice\.value/)
  assert.doesNotMatch(build, /void submitChat\(prompt,\{source:'business_question_validation'/)
  assert.match(view, /const started = await requestValidation\.value/)
  assert.match(view, /校验请求尚未提交/)
  assert.match(view, /已提交业务问题校验，正在等待格物助手处理并保存结果/)
  assert.match(view, /pendingValidationRefresh/)
  assert.match(view, /验证结果回读格式不完整/)
  assert.match(view, /本次校验已完成并回读确认/)
  assert.match(view, /待核对/)
  assert.match(view, /validationPollTimer = setTimeout/)
  assert.doesNotMatch(view, /readBusinessQuestions\(\{ limit: 200 \}\)/)
  assert.match(view, /readBusinessQuestions\(\)/)
  assert.match(view, /const seen = new Set\(\)/)
  assert.doesNotMatch(view, /antMessage\.success\('已交给格物助手校验/)
})

test('business question panel reuses the original list and evidence chain without adding layout CSS', async () => {
  const view = await readFile(new URL('../builtin/views/GewuBusinessQuestions.vue', import.meta.url), 'utf8')
  const listPath = new URL('../../../ui/src/views/project-workbench/WorkbenchKnowledgeQuestionList.vue', import.meta.url)
  const evidencePath = new URL('../../../ui/src/views/project-workbench/BusinessQuestionEvidenceChain.vue', import.meta.url)
  const list = await readFile(listPath, 'utf8')
  const evidence = await readFile(evidencePath, 'utf8')
  assert.match(view, /import WorkbenchKnowledgeQuestionList from '@\/views\/project-workbench\/WorkbenchKnowledgeQuestionList\.vue'/)
  assert.match(view, /import BusinessQuestionEvidenceChain from '@\/views\/project-workbench\/BusinessQuestionEvidenceChain\.vue'/)
  assert.match(view, /<WorkbenchKnowledgeQuestionList/)
  assert.match(view, /<BusinessQuestionEvidenceChain/)
  assert.doesNotMatch(view, /<style[\s>]/i)
  assert.doesNotMatch(view, /\sstyle\s*=/i)
  assert.doesNotMatch(view, /gewu-bq/)
  assert.match(list, /\.knowledge-question-list\s*\{[\s\S]*?min-width:\s*0/)
  assert.match(list, /\.knowledge-question-action\s*\{/)
  assert.match(evidence, /class="evidence-chain-x6"/)
  assert.match(evidence, /v-show="hasContent"/)
  assert.match(evidence, /class="evidence-chain-empty"/)
  assert.match(evidence, /requirements: \{ type: Array/)
  assert.match(view, /:requirements="activeRequirements"/)
  assert.match(view, /待验证对象/)
  assert.match(list, /@click="emit\('question-action', 'extract'\)"/)
  assert.match(list, /@click\.stop="emit\('question-action', 'edit'/)
  assert.match(list, /@click\.stop="emit\('question-action', 'delete'/)
  const sdkEntry = await readFile(new URL('../../../../../packages/apps-sdk/src/entries/gewu/GewuBusinessQuestions.vue', import.meta.url), 'utf8')
  assert.match(sdkEntry, /from "\.\.\/\.\.\/generated\/gewu-modeling\.js"/)
  assert.match(build, /file\('builtin\/views\/'\+name\+'\.vue'\)/)
  assert.match(build, /requestQuestionExtraction/)
  assert.match(build, /viewPorts\.questions/)
})
