// GeWu only. Use the platform's managed, run-scoped Workbench callback, never
// an external account, a presentation token or a caller-selected endpoint.
import { createHash } from 'node:crypto'
import { pathToFileURL } from 'node:url'

const panel = { applicationId: 'app-datagov-workbench', useId: 'datagov-workbench-main' }
const reads = {
  overview: 'modeling.gewu_sourceOverview', scope: 'modeling.gewu_readModelingScope',
  prescan: 'modeling.gewu_modelingPrescan', table: 'modeling.gewu_tableSchema',
  match: 'wizard.gewu_readExpectedMatch', model: 'modeling.gewu_readOntologyModel',
  mappings: 'modeling.gewu_readMappings', coverage: 'report.gewu_readWorkbenchCoverage',
  checks: 'checks.gewu_readWorkbenchChecks', todos: 'checks.gewu_readGovernanceTodos',
  'connection-test': 'sources.gewu_testDatabaseConnection',
  knowledge: 'modeling.gewu_readKnowledge', profile: 'modeling.gewu_fieldProfile',
}
const writer = 'modeling.gewu_writeOntology'
const sourceWriter = 'sources.gewu_saveDatasource'
const knowledgeWriter = 'modeling.gewu_saveKnowledgeAsset'
const id = n => Number.isSafeInteger(n) && n > 0
const key = s => typeof s === 'string' && /^[a-zA-Z0-9_-]{1,160}$/.test(s)
const object = x => !!x && typeof x === 'object' && !Array.isArray(x)
const rows = a => Array.isArray(a) && a.length > 0 && a.every(object)
const ensure = (valid, code) => { if (!valid) throw new Error(code) }
const shape = (arg, keys) => ensure(object(arg) && Object.keys(arg).every(k => keys.includes(k)), 'INVALID_ARGUMENTS')
const canonical = (_, v) => object(v) ? Object.fromEntries(Object.keys(v).sort().map(k => [k, v[k]])) : v

function datasourceValues(input) {
  shape(input, ['name','type','description','tags','config'])
  ensure(typeof input.name === 'string' && input.name.trim() && input.name.trim().length <= 200, 'INVALID_DATASOURCE')
  ensure(typeof input.type === 'string' && /^[a-z0-9][a-z0-9_-]{0,63}$/i.test(input.type), 'INVALID_DATASOURCE')
  ensure(input.description === undefined || typeof input.description === 'string', 'INVALID_DATASOURCE')
  ensure(input.tags === undefined || (Array.isArray(input.tags) && input.tags.length <= 100 && input.tags.every(tag => typeof tag === 'string')), 'INVALID_DATASOURCE')
  ensure(object(input.config) && Object.keys(input.config).length > 0, 'INVALID_DATASOURCE')
  return { name: input.name.trim(), type: input.type.trim().toLowerCase(),
    ...(input.description !== undefined && { description: input.description }),
    ...(input.tags !== undefined && { tags: [...input.tags] }), config: input.config }
}

