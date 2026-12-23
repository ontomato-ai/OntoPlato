import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { createRequire } from 'node:module'

const vue = createRequire(new URL('../../../ui/package.json', import.meta.url))('vue')
const { ref, computed, watch, nextTick, effectScope } = vue
const build = await readFile(new URL('../build.mjs', import.meta.url), 'utf8')
const candidate = await readFile(new URL('../../modeling-candidate/modeling-session.mjs', import.meta.url), 'utf8')
const section = (start, end) => {
  const at = build.indexOf(start), until = build.indexOf(end, at)
  assert(at >= 0 && until > at)
  return build.slice(at, until)
}
// Exercise the actual transformed session and selection code with Vue's watcher scheduling.
const transform = Function('code', 'assert', 'chatContextPath', 'file',
  section("if(id.endsWith('/modeling-session.mjs')){", "if(id.endsWith('/WorkbenchRelationGraph.vue')){")
    .replace("if(id.endsWith('/modeling-session.mjs')){", '{'))
const script = transform(candidate, assert, 'context', x => x).code
  .replace(/^import .*$/gm, '').replace(/^export /gm, '')
const evaluate = (source, context) => Function(...Object.keys(context), source)(...Object.values(context))
const { conversation } = evaluate(script + ';return {conversation}', {
  ...vue, mentions: () => [], interruptedModeling: () => null,
})
const settle = () => new Promise(resolve => setImmediate(resolve))
const history = (key, status, content, question) => ({
  status: 'ready', value: {
    session: {id: key, title: '【格物】' + key, agentId: 'agent'},
    latestRun: status && {run: {id: 'run-' + key, status}},
    pendingQuestions: question ? [{requestId: question}] : [],
    messages: content ? [{id: key, message: {role: 'assistant', content}}] : [],
  },
})

async function setup(t) {
  const scope = effectScope()
  t.after(() => scope.stop())
  const state = { A: history('A'), B: history('B', 'stopped', 'only B') }
  const session = {value: ref({primaryKey: 'A'}), async set(target) {this.value.value = target; return true}}
  const calls = []
  const operations = {send: true, cancel: true, answer: true, createSession: true, rename: true}
  const member = {key: 'modeling', projection: {operations}, data: {
    read: async (_, params, {sessionTarget}) => state[sessionTarget.primaryKey],
  }}
  const host = {instance: {
    memberPathOf: () => [], operationIdOf: (_, name) => name,
    async writeOperation(name, {call: {target, input}}) {
      const key = target.primaryKey
      calls.push([name, key, input.runId])
      await state.receipt
      const data = name === 'createSession' ? {sessionId: 'C'}
        : {delivery: {status: 'starting', runId: 'run-' + key}}
      return {response: {outcome: {kind: 'success', data}}}
    },
  }}
  const agent = {value: ref(null), async set(target) {this.value.value = target; return true}}
  const chat = scope.run(() => conversation({
    host, member, session, agent, resources: ref([]), current: ref(null), onRunProgress: () => {},
    preferredId: ref('agent'), candidates: ref({status: 'ready', value: [{primaryKey: 'agent'}]}),
  }))
  const selection = scope.run(() => evaluate(
    section('const sessions=ref([])', 'async function moveConversation') +
    section('const submittingTurn=ref(false)', 'const interrupt=computed(') +
    ';return {changeSession, sessions, submittingTurn}', {
      ...chat, session, ref, computed, watch, nextTick, backgroundSessions: new Set(),
      switching: ref(false), selected: ref(null), prefill: ref(null), mentionKey: ref(''),
    }))
  selection.sessions.value = ['A','B','C'].map(conversation_id => ({conversation_id}))
  await settle()
  return {...chat, ...selection, state, calls}
}

test('switch during a run, keep drafts separate, return to the completed answer without cancellation or replay', async t => {
  const chat = await setup(t)
  chat.state.A = history('A', 'running', 'partial A')
  chat.input.value = 'start A'
  await chat.send(async () => ({}))
  await settle()
  assert.equal(chat.busy.value, true)
  chat.input.value = 'draft A'
  await chat.changeSession('B')
  assert.equal(chat.id.value, 'B')
  assert.equal(chat.busy.value, false)
  assert.equal(chat.items.value[0].content, 'only B')
  assert.equal(chat.input.value, '')
  chat.input.value = 'draft B'
  await chat.stop()
  chat.state.A = history('A', 'stopped', 'finished A')
  await chat.changeSession('A')
  assert.equal(chat.input.value, 'draft A')
  assert.equal(chat.items.value[0].content, 'finished A')
  assert.equal(chat.busy.value, false)
  await chat.changeSession('B')
  assert.equal(chat.input.value, 'draft B')
  assert.deepEqual(chat.calls, [['send', 'A', undefined]])
})

test('switch before receipt, retain an unobserved run across a new chat, discard late reads even after A-B-A', async t => {
  const chat = await setup(t)
  const receipt = Promise.withResolvers(), stale = Promise.withResolvers()
  chat.state.receipt = receipt.promise
  chat.state.A = stale.promise
  chat.input.value = 'start A'
  const sending = chat.send(async () => ({}))
  await settle()
  await chat.changeSession('B')
  assert.equal(chat.id.value, 'A')
  receipt.resolve()
  await sending
  await settle()
  assert.equal(chat.id.value, 'B')
  chat.state.A = history('A')
  await chat.changeSession('A')
  assert.equal(chat.busy.value, true)
  await chat.changeSession(null)
  assert.equal(chat.id.value, null)
  assert.equal(chat.busy.value, false)
  chat.state.A = history('A', 'running', 'new A')
  await chat.changeSession('A')
  stale.resolve(history('A', 'stopped', 'stale A', 'old ask'))
  await settle()
  assert.equal(chat.items.value[0].content, 'new A')
  assert.equal(chat.question.value, undefined)
  assert.equal(chat.busy.value, true)
  await chat.stop()
  assert.deepEqual(chat.calls, [['send', 'A', undefined], ['cancel', 'A', 'run-A']])
})

