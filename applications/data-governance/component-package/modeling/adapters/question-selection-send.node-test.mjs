import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { createRequire } from 'node:module'

const vue = createRequire(new URL('../../../ui/package.json', import.meta.url))('vue')
const { ref } = vue
const build = await readFile(new URL('../build.mjs', import.meta.url), 'utf8')
const start = build.indexOf('async function submitChat(text,context){')
const end = build.indexOf('const viewPorts=', start)
assert.ok(start >= 0 && end > start)
const sendPath = build.slice(start, end)

function harness() {
  const id = ref('session-validation')
  const input = ref('')
  const notice = ref('')
  const busy = ref(false)
  const loading = ref(false)
  const switching = ref(false)
  const savingMode = ref(false)
  const modeError = ref(null)
  const submittingTurn = ref(false)
  const question = ref(null)
  const nativeSession = ref(true)
  const recovery = ref(null)
  const modelingSession = ref({})
  const manualOpen = ref(false)
  const directMappingOpen = ref(false)
  const directPreview = ref(null)
  const nativeModelContext = ref({ loaded: true, projectId: 7, ontologyId: 9 })
  const scopeId = ref(7)
  const refs = ref([])
  const current = ref(null)
  const activeWorkbenchPageContext = ref({ projectId: 7, ontologyId: 9 })
  const sent = []
  const context = {
    id, input, notice, busy, loading, switching, savingMode, modeError, submittingTurn,
    question, nativeSession, recovery, modelingSession, manualOpen, directMappingOpen, directPreview,
    nativeModelContext, nativeOntologyModel: ref({ id: 9, project_id: 7, version: 'v1.0' }),
    scopeId, refs, current, activeWorkbenchPageContext, sent,
    document: { visibilityState: 'visible' },
    checkingResume: false,
    prefill: ref(null),
    normalizeContextRef: value => value,
    buildPageExecutionContextEvidence: () => ({ pageKey: 'datagov-workbench-main', projectId: 7, ontologyId: 9 }),
    editableModel: () => true,
    selectPreferredAgent: async () => true,
    nativeAgentKindForTask: () => 'modeling',
    currentOntologyEvidence: async () => ({ ontologyId: 9, state: 'current' }),
    requireBridge: () => ({ currentPage: async () => ({ kind: 'page', pageKey: 'datagov-workbench-main' }) }),
    member: {
      projection: { data: { sourceOverview: true } },
      data: { read: async () => ({ status: 'ready', value: { projectId: 7, ontologyId: 9, sources: [] } }) },
    },
    visibleModel: () => ({ classes: [], relationships: [], domains: [] }),
    canvasEvidence: () => ({ connection: 'ready', display: 'current_ontology' }),
    turnCanvasEvidence: () => { throw new Error('validation turns must not require a visual presentation'); },
    presentation: async () => { throw new Error('validation turns must not open a presentation'); },
    send: async bind => {
      const result = await bind(id.value)
      sent.push(result)
      return { ...result, prompt: input.value }
    },
    nextTick: async () => {},
    refreshHistory: async () => null,
    loadNativeModelContext: async () => {},
  }
  const names = Object.keys(context)
  const { requestQuestionValidation } = Function(...names,
    'let contextEpoch=0;' + sendPath + ';return {requestQuestionValidation}')(...Object.values(context))
  return { requestQuestionValidation, sent, context }
}

test('validation selection reaches the real chat send layer with all 51 and 200 selected ids and no unselected ids', async () => {
  const all = Array.from({ length: 201 }, (_, index) => `q_${String(index + 1).padStart(3, '0')}`)
  const selected51 = Array.from({ length: 51 }, (_, index) => all[index * 4])
  const selected200 = all.filter((_, index) => index !== 100)
  assert.equal(selected51.length, 51)
  assert.equal(selected200.length, 200)
  assert.ok(new Set(selected51).size === 51 && selected51[50] === 'q_201')
  const { requestQuestionValidation, sent } = harness()

  const first = await requestQuestionValidation(selected51, selected51.map(question_id => ({ question_id, title: `标题-${question_id}` })))
  assert.deepEqual(first.variables.execution_context.params, { question_ids: selected51, ontology_id: 9 })
  assert.equal(first.variables.execution_context.action, 'validate_business_questions')
  assert.equal(first.variables.execution_context.source, 'business_question_validation')
  assert.match(first.prompt, /其余 1 条请先用 questions 读取完整清单/)
  assert.ok(first.prompt.includes(selected51[0]))
  assert.ok(!first.prompt.includes(selected51[50]), 'the 51st selected id is below the prompt preview cap and must travel through params')
  const firstSerialized = JSON.stringify(first.variables)
  assert.ok(firstSerialized.includes(selected51[50]))
  for (const unselected of all.filter(id => !selected51.includes(id))) {
    assert.ok(!firstSerialized.includes(unselected), `unselected id leaked: ${unselected}`)
  }

  const second = await requestQuestionValidation(selected200, selected200.map(question_id => ({ question_id, title: `标题-${question_id}` })))
  assert.deepEqual(second.variables.execution_context.params, { question_ids: selected200, ontology_id: 9 })
  assert.equal(second.variables.execution_context.params.question_ids.length, 200)
  assert.equal(new Set(second.variables.execution_context.params.question_ids).size, 200)
  assert.ok(!second.variables.execution_context.params.question_ids.includes('q_101'))
  const secondSerialized = JSON.stringify(second.variables)
  assert.ok(!secondSerialized.includes('q_101'))
  assert.match(second.prompt, /其余 150 条请先用 questions 读取完整清单/)
  assert.equal(sent.length, 2)
  assert.deepEqual(sent[0].variables.execution_context.params.question_ids, selected51)
  assert.deepEqual(sent[1].variables.execution_context.params.question_ids, selected200)
})


test('blocked validation returns the concrete reason instead of false', async () => {
  const { requestQuestionValidation, context } = harness()
  context.busy.value = true
  const result = await requestQuestionValidation(['q_1'], [{ question_id: 'q_1', title: '问题一' }])
  assert.deepEqual(result, {
    submitted: false,
    message: '请先完成当前对话或回答待确认问题，再发起业务校验',
  })
})