const KNOWLEDGE_KINDS = new Set(['object','term','rule','relation','flow','interview_note'])
const KNOWLEDGE_KEYS = ['kind','id','name','title','content','evidence_refs','definition','object_type','domain','status','attributes','aliases','english_name','related_object_id','field_mapping_hint','rule_kind','applicable_scope','applicable_object_id','condition_expression','business_formula','severity','subject_object_id','predicate','object_object_id','relation_type','description','flow_type','participants','nodes','edges','lane_positions']
function knowledgeAssetInput(input) {
  shape(input, KNOWLEDGE_KEYS)
  ensure(typeof input.kind === 'string' && KNOWLEDGE_KINDS.has(input.kind), 'INVALID_KNOWLEDGE_ASSET')
  ensure(input.id === undefined || id(input.id), 'INVALID_KNOWLEDGE_ASSET')
  if (input.kind === 'interview_note') {
    ensure(!input.id && typeof input.title === 'string' && input.title.trim() && input.title.trim().length <= 200
      && typeof input.content === 'string' && input.content.trim(), 'INVALID_KNOWLEDGE_ASSET')
    ensure(input.evidence_refs === undefined || Array.isArray(input.evidence_refs), 'INVALID_KNOWLEDGE_ASSET')
  } else if (input.id === undefined) {
    const required = input.kind === 'relation' ? ['subject_object_id','predicate','object_object_id'] : ['name']
    ensure(required.every(key => input[key] !== undefined && input[key] !== null && typeof input[key] !== 'object' && String(input[key]).trim()), 'INVALID_KNOWLEDGE_ASSET')
  }
  return input
}
function knowledgeReadInput(input) {
  shape(input, ['kind','id','query'])
  ensure(input.kind === undefined || input.kind === 'all' || KNOWLEDGE_KINDS.has(input.kind), 'INVALID_KNOWLEDGE_FILTER')
  ensure(input.id === undefined || id(input.id), 'INVALID_KNOWLEDGE_ID')
  ensure(input.query === undefined || typeof input.query === 'string', 'INVALID_KNOWLEDGE_FILTER')
  return input
}
function profileArguments(input) {
  shape(input, ['sourceId','tableName','schema','fields'])
  ensure(id(input.sourceId) && typeof input.tableName === 'string' && input.tableName.trim(), 'INVALID_PROFILE_ARGUMENTS')
  ensure(input.schema === undefined || typeof input.schema === 'string', 'INVALID_PROFILE_ARGUMENTS')
  ensure(input.fields === undefined || (Array.isArray(input.fields) && input.fields.length > 0
    && input.fields.every(field => typeof field === 'string' && field.trim())), 'INVALID_PROFILE_ARGUMENTS')
  return [input.sourceId, input.tableName.trim(), input.schema || undefined, input.fields]
}

function validateChange({ action, payload, ontologyId }, sources) {
  const field = action === 'batch_write' ? 'objects' : action
  ensure(['batch_write','entities','attributes','relationships','domains'].includes(action)
    && (ontologyId || ['batch_write','entities'].includes(action)) && rows(payload?.[field]), 'INVALID_CHANGE')
  shape(payload, [field, 'scope_hash', ...(['objects','entities'].includes(field)
    ? ['relationships','object_decisions','boundary_decisions', ...(field === 'objects' ? ['domains'] : [])]
    : field === 'attributes' ? ['entity_key'] : [])])
  if (payload.relationships !== undefined) {
    ensure(Array.isArray(payload.relationships) && payload.relationships.every(r => object(r)
      && r.boundary_decision === 'keep_as_relationship' && !('realization' in r || 'from_class' in r || 'to_class' in r)),
    'INVALID_RELATIONSHIP_BOUNDARY')
  }
  function verifyRefs(value) {
    if (!value || typeof value !== 'object') return
    if (Object.hasOwn(value, 'datasource_id')) {
      const source = sources.find(s => s.sourceId === value.datasource_id)
      const table = value.table_name ?? value.primary_source_table
      ensure(source && (!table || source.tables.some(t => t.name === table)), 'SOURCE_CHANGED')
    }
    Object.values(value).forEach(verifyRefs)
  }
  verifyRefs(payload)
}

function graphOf(model, projectId, ontologyId) {
  ensure(model?.id === ontologyId && model.project_id === projectId, 'MODEL_CHANGED')
  const graph = typeof model.model_json === 'string' ? JSON.parse(model.model_json) : model.model_json ?? model
  ensure(Array.isArray(graph?.classes) && graph.classes.every(c => c?.class_name && Array.isArray(c.attributes ?? []))
    && Array.isArray(graph.relationships ?? []) && Array.isArray(graph.domains ?? []), 'INVALID_MODEL')
  return { classes: graph.classes, relationships: graph.relationships ?? [], domains: graph.domains ?? [] }
}