test('first send completes create/send/rename before switching; a question is only visible on return', async t => {
  const chat = await setup(t)
  await chat.changeSession(null)
  chat.state.C = history('C')
  chat.input.value = 'first turn'
  const start = chat.send(async () => ({}))
  await chat.changeSession('B')
  await start
  await settle()
  assert.equal(chat.id.value, 'B')
  assert.deepEqual(chat.calls.map(([op,key]) => [op,key]), [['createSession','agent'],['send','C'],['rename','C']])
  chat.state.C = history('C','running','question','ask-C')
  assert.equal(chat.question.value, undefined)
  await chat.changeSession('C')
  assert.equal(chat.question.value.requestId, 'ask-C')
  await chat.changeSession('B')
  assert.equal(chat.question.value, undefined)
  assert.equal(chat.calls.length, 3)
})

test('two concurrent runs keep separate stop targets and unsent uploads', async t => {
  const chat = await setup(t)
  chat.state.A = history('A', 'running', 'still running A')
  chat.state.B = history('B', 'running', 'still running B')
  await chat.refreshHistory()
  chat.uploads.value = [{fileName: 'A.txt'}]
  await chat.changeSession('B')
  assert.equal(chat.busy.value, true)
  assert.deepEqual(chat.uploads.value, [])
  chat.uploads.value = [{fileName: 'B.txt'}]
  chat.state.B = history('B', 'stopped', 'cancelled B')
  await chat.stop()
  assert.equal(chat.busy.value, false)
  await chat.changeSession('A')
  assert.equal(chat.busy.value, true)
  assert.equal(chat.items.value[0].content, 'still running A')
  assert.equal(chat.uploads.value[0].fileName, 'A.txt')
  await chat.changeSession('B')
  assert.equal(chat.uploads.value[0].fileName, 'B.txt')
  assert.deepEqual(chat.calls, [['cancel', 'B', 'run-B']])
})

test('last click wins during submission, including switching to a blank chat', async t => {
  const chat = await setup(t)
  chat.submittingTurn.value = true
  await nextTick()
  await chat.changeSession('B')
  await chat.changeSession(null)
  assert.equal(chat.id.value, 'A')
  chat.submittingTurn.value = false
  await settle()
  assert.equal(chat.id.value, null)
  assert.deepEqual(chat.calls, [])
})

test('first send shows an optimistic user turn and title without a loading-history flash, then adopts the server echo', async t => {
  const chat = await setup(t)
  await chat.changeSession(null)
  chat.state.C = history('C')
  let writes = 0
  const gate = Promise.withResolvers()
  // Let createSession return immediately, then hold the actual send until the optimistic state is inspected.
  chat.state.receipt = {
    then(resolve, reject) {
      writes += 1
      if (writes === 1) resolve()
      else gate.promise.then(resolve, reject)
    },
  }
  chat.input.value = '232323'
  const sending = chat.send(async () => ({}))
  assert.equal(chat.input.value, '')
  assert.equal(chat.title.value, '232323')
  assert.equal(chat.loading.value, false)
  assert.equal(chat.busy.value, true)
  assert.deepEqual(chat.items.value.map(item => [item.role, item.content]), [['user', '232323']])
  await settle()
  assert.equal(chat.id.value, 'C')
  assert.equal(chat.loading.value, false, 'creating the first session must not flash a history loader over the optimistic turn')
  assert.equal(chat.title.value, '232323')
  assert.deepEqual(chat.items.value.map(item => [item.role, item.content]), [['user', '232323']])
  const echoed = history('C')
  echoed.value.messages = [
    { id: 'u-C', runId: 'run-C', message: { role: 'user', content: '232323', timestamp: 1 } },
    { id: 'a-C', runId: 'run-C', message: { role: 'assistant', content: [{ type: 'text', text: '收到' }], timestamp: 2 } },
  ]
  chat.state.C = echoed
  gate.resolve()
  await sending
  await settle()
  await settle()
  assert.equal(chat.title.value, 'C')
  assert.equal(chat.loading.value, false)
  assert.deepEqual(chat.items.value.map(item => [item.role, item.content]), [['user', '232323'], ['assistant', '收到']])
})

test('a first-send failure restores the cleared draft and removes the optimistic turn', async t => {
  const chat = await setup(t)
  await chat.changeSession(null)
  chat.state.receipt = Promise.reject(new Error('offline'))
  chat.input.value = '保留这段草稿'
  await chat.send(async () => ({}))
  await settle()
  assert.equal(chat.id.value, null)
  assert.equal(chat.input.value, '保留这段草稿')
  assert.equal(chat.title.value, '新会话')
  assert.equal(chat.loading.value, false)
  assert.equal(chat.busy.value, false)
  assert.deepEqual(chat.items.value, [])
  assert.match(chat.notice.value, /offline/)
})
