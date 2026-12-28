/* global process, fetch, URL, AbortSignal, console */
// GeWu only. Use the platform's managed, run-scoped Workbench callback, never
// an external account, a presentation token or a caller-selected endpoint.
import { createHash } from 'node:crypto'
import { readFileSync, statSync } from 'node:fs'
import { basename, resolve } from 'node:path'
import { pathToFileURL } from 'node:url'

const panel = { applicationId: 'app-datagov-workbench', useId: 'datagov-workbench-main' }
const reads = {
  'structure-preview': 'modeling.gewu_previewStructure',
  'composition-preview': 'modeling.gewu_previewObjectComposition',
  'snapshot-preview': 'canvas.gewu_previewCanvasCompositionDataset',
  overview: 'modeling.gewu_sourceOverview', scope: 'modeling.gewu_readModelingScope',
  prescan: 'modeling.gewu_modelingPrescan', table: 'modeling.gewu_tableSchema',
  match: 'wizard.gewu_readExpectedMatch', model: 'modeling.gewu_readOntologyModel',
  mappings: 'modeling.gewu_readMappings', 'mapping-diagnose': 'modeling.gewu_readMappings', coverage: 'report.gewu_readWorkbenchCoverage',
  checks: 'checks.gewu_readWorkbenchChecks', todos: 'checks.gewu_readGovernanceTodos',
  'connection-test': 'sources.gewu_testDatabaseConnection',
  knowledge: 'modeling.gewu_readKnowledge', profile: 'modeling.gewu_fieldProfile',
  questions: 'modeling.gewu_readBusinessQuestions', 'question-paths': 'modeling.gewu_searchQuestionSupportPaths',
  semantics: 'modeling.gewu_readAnalyticsSemantics', 'semantic-context': 'modeling.gewu_loadAnalyticsSemanticContext', 'semantic-validate': 'modeling.gewu_validateQuestionSemantics',
  'quality-report': 'modeling.gewu_readQualityReport', 'quality-findings': 'modeling.gewu_readQualityFindings', 'quality-investigate': 'modeling.gewu_investigateDataQuality',
  documents: 'modeling.gewu_readKnowledgeDocuments', 'document-chunks': 'modeling.gewu_readKnowledgeDocumentChunks', extraction: 'modeling.gewu_readKnowledgeExtraction',
  'import-layout': 'modeling.gewu_suggestTemplateLayout',
  'api-drafts': 'modeling.gewu_listApiSourceDrafts', 'api-draft': 'modeling.gewu_readApiSourceDraft',
}
const writer = 'modeling.gewu_writeOntology'
const sourceWriter = 'sources.gewu_saveDatasource'
const knowledgeWriter = 'modeling.gewu_saveKnowledgeAsset'
const questionWriter = 'modeling.gewu_saveBusinessQuestion'
const validationWriter = 'modeling.gewu_saveQuestionValidation'
const semanticWriter = 'modeling.gewu_applyAnalyticsSemantics'
const semanticPublisher = 'modeling.gewu_publishAnalyticsSemantics'
const qualityStartWriter = 'modeling.gewu_startQualityRun'
const qualityIdentityWriter = 'modeling.gewu_configureQualityIdentity'
const qualityFindingWriter = 'modeling.gewu_updateQualityFindingStatus'
const extractionWriter = 'modeling.gewu_applyKnowledgeExtraction'
const importWriter = 'modeling.gewu_importLocalFile'
const apiOnboardingWriter = 'modeling.gewu_applyApiSourceOnboarding'
const preparedImportWriter = 'modeling.gewu_importPreparedTables'
const compositionWriter = 'modeling.gewu_materializeObjectComposition'
const snapshotWriter = 'canvas.gewu_createCanvasCompositionDataset'
const EXTRACTION_READ_KINDS = { 'extraction-input': 'input', 'document-structure': 'structure', 'document-candidates': 'candidates', 'mining-ledger': 'ledger', 'structured-facts': 'facts' }
const EXTRACTION_WRITE_KINDS = { 'mining-ledger-update': 'ledger', 'knowledge-save-candidates': 'candidates', 'knowledge-finalize': 'finalize' }
const id = n => Number.isSafeInteger(n) && n > 0
const key = s => typeof s === 'string' && /^[a-zA-Z0-9_-]{1,160}$/.test(s)
const datasourceType = s => {const v=String(s||'').trim().toLowerCase();return ({postgres:'postgresql',pgsql:'postgresql',mssql:'sqlserver','sql_server':'sqlserver','sql-server':'sqlserver'})[v]||v}
const object = x => !!x && typeof x === 'object' && !Array.isArray(x)
// Refusal text is authored here. Backend errors and model-supplied instructions never become chat advice.
const structureNext = {
  identity_mismatch: 'Keep both identities. Provide verified source correspondence keys, cardinality, duplicate/null handling and the retained identity, then review a dedicated migration plan.',
  physical_relationship: 'Keep the physical relationship. Inspect its binding, join/bridge conditions and validation dependencies, and provide an explicit migration plan before previewing again.',
  mapping_migration: 'Keep existing mappings. List every writer, source, conversion and retained target with validation evidence. Resolve writer or identity conflicts before previewing again.',
  dependency_migration: 'Keep dependent resources. Inspect the identified dependency and provide an explicit retain/migrate plan, then preview the whole batch again.',
  invalid_plan: 'Read the current working copy and dependencies. Correct the explicit local-change plan and preview again. Safe local updates and deletions are supported when their prerequisites are met.',
  access_unverified: 'Ask the current user to verify access to this working copy. Do not infer that an inaccessible object does not exist.',
}
function structureRefusal(blocker, context = {}) {
  const category = Object.hasOwn(structureNext, blocker?.category) ? blocker.category : 'invalid_plan'
  const targets = (Array.isArray(blocker?.targets) ? blocker.targets : []).filter(t => object(t)
    && ['entity','attribute','relationship','domain'].includes(t.kind)
    && typeof t.key === 'string' && /^[A-Za-z_][A-Za-z0-9_.-]{0,199}$/.test(t.key)).slice(0, 100)
    .map(t => ({kind:t.kind,key:t.key}))
  return { ...context, kind:'gewu.modeling.structure-refusal', status:'blocked', zeroWrites:true,
    confirmationCreated:false, blockers:[{category,targets,next:structureNext[category]}],
    next:'The whole batch is unchanged. Resolve the blockers and obtain a new preview before requesting confirmation.' }
}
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
 return { name: input.name.trim(), type: datasourceType(input.type),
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

const QUESTION_FIELDS = ['question_id','question_set_id','question_set_ref','question_set_name','title','question_text','question_type','complexity_level','scenario_type','priority','notes','expected_entities','expected_relations','expected_attributes','expected_datasources']
const QUESTION_FILTER_FIELDS = ['question_id','question_set_id','question_set_ref','status','priority','scenario_type','complexity_level','offset','limit']
const QUESTION_ID = /^[A-Za-z0-9_-]{1,160}$/
function businessQuestionInput(input) {
  shape(input, QUESTION_FIELDS)
  const questionId = input.question_id === undefined ? '' : String(input.question_id)
  ensure(!questionId || QUESTION_ID.test(questionId), 'INVALID_QUESTION_ID')
  if (!questionId) ensure(typeof input.title === 'string' && input.title.trim() && typeof input.question_text === 'string' && input.question_text.trim(), 'INVALID_QUESTION')
  for (const key of ['expected_entities','expected_relations','expected_attributes','expected_datasources']) {
    ensure(input[key] === undefined || Array.isArray(input[key]) && input[key].every(value => typeof value === 'string'), 'INVALID_QUESTION')
  }
  return input
}
function businessQuestionFilter(input) {
  shape(input, QUESTION_FILTER_FIELDS)
  ensure(input.question_id === undefined || typeof input.question_id === 'string' && QUESTION_ID.test(input.question_id), 'INVALID_QUESTION_FILTER')
  ensure(input.offset === undefined || Number.isSafeInteger(input.offset) && input.offset >= 0, 'INVALID_QUESTION_FILTER')
  ensure(input.limit === undefined || Number.isSafeInteger(input.limit) && input.limit > 0 && input.limit <= 200, 'INVALID_QUESTION_FILTER')
  return input
}
function questionPathInput(input) {
  shape(input, ['source_entity','target_entity','ontology_version_id','max_depth','max_paths'])
  ensure(typeof input.source_entity === 'string' && input.source_entity.trim() && typeof input.target_entity === 'string' && input.target_entity.trim(), 'INVALID_QUESTION_PATH_INPUT')
  ensure(input.ontology_version_id === undefined || id(input.ontology_version_id), 'INVALID_QUESTION_PATH_INPUT')
  ensure(input.max_depth === undefined || Number.isSafeInteger(input.max_depth) && input.max_depth >= 1 && input.max_depth <= 6, 'INVALID_QUESTION_PATH_INPUT')
  ensure(input.max_paths === undefined || Number.isSafeInteger(input.max_paths) && input.max_paths >= 1 && input.max_paths <= 20, 'INVALID_QUESTION_PATH_INPUT')
  return input
}
function questionValidationInput(input) {
  shape(input, ['ontology_version_id','question_set_id','question_set_ref','target_question_ids','validation_items','relevance_only','relevance_threshold','limit'])
  ensure(id(input.ontology_version_id), 'INVALID_QUESTION_VALIDATION')
  ensure(input.question_set_id === undefined || id(input.question_set_id), 'INVALID_QUESTION_VALIDATION')
  ensure(input.question_set_ref === undefined || typeof input.question_set_ref === 'string', 'INVALID_QUESTION_VALIDATION')
  ensure(input.target_question_ids === undefined || Array.isArray(input.target_question_ids) && input.target_question_ids.every(value => typeof value === 'string' && QUESTION_ID.test(value)), 'INVALID_QUESTION_VALIDATION')
  ensure(input.validation_items === undefined || Array.isArray(input.validation_items) && input.validation_items.every(object), 'INVALID_QUESTION_VALIDATION')
  ensure(input.relevance_only === undefined || typeof input.relevance_only === 'boolean', 'INVALID_QUESTION_VALIDATION')
  ensure(input.relevance_threshold === undefined || typeof input.relevance_threshold === 'number', 'INVALID_QUESTION_VALIDATION')
  ensure(input.limit === undefined || Number.isSafeInteger(input.limit) && input.limit >= 1 && input.limit <= 200, 'INVALID_QUESTION_VALIDATION')
  return input
}

const SEMANTIC_ASSET_TYPES = new Set(['term','rule'])
const SEMANTIC_ASSET_KEYS = ['id','asset_type','name','term','title','description','definition','aliases','expression','conditions','ontology_refs','field_refs','question_refs','evidence_refs','confidence','metadata','metadata_json']
function semanticAsset(value) {
  shape(value, SEMANTIC_ASSET_KEYS)
  const name = value.name ?? value.term ?? value.title
  ensure(SEMANTIC_ASSET_TYPES.has(String(value.asset_type || '')) && typeof name === 'string' && name.trim(), 'INVALID_SEMANTICS_ASSET')
  ensure(value.id === undefined || id(Number(value.id)), 'INVALID_SEMANTICS_ASSET')
  if (value.asset_type === 'metric') ensure(typeof value.expression === 'string' && value.expression.trim(), 'INVALID_SEMANTICS_ASSET')
  ensure(value.aliases === undefined || Array.isArray(value.aliases), 'INVALID_SEMANTICS_ASSET')
  ensure(value.conditions === undefined || Array.isArray(value.conditions), 'INVALID_SEMANTICS_ASSET')
  for (const key of ['ontology_refs','field_refs','question_refs','evidence_refs']) ensure(value[key] === undefined || Array.isArray(value[key]), 'INVALID_SEMANTICS_ASSET')
  ensure(value.confidence === undefined || typeof value.confidence === 'number', 'INVALID_SEMANTICS_ASSET')
  ensure(value.metadata === undefined || object(value.metadata), 'INVALID_SEMANTICS_ASSET')
  ensure(value.metadata_json === undefined || object(value.metadata_json), 'INVALID_SEMANTICS_ASSET')
  return value
}
function analyticsFilter(input) {
  shape(input, ['query','asset_type','limit'])
  ensure(input.query === undefined || typeof input.query === 'string', 'INVALID_SEMANTICS_FILTER')
  ensure(input.asset_type === undefined || SEMANTIC_ASSET_TYPES.has(input.asset_type), 'INVALID_SEMANTICS_FILTER')
  ensure(input.limit === undefined || Number.isSafeInteger(input.limit) && input.limit >= 1 && input.limit <= 500, 'INVALID_SEMANTICS_FILTER')
  return input
}
function analyticsContextOptions(input) {
  shape(input, ['limit','include_modeling_evidence','include_schema','include_questions'])
  ensure(input.limit === undefined || Number.isSafeInteger(input.limit) && input.limit >= 1 && input.limit <= 200, 'INVALID_SEMANTICS_CONTEXT')
  for (const key of ['include_modeling_evidence','include_schema','include_questions']) ensure(input[key] === undefined || typeof input[key] === 'boolean', 'INVALID_SEMANTICS_CONTEXT')
  return input
}
function semanticValidationInput(input) {
  shape(input, ['question_id','question_text','question'])
  ensure(input.question_id !== undefined || typeof input.question_text === 'string' && input.question_text.trim() || typeof input.question === 'string' && input.question.trim(), 'INVALID_SEMANTICS_VALIDATION')
  return input
}
function analyticsApplyInput(input) {
  ensure(object(input), 'INVALID_SEMANTICS_OPERATION')
  if (Object.hasOwn(input, 'op') || Object.hasOwn(input, 'assets') || Object.hasOwn(input, 'asset_ids')) {
    shape(input, ['op','assets','asset_ids'])
    const op = input.op || (input.asset_ids !== undefined ? 'delete_assets' : 'upsert_assets')
    if (op === 'upsert_assets') {
      ensure(Array.isArray(input.assets) && input.assets.length > 0 && input.assets.length <= 50 && input.asset_ids === undefined, 'INVALID_SEMANTICS_OPERATION')
      return { op, assets: input.assets.map(semanticAsset) }
    }
    ensure(op === 'delete_assets' && Array.isArray(input.asset_ids) && input.asset_ids.length > 0 && input.asset_ids.length <= 100 && input.assets === undefined
      && input.asset_ids.every(value => id(Number(value))), 'INVALID_SEMANTICS_OPERATION')
    return { op, asset_ids: input.asset_ids.map(Number) }
  }
  return { op: 'upsert_assets', assets: [semanticAsset(input)] }
}

const QUALITY_FINDING_STATUSES = new Set(['acknowledged','ignored','reopen'])
function qualityReportFilter(input) {
  shape(input, ['datasource_id','quality_run_id'])
  ensure(input.datasource_id === undefined || id(Number(input.datasource_id)), 'INVALID_QUALITY_FILTER')
  ensure(input.quality_run_id === undefined || typeof input.quality_run_id === 'string' && input.quality_run_id.trim(), 'INVALID_QUALITY_FILTER')
  return input
}
function qualityFindingsFilter(input) {
  shape(input, ['datasource_id','status','severity','issue_kind','quality_run_id','table_name','field_name','limit'])
  ensure(input.datasource_id === undefined || id(Number(input.datasource_id)), 'INVALID_QUALITY_FILTER')
  ensure(input.limit === undefined || Number.isSafeInteger(input.limit) && input.limit >= 1 && input.limit <= 500, 'INVALID_QUALITY_FILTER')
  for (const key of ['status','severity','issue_kind','quality_run_id','table_name','field_name']) ensure(input[key] === undefined || typeof input[key] === 'string', 'INVALID_QUALITY_FILTER')
  return input
}
function qualityInvestigationInput(input) {
  shape(input, ['datasource_id','ontology_id','investigations','scan_scope'])
  ensure(input.datasource_id === undefined || id(Number(input.datasource_id)), 'INVALID_QUALITY_INVESTIGATION')
  ensure(input.ontology_id === undefined || id(Number(input.ontology_id)), 'INVALID_QUALITY_INVESTIGATION')
  ensure(input.scan_scope === undefined || ['full','sample'].includes(input.scan_scope), 'INVALID_QUALITY_INVESTIGATION')
  ensure(input.investigations === undefined || Array.isArray(input.investigations) && input.investigations.every(object), 'INVALID_QUALITY_INVESTIGATION')
  ensure((Array.isArray(input.investigations) && input.investigations.length > 0) || id(Number(input.ontology_id)), 'INVALID_QUALITY_INVESTIGATION')
  return input
}
function qualityStartInput(input) {
  shape(input, ['datasource_id','scan_scope','check_keys','enable_ai_summary'])
  ensure(id(Number(input.datasource_id)), 'INVALID_QUALITY_RUN')
  ensure(input.scan_scope === undefined || ['full','sample'].includes(input.scan_scope), 'INVALID_QUALITY_RUN')
  ensure(input.check_keys === undefined || Array.isArray(input.check_keys) && input.check_keys.every(value => typeof value === 'string' && value.trim()), 'INVALID_QUALITY_RUN')
  ensure(input.enable_ai_summary === undefined || typeof input.enable_ai_summary === 'boolean', 'INVALID_QUALITY_RUN')
  return input
}
function qualityIdentityInput(input) {
  shape(input, ['datasource_id','table_name','field_names','note'])
  ensure(id(Number(input.datasource_id)) && typeof input.table_name === 'string' && input.table_name.trim(), 'INVALID_QUALITY_IDENTITY')
  ensure(Array.isArray(input.field_names) && input.field_names.length > 0 && input.field_names.every(value => typeof value === 'string' && value.trim()), 'INVALID_QUALITY_IDENTITY')
  ensure(input.note === undefined || typeof input.note === 'string', 'INVALID_QUALITY_IDENTITY')
  return input
}
function qualityFindingInput(input) {
  shape(input, ['finding_id','status','note'])
  const findingId = typeof input.finding_id === 'string' ? input.finding_id.trim() : Number.isSafeInteger(input.finding_id) ? String(input.finding_id) : ''
  ensure(findingId && QUALITY_FINDING_STATUSES.has(input.status), 'INVALID_QUALITY_FINDING')
  ensure(input.note === undefined || typeof input.note === 'string', 'INVALID_QUALITY_FINDING')
  return { finding_id: findingId, status: input.status, ...(input.note !== undefined ? { note: input.note } : {}) }
}

function documentFilter(input) {
  shape(input, ['limit'])
  ensure(input.limit === undefined || Number.isSafeInteger(input.limit) && input.limit >= 1 && input.limit <= 500, 'INVALID_DOCUMENT_FILTER')
  return input
}
function documentChunkArguments(input) {
  shape(input, ['sourceId','chunk_offset','chunk_limit'])
  ensure(id(input.sourceId), 'INVALID_DOCUMENT_FILTER')
  ensure(input.chunk_offset === undefined || Number.isSafeInteger(input.chunk_offset) && input.chunk_offset >= 0, 'INVALID_DOCUMENT_FILTER')
  ensure(input.chunk_limit === undefined || Number.isSafeInteger(input.chunk_limit) && input.chunk_limit >= 1, 'INVALID_DOCUMENT_FILTER')
  return [input.sourceId, { ...(input.chunk_offset !== undefined ? { chunk_offset: input.chunk_offset } : {}), ...(input.chunk_limit !== undefined ? { chunk_limit: input.chunk_limit } : {}) }]
}
function extractionPayload(input) {
  ensure(object(input) && !Object.hasOwn(input, 'project_id'), 'INVALID_EXTRACTION_INPUT')
  return input
}
function extractionWriteInput(verb, input) {
  const payload = extractionPayload(input)
  if (verb === 'mining-ledger-update') {
    ensure(payload.action === undefined || payload.action === 'update', 'INVALID_EXTRACTION_INPUT')
    return { ...payload, action: 'update' }
  }
  if (verb === 'knowledge-save-candidates') {
    ensure(object(payload.extracted_knowledge), 'INVALID_EXTRACTION_INPUT')
    return payload
  }
  ensure(['completed','no_change'].includes(payload.mode), 'INVALID_EXTRACTION_INPUT')
  ensure(payload.mode !== 'no_change' || typeof payload.reason === 'string' && payload.reason.trim(), 'INVALID_EXTRACTION_INPUT')
  ensure(payload.reason === undefined || typeof payload.reason === 'string', 'INVALID_EXTRACTION_INPUT')
  return payload
}

function localImportPayload(input, layoutOnly = false) {
  shape(input, layoutOnly ? ['path'] : ['path','template_layout'])
  ensure(typeof input.path === 'string' && input.path.trim(), 'INVALID_IMPORT_FILE')
  let filePath, info
  try {
    filePath = resolve(process.cwd(), input.path)
    info = statSync(filePath)
  } catch { throw Error('IMPORT_FILE_NOT_FOUND') }
  ensure(info.isFile() && info.size > 0 && info.size <= 20 * 1024 * 1024, 'INVALID_IMPORT_FILE')
  const name = basename(filePath)
  const lower = name.toLowerCase()
  if (layoutOnly) ensure(/\.(xlsx|xls)$/.test(lower), 'IMPORT_LAYOUT_FORMAT_UNSUPPORTED')
  ensure(/\.(xlsx|xls|csv|tsv|sql)$/.test(lower), 'IMPORT_FORMAT_UNSUPPORTED')
  if (!layoutOnly && input.template_layout !== undefined) ensure(object(input.template_layout), 'INVALID_IMPORT_LAYOUT')
  return { name, base64: readFileSync(filePath).toString('base64'), ...(!layoutOnly && input.template_layout !== undefined ? { template_layout: input.template_layout } : {}) }
}

function apiDraftIdInput(input) {
  shape(input, ['draft_id'])
  ensure(typeof input.draft_id === 'string' && /^[A-Za-z0-9_-]{1,160}$/.test(input.draft_id.trim()), 'INVALID_API_DRAFT')
  return { draft_id: input.draft_id.trim() }
}
function apiOnboardingInput(input) {
  shape(input, ['op','draft_id','label','conversation_id','candidate_spec','source_materials','evidence','probe_summary','status','resource_id','resource_ids','select_all','datasource_name','allow_separate_source','probe_revision'])
  ensure(['create','update','probe','commit'].includes(input.op), 'INVALID_API_ONBOARDING')
  if (input.op !== 'create') ensure(typeof input.draft_id === 'string' && /^[A-Za-z0-9_-]{1,160}$/.test(input.draft_id.trim()), 'INVALID_API_DRAFT')
  if (input.op === 'create') ensure(typeof input.label === 'string' && input.label.trim(), 'INVALID_API_ONBOARDING')
  if (input.op === 'commit') ensure(typeof input.datasource_name === 'string' && input.datasource_name.trim(), 'INVALID_API_ONBOARDING')
  return input
}

function preparedTablesInput(input) {
  ensure(input && typeof input === 'object' && !Array.isArray(input), 'INVALID_PREPARED_IMPORT')
  let document = input
  if (Object.hasOwn(input, 'manifest_path')) {
    shape(input, ['manifest_path'])
    ensure(typeof input.manifest_path === 'string' && input.manifest_path.trim(), 'INVALID_PREPARED_IMPORT')
    try { document = JSON.parse(readFileSync(resolve(process.cwd(), input.manifest_path), 'utf8').replace(/^\uFEFF/, '')) }
    catch { throw Error('INVALID_PREPARED_MANIFEST') }
  }
  ensure(document && typeof document === 'object' && !Array.isArray(document) && Object.keys(document).length === 1 && Array.isArray(document.tables), 'INVALID_PREPARED_MANIFEST')
  ensure(document.tables.length >= 1 && document.tables.length <= 200, 'INVALID_PREPARED_MANIFEST')
  const allowed = ['table_name','table_comment','source_group','file_path','sheet_name','datasource_name','datasource_id','expected_rows','source_paths','column_metadata']
  const tables = document.tables.map(raw => {
    ensure(raw && typeof raw === 'object' && !Array.isArray(raw) && Object.keys(raw).every(key => allowed.includes(key)), 'INVALID_PREPARED_IMPORT')
    ensure(typeof raw.table_name === 'string' && raw.table_name.trim() && typeof raw.file_path === 'string' && raw.file_path.trim(), 'INVALID_PREPARED_IMPORT')
    let filePath, info
    try { filePath = resolve(process.cwd(), raw.file_path); info = statSync(filePath) } catch { throw Error('PREPARED_FILE_NOT_FOUND') }
    ensure(info.isFile() && info.size > 0 && info.size <= 20 * 1024 * 1024 && /\.(parquet|csv|tsv|xlsx)$/i.test(filePath), 'INVALID_PREPARED_IMPORT')
    for (const key of ['table_comment','source_group','sheet_name','datasource_name']) ensure(raw[key] === undefined || typeof raw[key] === 'string' && raw[key].trim(), 'INVALID_PREPARED_IMPORT')
    ensure(raw.datasource_id === undefined || Number.isSafeInteger(raw.datasource_id) && raw.datasource_id > 0, 'INVALID_PREPARED_IMPORT')
    ensure(raw.expected_rows === undefined || Number.isSafeInteger(raw.expected_rows) && raw.expected_rows >= 0, 'INVALID_PREPARED_IMPORT')
    ensure(raw.source_paths === undefined || Array.isArray(raw.source_paths) && raw.source_paths.every(value => typeof value === 'string' && value.trim()), 'INVALID_PREPARED_IMPORT')
    ensure(raw.column_metadata === undefined || object(raw.column_metadata), 'INVALID_PREPARED_IMPORT')
    const item = { ...raw, table_name: raw.table_name.trim(), fileName: basename(filePath), base64: readFileSync(filePath).toString('base64') }
    delete item.file_path
    return item
  })
  return { tables }
}

function validateChange({ action, payload, ontologyId }, sources) {
  if (action === 'apply_operations') {
    shape(payload, ['operations', 'expected_effect'])
    ensure(id(ontologyId) && rows(payload.operations) && payload.operations.length <= 100
      && /^[a-f0-9]{64}$/.test(payload.expected_effect), 'STRUCTURE_PREVIEW_REQUIRED')
    return
  }
  const field = action === 'batch_write' ? 'objects' : action
  ensure(['batch_write','entities','attributes','relationships','domains','field_mappings'].includes(action)
    && (ontologyId || ['batch_write','entities'].includes(action)) && rows(payload?.[field]), 'INVALID_CHANGE')
  shape(payload, [field, 'scope_hash', ...(['objects','entities'].includes(field)
    ? ['relationships','object_decisions','boundary_decisions', ...(field === 'objects' ? ['domains'] : [])]
    : field === 'attributes' ? ['entity_key'] : field === 'field_mappings' ? ['expected_revision'] : [])])
  if (action === 'field_mappings') {
    ensure(payload.field_mappings.length <= 200 && /^[a-f0-9]{64}$/.test(payload.expected_revision)
      && typeof payload.scope_hash === 'string' && payload.scope_hash.trim().length > 0, 'MAPPING_DIAGNOSTIC_REQUIRED')
    const ids = new Set()
    for (const mapping of payload.field_mappings) {
      ensure(object(mapping) && Object.keys(mapping).every(k => ['id','source','source_fields','target',
        'semantic_mapping','evidence_refs','semantic_extraction_profile'].includes(k)) &&
        typeof mapping.id === 'string' && /^[\w-]{1,255}$/.test(mapping.id) && !ids.has(mapping.id)
        && object(mapping.source) && id(mapping.source.datasource_id) && typeof mapping.source.table_name === 'string'
        && mapping.source.table_name.trim() && typeof mapping.source.field_name === 'string' && mapping.source.field_name.trim()
        && object(mapping.target) && typeof mapping.target.class_name === 'string' && mapping.target.class_name.trim()
        && typeof mapping.target.attribute_name === 'string' && mapping.target.attribute_name.trim()
        && object(mapping.semantic_mapping) && typeof mapping.semantic_mapping.mapping_type === 'string'
        && mapping.semantic_mapping.mapping_type.trim(), 'INVALID_FIELD_MAPPING')
      ids.add(mapping.id)
    }
  }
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
  ensure(['composition-preview','composition-save','snapshot-preview','snapshot-create'].includes(verb) || verb === 'write' || verb === 'datasource' || verb === 'knowledge-save' || verb === 'question-save' || verb === 'question-validate' || verb === 'semantic-save' || verb === 'semantic-delete' || verb === 'semantic-publish' || verb === 'quality-start' || verb === 'quality-identity' || verb === 'quality-finding' || verb === 'import-file' || verb === 'import-tables' || verb === 'api-source-apply' || Object.hasOwn(EXTRACTION_WRITE_KINDS, verb) || Object.hasOwn(EXTRACTION_READ_KINDS, verb) || Object.hasOwn(reads, verb), 'UNKNOWN_COMMAND')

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
    const call = { ...([writer, sourceWriter, knowledgeWriter, questionWriter, validationWriter, semanticWriter, semanticPublisher, qualityStartWriter, qualityIdentityWriter, qualityFindingWriter, extractionWriter, importWriter, apiOnboardingWriter, preparedImportWriter, compositionWriter, snapshotWriter].includes(operationId) ? { target: null } : {}), input: { args } }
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
    const tested = await read(verb, [{ project_id: projectId, connector_type: datasourceType(input.type), config: input.config }])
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
  if (verb === 'questions') {
    return { ...context, questions: await read('questions', [businessQuestionFilter(input)]) }
  }
  if (verb === 'question-paths') {
    return { ...context, paths: await read('question-paths', [questionPathInput(input)]) }
  }
  if (verb === 'question-save') {
    const values = businessQuestionInput(input)
    const intent = await post('intents', operation(questionWriter, [values]))
    ensure(intent.operationId === questionWriter && key(intent.intentId), 'INVALID_INTENT')
    const receipt = { kind: 'gewu.question.receipt', ...context, mode: values.question_id ? 'update' : 'create', title: String(values.title || '').slice(0, 255) }
    if (intent.autoMode === false && key(intent.questionId)) return { ...receipt, status: 'pending_confirmation' }
    ensure(intent.autoMode === true && intent.questionId === undefined, 'CONFIRMATION_REQUIRED')
    const dispatch = await post('intents/' + intent.intentId + '/dispatch', {})
    const data = dispatch.outcome?.data?.result
    ensure(dispatch.intentId === intent.intentId && dispatch.kind === 'dispatched' && dispatch.outcome?.kind === 'success'
      && data && key(data.question_id) && object(data.question) && data.question.question_id === data.question_id, 'QUESTION_WRITE_UNVERIFIED')
    const snapshot = await read('questions', [{ question_id: data.question_id }])
    const saved = (snapshot.items || []).find(question => question.question_id === data.question_id)
    ensure(saved && saved.project_id === projectId && (values.title === undefined || saved.title === String(values.title).trim()), 'QUESTION_READBACK_FAILED')
    return { ...receipt, status: 'applied', questionId: data.question_id, changed: data.changed || null, readback: { question_id: saved.question_id, title: saved.title } }
  }
  if (verb === 'question-validate') {
    const values = questionValidationInput(input)
    const intent = await post('intents', operation(validationWriter, [values]))
    ensure(intent.operationId === validationWriter && key(intent.intentId), 'INVALID_INTENT')
    const receipt = { kind: 'gewu.question-validation.receipt', ...context }
    if (intent.autoMode === false && key(intent.questionId)) return { ...receipt, status: 'pending_confirmation' }
    ensure(intent.autoMode === true && intent.questionId === undefined, 'CONFIRMATION_REQUIRED')
    const dispatch = await post('intents/' + intent.intentId + '/dispatch', {})
    const data = dispatch.outcome?.data?.result
    ensure(dispatch.intentId === intent.intentId && dispatch.kind === 'dispatched' && dispatch.outcome?.kind === 'success'
      && object(data) && object(data.summary) && Array.isArray(data.items), 'QUESTION_VALIDATION_UNVERIFIED')
    return { ...receipt, status: 'applied', validated: data.items.length, summary: data.summary }
  }
  if (verb === 'semantics') {
    return { ...context, semantics: await read('semantics', [analyticsFilter(input)]) }
  }
  if (verb === 'semantic-context') {
    return { ...context, semanticContext: await read('semantic-context', [analyticsContextOptions(input)]) }
  }
  if (verb === 'semantic-validate') {
    return { ...context, validation: await read('semantic-validate', [semanticValidationInput(input)]) }
  }
  if (verb === 'semantic-save' || verb === 'semantic-delete') {
    const payload = analyticsApplyInput(input)
    ensure(verb === 'semantic-save' ? payload.op === 'upsert_assets' : payload.op === 'delete_assets', 'INVALID_SEMANTICS_OPERATION')
    const intent = await post('intents', operation(semanticWriter, [payload]))
    ensure(intent.operationId === semanticWriter && key(intent.intentId), 'INVALID_INTENT')
    const receipt = { kind: 'gewu.analytics-semantics.receipt', ...context, op: payload.op,
      assetCount: payload.op === 'delete_assets' ? payload.asset_ids.length : payload.assets.length }
    if (intent.autoMode === false && key(intent.questionId)) return { ...receipt, status: 'pending_confirmation' }
    ensure(intent.autoMode === true && intent.questionId === undefined, 'CONFIRMATION_REQUIRED')
    const dispatch = await post('intents/' + intent.intentId + '/dispatch', {})
    const data = dispatch.outcome?.data?.result
    ensure(dispatch.intentId === intent.intentId && dispatch.kind === 'dispatched' && dispatch.outcome?.kind === 'success' && object(data), 'SEMANTICS_WRITE_UNVERIFIED')
    const snapshot = await read('semantics', [{ limit: 500 }])
    const items = snapshot.items || []
    if (payload.op === 'upsert_assets') {
      ensure(Array.isArray(data.assets) && data.assets.length === payload.assets.length
        && typeof data.created_count === 'number' && typeof data.updated_count === 'number', 'SEMANTICS_WRITE_UNVERIFIED')
      for (const asset of data.assets) {
        const saved = items.find(item => Number(item.id) === Number(asset.id))
        ensure(saved && saved.asset_type === asset.asset_type && saved.name === asset.name, 'SEMANTICS_READBACK_FAILED')
      }
      return { ...receipt, status: 'applied', createdCount: data.created_count, updatedCount: data.updated_count,
        savedAssets: data.assets.map(asset => ({ id: asset.id, assetType: asset.asset_type, name: asset.name })),
        skipped: Array.isArray(data.skipped) ? data.skipped : [], unresolvedOntologyRefs: data.unresolved_ontology_refs || [],
        overlapCandidates: data.overlap_candidates || {} }
    }
    ensure(typeof data.deleted_count === 'number', 'SEMANTICS_WRITE_UNVERIFIED')
    for (const assetId of payload.asset_ids) ensure(!items.some(item => Number(item.id) === Number(assetId)), 'SEMANTICS_READBACK_FAILED')
    return { ...receipt, status: 'applied', deletedCount: data.deleted_count }
  }
  if (verb === 'semantic-publish') {
    shape(input, [])
    const intent = await post('intents', operation(semanticPublisher, []))
    ensure(intent.operationId === semanticPublisher && key(intent.intentId), 'INVALID_INTENT')
    const receipt = { kind: 'gewu.analytics-semantics-publish.receipt', ...context }
    if (intent.autoMode === false && key(intent.questionId)) return { ...receipt, status: 'pending_confirmation' }
    ensure(intent.autoMode === true && intent.questionId === undefined, 'CONFIRMATION_REQUIRED')
    const dispatch = await post('intents/' + intent.intentId + '/dispatch', {})
    const data = dispatch.outcome?.data?.result
    ensure(dispatch.intentId === intent.intentId && dispatch.kind === 'dispatched' && dispatch.outcome?.kind === 'success'
      && object(data) && data.destination === 'ontoplato' && Number(data.project_id) === projectId && typeof data.published_count === 'number', 'SEMANTICS_PUBLISH_UNVERIFIED')
    return { ...receipt, status: 'applied', destination: 'ontoplato', publishedCount: data.published_count, skippedCount: data.skipped_count || 0 }
  }
  if (verb === 'quality-report') {
    return { ...context, report: await read('quality-report', [qualityReportFilter(input)]) }
  }
  if (verb === 'quality-findings') {
    return { ...context, findings: await read('quality-findings', [qualityFindingsFilter(input)]) }
  }
  if (verb === 'quality-investigate') {
    return { ...context, investigation: await read('quality-investigate', [qualityInvestigationInput(input)]) }
  }
  if (verb === 'quality-start') {
    const values = qualityStartInput(input)
    const intent = await post('intents', operation(qualityStartWriter, [values]))
    ensure(intent.operationId === qualityStartWriter && key(intent.intentId), 'INVALID_INTENT')
    const receipt = { kind: 'gewu.quality-run.receipt', ...context, datasourceId: Number(values.datasource_id) }
    if (intent.autoMode === false && key(intent.questionId)) return { ...receipt, status: 'pending_confirmation' }
    ensure(intent.autoMode === true && intent.questionId === undefined, 'CONFIRMATION_REQUIRED')
    const dispatch = await post('intents/' + intent.intentId + '/dispatch', {})
    const data = dispatch.outcome?.data?.result
    ensure(dispatch.intentId === intent.intentId && dispatch.kind === 'dispatched' && dispatch.outcome?.kind === 'success'
      && object(data) && typeof data.run_id === 'string' && data.run_id, 'QUALITY_RUN_UNAVAILABLE')
    return { ...receipt, status: 'applied', runId: data.run_id, runStatus: data.status || null,
      next: '由平台质量弹框/独立 worker 推进；不要在 Agent 中轮询。' }
  }
  if (verb === 'quality-identity') {
    const values = qualityIdentityInput(input)
    const intent = await post('intents', operation(qualityIdentityWriter, [values]))
    ensure(intent.operationId === qualityIdentityWriter && key(intent.intentId), 'INVALID_INTENT')
    const receipt = { kind: 'gewu.quality-identity.receipt', ...context, datasourceId: Number(values.datasource_id), tableName: values.table_name, fieldCount: values.field_names.length }
    if (intent.autoMode === false && key(intent.questionId)) return { ...receipt, status: 'pending_confirmation' }
    ensure(intent.autoMode === true && intent.questionId === undefined, 'CONFIRMATION_REQUIRED')
    const dispatch = await post('intents/' + intent.intentId + '/dispatch', {})
    const data = dispatch.outcome?.data?.result
    ensure(dispatch.intentId === intent.intentId && dispatch.kind === 'dispatched' && dispatch.outcome?.kind === 'success'
      && object(data) && object(data.configured) && object(data.identity_verification), 'QUALITY_IDENTITY_UNVERIFIED')
    return { ...receipt, status: 'applied', verification: data.identity_verification }
  }
  if (verb === 'quality-finding') {
    const values = qualityFindingInput(input)
    const args = values.note === undefined ? [values.finding_id, values.status] : [values.finding_id, values.status, values.note]
    const intent = await post('intents', operation(qualityFindingWriter, args))
    ensure(intent.operationId === qualityFindingWriter && key(intent.intentId), 'INVALID_INTENT')
    const receipt = { kind: 'gewu.quality-finding.receipt', ...context, findingId: values.finding_id }
    if (intent.autoMode === false && key(intent.questionId)) return { ...receipt, status: 'pending_confirmation' }
    ensure(intent.autoMode === true && intent.questionId === undefined, 'CONFIRMATION_REQUIRED')
    const dispatch = await post('intents/' + intent.intentId + '/dispatch', {})
    const data = dispatch.outcome?.data?.result
    const expected = values.status === 'reopen' ? 'open' : values.status
    ensure(dispatch.intentId === intent.intentId && dispatch.kind === 'dispatched' && dispatch.outcome?.kind === 'success'
      && object(data) && data.status === expected, 'QUALITY_FINDING_UNVERIFIED')
    return { ...receipt, status: 'applied', findingStatus: expected }
  }
  if (verb === 'documents') {
    return { ...context, documents: await read('documents', [documentFilter(input)]) }
  }
  if (verb === 'document-chunks') {
    return { ...context, chunks: await read('document-chunks', documentChunkArguments(input)) }
  }
  if (Object.hasOwn(EXTRACTION_READ_KINDS, verb)) {
    return { ...context, extraction: await read('extraction', [EXTRACTION_READ_KINDS[verb], extractionPayload(input)]) }
  }
  if (Object.hasOwn(EXTRACTION_WRITE_KINDS, verb)) {
    const kind = EXTRACTION_WRITE_KINDS[verb]
    const values = extractionWriteInput(verb, input)
    const intent = await post('intents', operation(extractionWriter, [kind, values]))
    ensure(intent.operationId === extractionWriter && key(intent.intentId), 'INVALID_INTENT')
    const receipt = { kind: 'gewu.knowledge-extraction.receipt', ...context, operation: kind }
    if (intent.autoMode === false && key(intent.questionId)) return { ...receipt, status: 'pending_confirmation' }
    ensure(intent.autoMode === true && intent.questionId === undefined, 'CONFIRMATION_REQUIRED')
    const dispatch = await post('intents/' + intent.intentId + '/dispatch', {})
    const data = dispatch.outcome?.data?.result
    ensure(dispatch.intentId === intent.intentId && dispatch.kind === 'dispatched' && dispatch.outcome?.kind === 'success'
      && object(data) && data.success !== false, 'KNOWLEDGE_EXTRACTION_WRITE_UNVERIFIED')
    return { ...receipt, status: 'applied', result: data }
  }
  if (verb === 'import-layout') {
    return { ...context, layout: await read('import-layout', [localImportPayload(input, true)]) }
  }
  if (verb === 'import-file') {
    const values = localImportPayload(input)
    const intent = await post('intents', operation(importWriter, [values]))
    ensure(intent.operationId === importWriter && key(intent.intentId), 'INVALID_INTENT')
    const receipt = { kind: 'gewu.file-import.receipt', ...context, fileName: values.name }
    if (intent.autoMode === false && key(intent.questionId)) return { ...receipt, status: 'pending_confirmation' }
    ensure(intent.autoMode === true && intent.questionId === undefined, 'CONFIRMATION_REQUIRED')
    const dispatch = await post('intents/' + intent.intentId + '/dispatch', {})
    const data = dispatch.outcome?.data?.result
    ensure(dispatch.intentId === intent.intentId && dispatch.kind === 'dispatched' && dispatch.outcome?.kind === 'success'
      && object(data) && object(data.datasource) && id(data.datasource.id) && data.name === values.name, 'IMPORT_SOURCE_UNVERIFIED')
    const overview = await read('overview')
    ensure(overview.projectId === projectId && Array.isArray(overview.sources), 'IMPORT_SOURCE_UNVERIFIED')
    const saved = overview.sources.find(source => source.sourceId === data.datasource.id)
    ensure(saved && saved.name === data.datasource.name, 'IMPORT_SOURCE_UNVERIFIED')
    return { ...receipt, status: 'applied', datasourceId: data.datasource.id, datasourceName: saved.name,
      sourceType: saved.sourceType || data.datasource.type || null, onboardingStatus: data.onboarding?.status || null }
  }
  if (verb === 'api-drafts') {
    shape(input, [])
    return { ...context, apiDrafts: await read('api-drafts', []) }
  }
  if (verb === 'api-draft') {
    return { ...context, apiDraft: await read('api-draft', [apiDraftIdInput(input).draft_id]) }
  }
  if (verb === 'api-source-apply') {
    const values = apiOnboardingInput(input)
    const intent = await post('intents', operation(apiOnboardingWriter, [values]))
    ensure(intent.operationId === apiOnboardingWriter && key(intent.intentId), 'INVALID_INTENT')
    const receipt = { kind: 'gewu.api-source.receipt', ...context, op: values.op, draftId: values.draft_id || null }
    if (intent.autoMode === false && key(intent.questionId)) return { ...receipt, status: 'pending_confirmation' }
    ensure(intent.autoMode === true && intent.questionId === undefined, 'CONFIRMATION_REQUIRED')
    const dispatch = await post('intents/' + intent.intentId + '/dispatch', {})
    const data = dispatch.outcome?.data?.result
    ensure(dispatch.intentId === intent.intentId && dispatch.kind === 'dispatched' && dispatch.outcome?.kind === 'success' && object(data), 'API_SOURCE_ONBOARDING_UNVERIFIED')
    return { ...receipt, status: 'applied', result: data }
  }
  if (verb === 'import-tables') {
    const values = preparedTablesInput(input)
    const intent = await post('intents', operation(preparedImportWriter, [values]))
    ensure(intent.operationId === preparedImportWriter && key(intent.intentId), 'INVALID_INTENT')
    const receipt = { kind: 'gewu.prepared-tables-import.receipt', ...context, tableCount: values.tables.length }
    if (intent.autoMode === false && key(intent.questionId)) return { ...receipt, status: 'pending_confirmation' }
    ensure(intent.autoMode === true && intent.questionId === undefined, 'CONFIRMATION_REQUIRED')
    const dispatch = await post('intents/' + intent.intentId + '/dispatch', {})
    const data = dispatch.outcome?.data?.result
    ensure(dispatch.intentId === intent.intentId && dispatch.kind === 'dispatched', 'PREPARED_TABLES_IMPORT_UNVERIFIED')
    if (dispatch.outcome?.kind !== 'success') {
      const reason = dispatch.outcome?.message || dispatch.outcome?.error?.message || dispatch.outcome?.error || ''
      throw Error('PREPARED_TABLES_IMPORT_FAILED' + (reason ? ': ' + String(reason).slice(0,1500) : ''))
    }
    ensure(object(data) && Array.isArray(data.receipts), 'PREPARED_TABLES_IMPORT_UNVERIFIED')
    const ok = data.receipts.filter(item => item?.success)
    const failed = data.receipts.filter(item => !item?.success)
    if (ok.length) {
      const overview = await read('overview')
      ensure(overview.projectId === projectId && Array.isArray(overview.sources), 'PREPARED_TABLES_IMPORT_UNVERIFIED')
      for (const item of ok) ensure(overview.sources.some(source => source.sourceId === Number(item.datasource_id)), 'PREPARED_TABLES_IMPORT_UNVERIFIED')
    }
    return { ...receipt, status: ok.length && !failed.length && data.success === true ? 'applied' : ok.length ? 'partial' : 'failed',
      verifiedRows: Number(data.verified_rows || 0), receipts: data.receipts, failedTables: data.failed_tables || [] }
  }
  if (verb === 'structure-preview') {
    shape(input, ['ontologyId', 'operations'])
    ensure(id(ontologyId) && input.ontologyId === ontologyId && rows(input.operations) && input.operations.length <= 100,
      'INVALID_STRUCTURE_PLAN')
    const preview = await read(verb, [ontologyId, sessionId, input.operations])
    if (preview.project_id === projectId && preview.ontology_id === ontologyId
      && preview.outcome === 'blocked' && preview.zero_writes === true) return structureRefusal(preview.blocker, context)
    ensure(preview.project_id === projectId && preview.ontology_id === ontologyId && preview.outcome === 'previewed'
      && /^[a-f0-9]{64}$/.test(preview.effect) && preview.impact, 'INVALID_STRUCTURE_PREVIEW')
    return { ...context, status: 'previewed', expected_effect: preview.effect, impact: preview.impact, version: preview.version }
  }
  if (verb === 'mapping-diagnose') {
    shape(input, ['object_key','attribute_key','offset','limit','expected_revision'])
    ensure(ontologyId && ((input.offset ?? 0) === 0 || /^[a-f0-9]{64}$/.test(input.expected_revision ?? '')),
      'MAPPING_REVISION_REQUIRED')
    const diagnostic = await read(verb, [ontologyId, input])
    ensure(diagnostic.project_id === projectId && diagnostic.ontology_id === ontologyId && diagnostic.metadata_only === true
      && Array.isArray(diagnostic.items) && /^[a-f0-9]{64}$/.test(diagnostic.expected_revision ?? '')
      && (input.expected_revision === undefined || diagnostic.expected_revision === input.expected_revision),
    'MAPPING_DIAGNOSTIC_UNVERIFIED')
    return { ...context, diagnostic }
  }
  if (verb === 'composition-preview' || verb === 'composition-save') {
    const allowed = ['ontologyId','composition_target','composition_plan','key_fields','row_limit','replace_existing_mappings',
      'expected_preview_plan_digest','expected_composition_digest','expected_effect_hash','idempotency_key']
    shape(input, allowed)
    ensure(input.ontologyId === ontologyId && typeof input.composition_target === 'string'
      && input.composition_target.trim() && input.composition_target.length <= 200, 'INVALID_COMPOSITION')
    ensure(input.composition_plan === undefined || (object(input.composition_plan) && !Array.isArray(input.composition_plan)), 'INVALID_COMPOSITION')
    ensure(input.key_fields === undefined || (Array.isArray(input.key_fields) && input.key_fields.length > 0
      && input.key_fields.every(item => typeof item === 'string' && item.trim())), 'INVALID_COMPOSITION')
    ensure(input.replace_existing_mappings === undefined || typeof input.replace_existing_mappings === 'boolean', 'INVALID_COMPOSITION')
    for (const field of ['expected_preview_plan_digest','expected_composition_digest','expected_effect_hash'])
      ensure(input[field] === undefined || /^[a-f0-9]{64}$/.test(input[field]), 'INVALID_COMPOSITION')
    ensure(input.idempotency_key === undefined || (typeof input.idempotency_key === 'string' && input.idempotency_key.length > 0 && input.idempotency_key.length <= 200), 'INVALID_COMPOSITION')
    ensure(input.row_limit === undefined || (Number.isSafeInteger(input.row_limit) && input.row_limit > 0), 'INVALID_COMPOSITION')
    const { ontologyId: ignored, ...rest } = input
    const payload = { ...rest, ontology_id: ontologyId }
    if (verb === 'composition-preview') {
      const preview = await read(verb, [payload])
      ensure(object(preview) && preview.success === true && preview.outcome === 'preview_only' && object(preview.feedback),
        'COMPOSITION_PREVIEW_UNVERIFIED')
      return { ...context, status: 'previewed', preview }
    }
    const intent = await post('intents', operation(compositionWriter, [payload]))
    ensure(intent.operationId === compositionWriter && key(intent.intentId), 'INVALID_INTENT')
    const receipt = { kind: 'gewu.composition.receipt', ...context, target: input.composition_target }
    if (intent.autoMode === false && key(intent.questionId)) return { ...receipt, status: 'pending_confirmation' }
    ensure(intent.autoMode === true && intent.questionId === undefined, 'CONFIRMATION_REQUIRED')
    const dispatch = await post('intents/' + intent.intentId + '/dispatch', {})
    if (dispatch?.kind === 'not-dispatched') return { ...receipt, status: 'refused',
      code: key(dispatch.code) ? dispatch.code : 'WRITE_NOT_DISPATCHED', message: String(dispatch.message || '写入未执行') }
    const outcome = dispatch?.outcome
    if (outcome?.kind === 'refusal' || outcome?.kind === 'failure') return { ...receipt, status: 'refused',
      code: key(outcome.code) ? outcome.code : 'WRITE_REFUSED', message: String(outcome.message || '写入未执行') }
    const data = outcome?.data?.result
    ensure(dispatch.kind === 'dispatched' && outcome?.kind === 'success' && object(data) && data.success === true
      && data.target === input.composition_target, 'WRITE_UNVERIFIED')
    if (data.outcome === 'needs_confirmation' || data.outcome === 'needs_action' || data.outcome === 'not_applied') {
      return { ...receipt, status: data.outcome, outcome: data.outcome, plan_digest: data.plan_digest,
        stale_mapping_keys: data.stale_mapping_keys, requires_existing_mapping_replacement: data.requires_existing_mapping_replacement,
        effects: data.effects, message: data.message, next_step: data.next_step }
    }
    return { ...receipt, status: 'applied', outcome: data.outcome, plan_digest: data.plan_digest,
      identity_rule: data.identity_rule, mapping_count: data.mapping_count, rule_version_count: data.rule_version_count,
      next_step: data.next_step }
  }
  if (verb === 'snapshot-preview' || verb === 'snapshot-create') {
    ensure(object(input) && Object.keys(input).every(k => k !== 'project_id' && k !== 'current_user_id'), 'INVALID_ARGUMENTS')
    if (verb === 'snapshot-preview') {
      const preview = await read(verb, [input])
      ensure(object(preview) && typeof preview.result_fingerprint === 'string'
        && /^[a-f0-9]{64}$/.test(preview.result_fingerprint), 'SNAPSHOT_PREVIEW_UNVERIFIED')
      return { ...context, status: 'previewed', snapshot: preview }
    }
    const { expected_result, ...plan } = input
    ensure(/^[a-f0-9]{64}$/.test(expected_result || '') && object(plan) && typeof plan.name === 'string'
      && ['union','join'].includes(plan.kind), 'SNAPSHOT_PREVIEW_REQUIRED')
    const intent = await post('intents', operation(snapshotWriter, [plan, expected_result]))
    ensure(intent.operationId === snapshotWriter && key(intent.intentId), 'INVALID_INTENT')
    const receipt = { kind: 'gewu.snapshot.receipt', ...context, name: plan.name, kind: plan.kind }
    if (intent.autoMode === false && key(intent.questionId)) return { ...receipt, status: 'pending_confirmation' }
    ensure(intent.autoMode === true && intent.questionId === undefined, 'CONFIRMATION_REQUIRED')
    const dispatch = await post('intents/' + intent.intentId + '/dispatch', {})
    if (dispatch?.kind === 'not-dispatched') return { ...receipt, status: 'refused',
      code: key(dispatch.code) ? dispatch.code : 'WRITE_NOT_DISPATCHED', message: String(dispatch.message || '写入未执行') }
    const outcome = dispatch?.outcome
    if (outcome?.kind === 'refusal' || outcome?.kind === 'failure') return { ...receipt, status: 'refused',
      code: key(outcome.code) ? outcome.code : 'WRITE_REFUSED', message: String(outcome.message || '写入未执行') }
    const data = outcome?.data?.result
    ensure(dispatch.kind === 'dispatched' && outcome?.kind === 'success' && object(data)
      && id(data.datasource_id) && typeof data.table_name === 'string' && typeof data.dataset_name === 'string'
      && Number.isSafeInteger(data.row_count) && data.row_count >= 0, 'WRITE_UNVERIFIED')
    return { ...receipt, status: 'applied', snapshot: data }
  }
  if (verb === 'write') {
    shape(input, ['ontologyId','action','payload'])
    ensure(input.ontologyId === ontologyId, 'TARGET_CHANGED')
    validateChange(input, sources)
    const { action, payload } = input
    const intent = await post('intents', operation(writer, [ontologyId ?? 0, sessionId, { action, payload }]))
    ensure(intent.operationId === writer && key(intent.intentId) && !intent.hasSecretInput, 'INVALID_INTENT')
    const receipt = { kind: 'gewu.modeling.receipt', ...context, action }
    if (action === 'apply_operations' || action === 'field_mappings') {
      ensure(intent.autoMode === false && key(intent.questionId),
        action === 'field_mappings' ? 'MAPPING_CONFIRMATION_REQUIRED' : 'EXPLICIT_PLATFORM_CONFIRMATION_REQUIRED')
      return { ...receipt, status: 'pending_confirmation' }
    }
    if (intent.autoMode === false && key(intent.questionId)) return { ...receipt, status: 'pending_confirmation' }
    ensure(intent.autoMode === true && intent.questionId === undefined, 'CONFIRMATION_REQUIRED')
    const dispatch = await post('intents/' + intent.intentId + '/dispatch', {})
    if (dispatch?.kind === 'not-dispatched') {
      return { ...receipt, status: 'refused', code: key(dispatch.code) ? dispatch.code : 'WRITE_NOT_DISPATCHED',
        message: String(dispatch.message || '写入未执行').slice(0, 1500) }
    }
    const outcome = dispatch?.outcome
    if (outcome?.kind === 'refusal' || outcome?.kind === 'failure') {
      return { ...receipt, status: 'refused', code: key(outcome.code) ? outcome.code : 'WRITE_REFUSED',
        message: String(outcome.message || '写入未执行').slice(0, 1500) }
    }
    const data = outcome?.data?.result
    ensure(dispatch.intentId === intent.intentId && dispatch.kind === 'dispatched' && outcome?.kind === 'success'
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
    const stdinOnly = ['composition-preview','composition-save','snapshot-preview','snapshot-create'].includes(verb) || verb === 'structure-preview' || verb === 'write' || verb === 'datasource' || verb === 'knowledge-save' || verb === 'question-save' || verb === 'question-validate' || verb === 'semantic-save' || verb === 'semantic-delete' || verb === 'quality-start' || verb === 'quality-identity' || verb === 'quality-finding' || verb === 'import-file' || verb === 'import-tables' || verb === 'api-source-apply' || Object.hasOwn(EXTRACTION_WRITE_KINDS, verb)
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
    if (verb === 'structure-preview') {
      console.log(JSON.stringify(structureRefusal({category:/^HTTP_(401|403)(_|$)/.test(e.message)
        ? 'access_unverified' : 'invalid_plan'})))
      process.exitCode = 1
      return
    }
    // No request bodies, stack traces, secrets or callback URLs in chat.
    const code = e instanceof SyntaxError ? 'INVALID_JSON' :
      /^[A-Z][A-Z0-9_]{1,90}$/.test(e.message) ? e.message : 'CALL_FAILED'
    console.log(JSON.stringify({ kind: 'gewu.modeling.error', code, status: 'unverified',
      ...((verb === 'write' || verb === 'datasource' || verb === 'knowledge-save' || verb === 'question-save' || verb === 'question-validate' || verb === 'semantic-save' || verb === 'semantic-delete' || verb === 'semantic-publish' || verb === 'quality-start' || verb === 'quality-identity' || verb === 'quality-finding' || verb === 'import-file' || verb === 'import-tables' || verb === 'api-source-apply' || Object.hasOwn(EXTRACTION_WRITE_KINDS, verb)) && { next: 'Read model and target assets. Do not retry a write.' }) }))
    process.exitCode = 1
  }
}
if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) await main()