export async function execute(verb, input = {}, env = process.env, request = fetch) {
  const { ONTOMATO_SESSION_ID: sessionId, ONTOMATO_RUN_ID: runId,
    ONTOMATO_WORKBENCH_URL: base, ONTOMATO_EXECUTION_CALLBACK: credential } = env
  ensure(key(sessionId) && key(runId) && credential && base, 'MANAGED_RUN_REQUIRED')
  const url = new URL(base)
  ensure(['http:', 'https:'].includes(url.protocol) && !url.username && !url.password && !url.search && !url.hash
    && url.pathname.endsWith('/sessions/' + sessionId + '/business/workbench'), 'INVALID_CALLBACK')
  ensure(verb === 'write' || verb === 'datasource' || verb === 'knowledge-save' || Object.hasOwn(reads, verb), 'UNKNOWN_COMMAND')

  // Preserve the run locale across the managed callback, including questions.
  const language = String(env.ONTOMATO_LANGUAGE || '').trim().replaceAll('_', '-')
  const locale = /^[a-z]{2,3}(-[a-z0-9]{2,8})*$/i.test(language) ? language : 'zh-CN'
  async function post(endpoint, body) {
    const response = await request(url.href + '/api/panel-operations/' + endpoint, {
      method: 'POST', redirect: 'error', signal: AbortSignal.timeout(90000),
      headers: { 'Content-Type': 'application/json', Accept: 'application/json', 'Accept-Language': locale,
        'X-Ontomato-Callback-Credential': credential, 'X-Ontomato-Run-Id': runId, 'X-Ontomato-Session-Id': sessionId },
      body: JSON.stringify(body),
    })
    const result = await response.json().catch(() => null)
    if (!response.ok) {
      const code = result?.error?.code ?? result?.code
      throw Error('HTTP_' + response.status + (/^[A-Z][A-Z_0-9]{1,64}$/.test(code) ? '_' + code : ''))
    }
    ensure(object(result), 'INVALID_RESPONSE')
    return result
  }
  function operation(operationId, args) {
    const call = { ...(operationId === writer || operationId === sourceWriter || operationId === knowledgeWriter ? { target: null } : {}), input: { args } }
    // The platform indexes persisted intents by owner + runId + toolCallId.
    // Include the original target (0=create), never infer an update on retry.
    const digest = createHash('sha256').update(JSON.stringify([operationId, call], canonical)).digest('hex')
    return { ...panel, operationId, agentRun: { sessionId, runId, toolCallId: 'gewu-' + digest }, call }
  }
  async function read(name, args = []) {
    const result = await post('read', operation(reads[name], args))
    ensure(result.kind === 'json' && result.value != null, 'READ_FAILED')
    return result.value
  }
  const { projectId, ontologyId, sources } = await read('overview')
  ensure(id(projectId) && (ontologyId === null || id(ontologyId)) && Array.isArray(sources)
    && sources.every(s => id(s.sourceId) && Array.isArray(s.tables)), 'INVALID_SCOPE')
  // projectId is an internal DataGov routing value. Never expose it as a
  // GeWu conversation concept or require it from the Agent input.
  const context = { ontologyId }
  if (verb === 'datasource') {
    const values = datasourceValues(input)
    const intent = await post('intents', operation(sourceWriter, [values]))
    ensure(intent.operationId === sourceWriter && key(intent.intentId), 'INVALID_INTENT')
    const receipt = { kind: 'gewu.datasource.receipt', ...context, name: values.name, sourceType: values.type }
    if (intent.autoMode === false && key(intent.questionId)) return { ...receipt, status: 'pending_confirmation' }
    ensure(intent.autoMode === true && intent.questionId === undefined, 'CONFIRMATION_REQUIRED')
    const dispatch = await post('intents/' + intent.intentId + '/dispatch', {})
    const data = dispatch.outcome?.data?.result
    const created = data?.datasource || data?.source || (data?.id ? data : null)
    ensure(dispatch.intentId === intent.intentId && dispatch.kind === 'dispatched' && dispatch.outcome?.kind === 'success'
      && created && id(created.id) && Number(created.project_id) === projectId && created.name === values.name, 'WRITE_UNVERIFIED')
    const active = await read('overview')
    ensure(active.projectId === projectId && Array.isArray(active.sources), 'SOURCE_UNVERIFIED')
    const saved = active.sources.find(source => source.sourceId === created.id)
    ensure(saved && saved.name === values.name, 'SOURCE_UNVERIFIED')
    return { ...receipt, status: 'applied', sourceId: created.id, sourceType: saved.sourceType || values.type }
  }
  if (verb === 'connection-test') {
    shape(input, ['type','config'])
    ensure(typeof input.type === 'string' && /^[a-z0-9][a-z0-9_-]{0,63}$/i.test(input.type) && object(input.config) && Object.keys(input.config).length > 0, 'INVALID_DATASOURCE')
    const tested = await read(verb, [{ project_id: projectId, connector_type: input.type.trim().toLowerCase(), config: input.config }])
    return { ...context, connection: tested }
  }
  if (verb === 'knowledge') {
    return { ...context, knowledge: await read('knowledge', [knowledgeReadInput(input)]) }
  }
  if (verb === 'profile') {
    return { ...context, profile: await read('profile', profileArguments(input)) }
  }
  if (verb === 'knowledge-save') {
    const values = knowledgeAssetInput(input)
    const intent = await post('intents', operation(knowledgeWriter, [values]))
    ensure(intent.operationId === knowledgeWriter && key(intent.intentId), 'INVALID_INTENT')
    const assetName = values.kind === 'relation' ? values.predicate : values.kind === 'interview_note' ? values.title : values.name
    const receipt = { kind: 'gewu.knowledge.receipt', ...context, assetKind: values.kind, mode: values.id ? 'update' : 'create', assetName: String(assetName || '').slice(0, 200) }
    if (intent.autoMode === false && key(intent.questionId)) return { ...receipt, status: 'pending_confirmation' }
    ensure(intent.autoMode === true && intent.questionId === undefined, 'CONFIRMATION_REQUIRED')
    const dispatch = await post('intents/' + intent.intentId + '/dispatch', {})
    const data = dispatch.outcome?.data?.result
    ensure(dispatch.intentId === intent.intentId && dispatch.kind === 'dispatched' && dispatch.outcome?.kind === 'success'
      && data && data.kind === values.kind && id(data.id) && object(data.asset) && Number(data.asset.id) === data.id, 'KNOWLEDGE_WRITE_UNVERIFIED')
    const snapshot = await read('knowledge', [{ kind: values.kind, id: data.id }])
    const bucket = values.kind === 'interview_note' ? 'interview_notes' : values.kind + 's'
    const saved = (snapshot[bucket] || []).find(row => Number(row.id) === data.id)
    const savedName = values.kind === 'relation' ? saved?.predicate : values.kind === 'interview_note' ? saved?.title : saved?.name
    ensure(saved && typeof savedName === 'string' && (!assetName || savedName === String(assetName).trim()), 'KNOWLEDGE_READBACK_FAILED')
    return { ...receipt, status: 'applied', assetId: data.id, changed: data.changed || null, readback: { id: data.id, kind: values.kind, name: savedName } }
  }
  if (verb === 'write') {
    shape(input, ['ontologyId','action','payload'])
    ensure(input.ontologyId === ontologyId, 'TARGET_CHANGED')
    validateChange(input, sources)
    const { action, payload } = input
    const intent = await post('intents', operation(writer, [ontologyId ?? 0, sessionId, { action, payload }]))
    ensure(intent.operationId === writer && key(intent.intentId) && !intent.hasSecretInput, 'INVALID_INTENT')
    const receipt = { kind: 'gewu.modeling.receipt', ...context, action }
    if (intent.autoMode === false && key(intent.questionId)) return { ...receipt, status: 'pending_confirmation' }
    ensure(intent.autoMode === true && intent.questionId === undefined, 'CONFIRMATION_REQUIRED')
    const dispatch = await post('intents/' + intent.intentId + '/dispatch', {})
    const data = dispatch.outcome?.data?.result
    ensure(dispatch.intentId === intent.intentId && dispatch.kind === 'dispatched' && dispatch.outcome?.kind === 'success'
      && data?.success === true && data.outcome !== 'not_applied' && data.action === action
      && data.project_id === projectId && id(data.ontology_id) && (!ontologyId || ontologyId === data.ontology_id),
    'WRITE_UNVERIFIED')
    const active = await read('overview')
    ensure(active.projectId === projectId && active.ontologyId === data.ontology_id, 'READBACK_TARGET_CHANGED')
    const graph = graphOf(await read('model', [data.ontology_id]), projectId, data.ontology_id)
    return { ...receipt, ontologyId: data.ontology_id, status: 'applied', outcome: data.outcome, written: data.written,
      readback: { objects: graph.classes.length, attributes: graph.classes.reduce((n,c) => n + (c.attributes?.length ?? 0),0),
        relationships: graph.relationships.length, domains: graph.domains.length },
      coverage: data.coverage, auto_validation: data.auto_validation, deterministic_completion: data.deterministic_completion }
  }
  if (verb === 'prescan') {
    shape(input, ['sourceIds'])
    ensure(Array.isArray(input.sourceIds) && input.sourceIds.length && input.sourceIds.every(n =>
      sources.some(s => s.sourceId === n)), 'INVALID_SOURCE')
    return { ...context, prescan: await read(verb, [[...new Set(input.sourceIds)]]) }
  }
  if (verb === 'table' || verb === 'match') {
    const source = sources.find(s => s.sourceId === input?.sourceId)
    ensure(source, 'INVALID_SOURCE')
    if (verb === 'match') {
      shape(input, ['sourceId','relationships'])
      ensure(rows(input.relationships), 'INVALID_RELATIONSHIPS')
      return { ...context, match: await read(verb, [source.sourceId, input.relationships]) }
    }
    shape(input, ['sourceId','tableName','schema'])
    const tables = source.tables.filter(t => t.name === input.tableName && (!input.schema || t.schema === input.schema))
    ensure(tables.length === 1, 'TABLE_NOT_UNIQUE_OR_MISSING')
    const table = await read(verb, [source.sourceId, input.tableName, tables[0].schema ?? null])
    ensure(table.sourceId === source.sourceId && table.tableName === input.tableName, 'TABLE_CHANGED')
    return { ...context, table }
  }
  shape(input, [])
  if (verb === 'overview') return { ...context, sources }
  if (verb === 'scope') return { ...context, scope: await read(verb) }
  if (!ontologyId) return { ...context, state: 'no_ontology' }
  const value = await read(verb, [ontologyId])
  return { ...context, [verb]: verb === 'model' ? graphOf(value, projectId, ontologyId) : value }
}

async function main() {
  const [, , verb, inline] = process.argv
  try {
    const stdinOnly = verb === 'write' || verb === 'datasource' || verb === 'knowledge-save'
    ensure(process.argv.length <= 4 && (!stdinOnly || !inline), 'USE_STDIN')
    let raw = inline
    if (stdinOnly || inline === '-') {
      raw = ''
      process.stdin.setEncoding('utf8')
      for await (const chunk of process.stdin) {
        raw += chunk
        ensure(raw.length <= 1024 * 1024, 'INPUT_TOO_LARGE')
      }
    }
    const result = await execute(verb, raw === undefined ? {} : JSON.parse(raw))
    console.log(JSON.stringify(result))
  } catch (e) {
    // No request bodies, stack traces, secrets or callback URLs in chat.
    const code = e instanceof SyntaxError ? 'INVALID_JSON' :
      /^[A-Z][A-Z0-9_]{1,90}$/.test(e.message) ? e.message : 'CALL_FAILED'
    console.log(JSON.stringify({ kind: 'gewu.modeling.error', code, status: 'unverified',
      ...((verb === 'write' || verb === 'datasource' || verb === 'knowledge-save') && { next: 'Read model and target assets. Do not retry a write.' }) }))
    process.exitCode = 1
  }
}
if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) await main()
