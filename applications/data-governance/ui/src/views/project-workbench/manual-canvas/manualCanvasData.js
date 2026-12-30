/**
 * 手动建模画布（表级映射版）· 数据层（2026-10-29）。
 *
 * 只做一件事：把「数据来源表 / 字段 / 本体对象 / 属性 / 现有字段映射」读成画布可直接渲染的视图数据。
 * 这是正式页面：读不到数据就如实报错，不回落到演示数据。
 *
 * 三条键口径（必须与后端写入链路一致，错一条就会「画布上明明映射了、后端却当没映射」）：
 *   1. 字段键 = 数据来源 id + 表名 + 字段名（全小写）；后端映射定义的 source 就是这三个值；
 *   2. 属性键 = 对象技术名 + 属性技术名 `attr_key`（**不是** attribute.name ——
 *      本体里 name 常是 "material code" 这种带空格的展示名，attr_key 才是 material_code）；
 *   3. 对象技术名 = `class_name`（与映射定义 target.class_name 同源）。
 */
import api from '@/api'
import { isSystemGeneratedIdentity, isSystemIdentityProjection } from '@/views/project-workbench/systemIdentityEditor.js'
import { buildModelingScopeIndex, normalizeScope } from '../modelingScopeState'
import { compositionMetadataOf } from './compositionSource.js'

/** 底部样本表默认取几行。 */
export const SAMPLE_ROW_LIMIT = 8
/** 属性来源里同一来源字段最多取几个样例值。 */
export const SAMPLE_VALUE_LIMIT = 4

const DOMAIN_COLORS = ['#4f46e5', '#0ea5e9', '#f59e0b', '#8b5cf6', '#10b981', '#ef4444', '#06b6d4', '#f97316']

export function fieldKeyOf(datasourceId, tableName, fieldName) {
  return [
    Number(datasourceId || 0),
    String(tableName || '').trim().toLowerCase(),
    String(fieldName || '').trim().toLowerCase(),
  ].join('::')
}

export function tableKeyOf(datasourceId, tableName) {
  return `${Number(datasourceId || 0)}::${String(tableName || '').trim().toLowerCase()}`
}

export function attributeKeyOf(className, attributeName) {
  return `${String(className || '').trim()}::${String(attributeName || '').trim()}`
}

function text(value) {
  return String(value ?? '').trim()
}

/** 统一把标准响应 / 裸对象 / 数组的列表取出来。 */
export function unwrapList(response, key = '') {
  let payload = response
  if (payload && typeof payload === 'object' && !Array.isArray(payload)
    && ('code' in payload || 'success' in payload) && 'data' in payload) {
    payload = payload.data
  }
  if (Array.isArray(payload)) return payload
  if (!payload || typeof payload !== 'object') return []
  if (key && Array.isArray(payload[key])) return payload[key]
  if (Array.isArray(payload.items)) return payload.items
  if (Array.isArray(payload.rows)) return payload.rows
  return []
}

function unwrapObject(response) {
  let payload = response
  if (payload && typeof payload === 'object' && !Array.isArray(payload)
    && ('code' in payload || 'success' in payload) && 'data' in payload) {
    payload = payload.data
  }
  return payload && typeof payload === 'object' && !Array.isArray(payload) ? payload : {}
}

/** 本体属性数据类型 → 画布展示用的简写（data_type 既有 varchar 这类物理类型，也有 string 这类通用类型）。 */
export function attributeTypeOf(attribute = {}) {
  const raw = text(attribute.data_type || attribute.type || attribute.attribute_type || '').toLowerCase()
  if (!raw) return '—'
  if (/^(int|bigint|smallint|tinyint|integer|serial|bigserial)\b/.test(raw)) return '整数'
  if (/^(decimal|double|float|numeric|number)\b/.test(raw)) return '小数'
  if (/^(varchar|string|text|char|nvarchar|clob)\b/.test(raw)) return '文本'
  if (/^(timestamp|datetime)\b/.test(raw)) return '时间'
  if (raw === 'date') return '日期'
  if (/^(bool|boolean|bit)\b/.test(raw)) return '布尔'
  if (/^(json|jsonb|object)\b/.test(raw)) return 'JSON'
  return raw
}

/* ------------------------------------------------------------------ */
/* 归一化                                                              */
/* ------------------------------------------------------------------ */

function normalizeColumn(column = {}, index = 0) {
  const name = text(column.name || column.column_name || column.field_name || `field_${index + 1}`)
  const display = text(column.display_name || column.semantic_name || '')
  const comment = text(column.comment || column.semantic_description || column.description || '')
  return {
    name,
    physicalKey: text(column.source_ref?.physical_key || ''),
    alias: display && display !== name ? display : (comment && comment !== name ? comment : ''),
    comment,
    type: text(column.type || column.data_type || ''),
    nullable: column.nullable !== false,
    isPrimaryKey: Boolean(column.primary_key || column.is_primary_key),
    isForeignKey: Boolean(column.is_foreign_key || (column.foreign_keys || []).length),
    valueProfile: column.value_profile || null,
    // 文件型数据来源会带 field_type_evidence/v1（后端已算好的 direct_mapping_safe / suggested_transform_types），
    // 以前整个丢掉 → 画布只能按 type 粗判，文件源的 varchar 声明和真实值域对不上时必然判错。
    typeEvidence: column.type_evidence || column.field_type_evidence || null,
  }
}

function normalizeTable(rawTable = {}, datasource = {}, index = 0) {
  const tableName = text(rawTable.table_name || rawTable.name || rawTable.table_ref || `table_${index + 1}`)
  const semanticMetadata = rawTable.semantic_metadata || rawTable.semanticMetadata || {}
  const composition = compositionMetadataOf(rawTable)
  return {
    key: tableKeyOf(datasource.id, tableName),
    datasourceId: Number(datasource.id || 0),
    datasourceName: datasource.name,
    datasourceType: datasource.type,
    datasourceCapabilities: datasource.capabilities,
    tableName,
    tableSchemaId: Number(rawTable.id || rawTable.table_schema_id || 0),
    tableRef: text(rawTable.table_ref || tableName),
    lookupTableRef: text(rawTable.table_ref || ''),
    schemaName: text(rawTable.schema_name || ''),
    sourceObjectKind: text(rawTable.source_object_kind || semanticMetadata.source_object_kind || ''),
    composition,
    alias: composition
      ? '历史合并快照（不参与同步）'
      : text(rawTable.table_comment || rawTable.comment || ''),
    rowCount: Number(rawTable.row_count || 0) || 0,
    columns: (rawTable.columns || rawTable.fields || []).map(normalizeColumn),
    targetClassNames: [],
  }
}

function normalizeClass(rawClass = {}, domainOf) {
  const className = text(rawClass.class_name || rawClass.entity_key || rawClass.name || rawClass.id)
  if (!className) return null
  const domainKey = text(rawClass.domain_key || rawClass.domain || '')
  const domain = domainOf(domainKey)
  // 身份规则在对象上（ontology_attributes 没有 is_primary_key 列）：source_columns 才是身份字段
  const identityRule = rawClass.identity_rule && typeof rawClass.identity_rule === 'object' ? rawClass.identity_rule : null
  // 身份字段：新数据是 source_columns，历史/直映数据只写了 source_key_fields（268 service_order 就是），
  // 只看 source_columns 会让「身份」标记全丢，浮框里就没有身份规则入口了。
  const identityColumnNames = identityRule?.source_columns?.length
    ? identityRule.source_columns
    : (identityRule?.source_key_fields || [])
  const identityColumns = new Set(identityColumnNames.map(item => String(item || '').toLowerCase()).filter(Boolean))
  const identityTable = text(identityRule?.primary_source_table || rawClass.source_table || '').toLowerCase()
  const attributes = (rawClass.attributes || []).map((rawAttribute, index) => {
    const attributeName = text(rawAttribute.attr_key || rawAttribute.attribute_key || rawAttribute.name || `attr_${index + 1}`)
    const fieldRefs = rawAttribute.source_field_refs?.fields || []
    const isIdentity = identityColumns.size > 0 && (
      fieldRefs.some(ref => (
        String(ref.table_name || '').toLowerCase() === identityTable
        && identityColumns.has(String(ref.field_name || '').toLowerCase())
      ))
      || identityColumns.has(attributeName.toLowerCase())
    )
    return {
      key: attributeKeyOf(className, attributeName),
      className,
      name: attributeName,
      alias: text(rawAttribute.alias || rawAttribute.name_zh || rawAttribute.display_name || '') || attributeName,
      type: text(rawAttribute.data_type || rawAttribute.type || ''),
      description: text(rawAttribute.description || ''),
      nullable: rawAttribute.nullable !== false && rawAttribute.required !== true,
      isPrimaryKey: Boolean(rawAttribute.is_primary_key || rawAttribute.isPrimaryKey),
      // 「身份字段」= 参与对象 identity_rule 的字段，比属性级主键更贴近这套系统的真实存法
      isIdentity,
      systemGeneratedIdentity: isSystemGeneratedIdentity(rawAttribute),
      isForeignKey: Boolean(rawAttribute.is_foreign_key),
      // 属性契约原文：改「必填」时必须把它一起对齐（后端要求 required 与 null_policy.allowed 一致）
      constraintSpec: rawAttribute.constraint_spec || null,
      sourceFieldRefs: fieldRefs,
    }
  })
  return {
    className,
    alias: text(rawClass.class_alias || rawClass.name_zh || '') || className,
    description: text(rawClass.description || ''),
    domainKey: domain.key,
    domainName: domain.name,
    domainColor: domain.color,
    sourceTable: text(rawClass.source_table || ''),
    identityRule: identityRule
      ? {
        idExpression: text(identityRule.id_expression || ''),
        sourceColumns: Array.from(identityColumns),
        primaryTable: identityTable,
        ruleType: text(identityRule.rule_type || ''),
      }
      : null,
    attributes,
  }
}

function normalizeRelationship(raw = {}, index = 0) {
  const source = raw.from_class || raw.source_class || raw.from || ''
  const target = raw.to_class || raw.target_class || raw.to || ''
  const sourceClass = typeof source === 'string' ? source : text(source?.class_name || source?.entity_key)
  const targetClass = typeof target === 'string' ? target : text(target?.class_name || target?.entity_key)
  if (!sourceClass || !targetClass) return null
  // 连接线的依据：关系两端各自用哪张表哪个字段连的（source_field_refs），
  // 用它才能把虚线锚到「具体那个引用属性」上，而不是随便连到对象卡边框。
  const rawFields = Array.isArray(raw.source_field_refs)
    ? raw.source_field_refs
    : (raw.source_field_refs?.fields || raw.source_fields || [])
  const joinFields = rawFields
    .filter(item => item && (item.field_name || item.fieldName))
    .map(item => ({
      datasourceId: Number(item.datasource_id ?? item.datasourceId ?? 0),
      tableName: text(item.table_name || item.tableName),
      fieldName: text(item.field_name || item.fieldName),
    }))
    .filter(item => item.tableName && item.fieldName)
  return {
    key: text(raw.relationship_key || raw.id || `rel_${index + 1}`),
    name: text(raw.edge_alias || raw.edge_name || raw.name || raw.relation_name || '关联'),
    sourceClass,
    targetClass,
    joinFields,
    joinCondition: text(raw.relationship_rule?.join_condition || raw.join_condition || ''),
    driverSide: text(raw.relationship_rule?.materialization_driver?.side || ''),
    driverTable: text(raw.relationship_rule?.materialization_driver?.table || ''),
    cardinality: text(raw.cardinality || ''),
  }
}

/** 把 model_json 归一化成画布要的 classes/domains/relationships（整页加载与单点刷新共用）。 */
export function normalizeModel(graph = {}) {
  const domainMap = new Map()
  ;(graph.domains || []).forEach((domain, index) => {
    const key = text(domain.domain_key || domain.id || domain.name)
    if (!key) return
    domainMap.set(key, {
      key,
      name: text(domain.name_zh || domain.name || key),
      color: text(domain.color) || DOMAIN_COLORS[index % DOMAIN_COLORS.length],
    })
  })
  const domainOf = (key) => {
    const normalized = text(key) || '__ungrouped__'
    if (!domainMap.has(normalized)) {
      domainMap.set(normalized, {
        key: normalized,
        name: normalized === '__ungrouped__' ? '未分域对象' : normalized,
        color: DOMAIN_COLORS[domainMap.size % DOMAIN_COLORS.length],
      })
    }
    return domainMap.get(normalized)
  }
  const classes = (graph.classes || [])
    .map(rawClass => normalizeClass(rawClass, domainOf))
    .filter(Boolean)
  return {
    classes,
    classByName: new Map(classes.map(cls => [cls.className, cls])),
    domains: Array.from(domainMap.values()),
    relationships: (graph.relationships || []).map(normalizeRelationship).filter(Boolean),
    rawClasses: graph.classes || [],
    rawDomains: graph.domains || [],
    rawRelationships: graph.relationships || [],
  }
}

/**
 * 只刷新本体模型（改了属性契约之后用）。整页 loadCanvasDataset 要重读 100 张表结构，
 * 而这里只打一次 getModel；表结构、映射定义都不动。
 */
export async function reloadModel(projectId, ontologyId) {
  if (!projectId || !ontologyId) throw new Error('缺少项目或本体上下文')
  const payload = unwrapObject(await api.ontology.getModel(projectId, ontologyId))
  const graph = payload.model_json || payload.graph || payload.model || {}
  return normalizeModel(graph)
}

/* ------------------------------------------------------------------ */
/* 映射定义 → 属性来源                                                 */
/* ------------------------------------------------------------------ */

export function definitionSources(definition = {}) {
  const source = definition.source || {}
  const rows = []
  const seen = new Set()
  const push = (item = {}) => {
    const tableName = text(item.table_name || item.tableName || source.table_name)
    const fieldName = text(item.field_name || item.fieldName || source.field_name)
    if (!fieldName) return
    const datasourceId = Number(item.datasource_id ?? item.datasourceId ?? source.datasource_id ?? 0)
    const key = fieldKeyOf(datasourceId, tableName, fieldName)
    if (seen.has(key)) return
    seen.add(key)
    rows.push({ key, datasourceId, tableName, fieldName, fieldType: text(item.field_type || source.field_type || '') })
  }
  push(source)
  for (const item of definition.source_fields || []) push(item)
  return rows
}

export function buildAttributeSources(definitions = [], generatedTargets = new Set()) {
  const index = new Map()
  for (const definition of definitions) {
    if (isSystemIdentityProjection(definition, generatedTargets)) continue
    const disposition = String(definition.status || '').trim().toLowerCase()
    if (definition.scope_suppressed === true || ['ignored', 'unresolved', 'stale', 'invalidated', 'waived', 'retired', 'disabled'].includes(disposition)) continue
    const target = definition.target || {}
    const className = text(target.class_name || target.entity_key || '')
    const attributeName = text(target.attribute_name || '')
    if (!className || !attributeName) continue
    const key = attributeKeyOf(className, attributeName)
    const list = index.get(key) || []
    list.push({
      mappingId: text(definition.id || ''),
      mappingType: text((definition.semantic_mapping || {}).mapping_type || 'direct'),
      transform: text((definition.semantic_mapping || {}).transform_description || ''),
      ruleSummary: text(definition.rule_summary || ''),
      sources: definitionSources(definition),
    })
    index.set(key, list)
  }
  return index
}

/* ------------------------------------------------------------------ */
/* 主加载                                                              */
/* ------------------------------------------------------------------ */

/**
 * @param {number|string} projectId
 * @param {{ onProgress?: (text: string) => void }} options
 */
export async function loadCanvasDataset(projectId, options = {}) {
  const numericProjectId = Number(projectId || 0)
  if (!numericProjectId) throw new Error('缺少项目上下文，无法打开建模画布')
  const onProgress = options.onProgress

  onProgress?.('读取项目与数据来源…')
  const [projectResponse, sourcesResponse] = await Promise.all([
    api.projects.get(numericProjectId).catch(() => null),
    api.dataAccess.listSources({ project_id: numericProjectId }),
  ])
  const project = unwrapObject(projectResponse)
  // 建模范围**不在首屏拉**：409 这类项目 scope items 上万条，会把首屏拖慢 1–3s。
  // 返回空壳，页面首帧渲染完成后再异步 refreshScope() 补上（chip 稍后出现，可接受）。
  const modelingScope = {
    revision: 0,
    scopeHash: "",
    canEdit: false,
    loaded: false,
    items: [],
    conflicts: [],
    conflictSummary: {},
  }

  const sources = unwrapList(sourcesResponse, 'sources')
    .map(source => ({
      id: Number(source.id || 0),
      name: text(source.name || `数据来源 ${source.id}`),
      type: text(source.type || ''),
      capabilities: source.capabilities,
    }))
    .filter(source => source.id)
  // 空项目是正常空态，不是加载失败；仍读取已有本体，让无来源的模型保持可见。

  // 表结构与「本体对象/映射」互不依赖：以前是串行（tables 1.4s → getModel 0.2s → mappings 1.0s），
  // 409 这类百表项目首屏要多等 1.2s 左右。这里两路并行，谁先回都不影响装配。
  onProgress?.('读取数据来源表结构与本体映射…')
  const loadTables = async () => {
    const bySource = new Map()
    await Promise.all(sources.map(async (source) => {
      try {
        const response = await api.dataAccess.fetchSchemas(source.id, numericProjectId)
        bySource.set(source.id, unwrapList(response, 'tables'))
      } catch (error) {
        bySource.set(source.id, [])
      }
    }))
    return bySource
  }

  const loadOntology = async () => {
    const models = unwrapList(await api.ontology.listModels(numericProjectId).catch(() => null))
    let latestModel = models.slice().sort((a, b) => Number(b.id || 0) - Number(a.id || 0))[0]
    let id = Number(latestModel?.id || 0)
    let created = false
    if (!id && !sources.length) {
      // 无数据来源也无本体时只展示接入引导，打开页面不应创建空模型或要求编辑权限。
      return { ontologyId: 0, ontologyCreated: false, modelPayload: {}, definitions: [] }
    }
    if (!id) {
      // 「还没有本体」不是打不开：本画布就是建对象的地方。
      // 走系统既有的 ensure-workspace 拿一个可编辑的空工作副本，再照常加载。
      const ensured = unwrapObject(await api.ontology.ensureWorkspace(numericProjectId).catch(() => null))
      id = Number(ensured?.id || 0)
      if (id) {
        latestModel = { id }
        created = true
      }
    }
    if (!id) {
      throw new Error('这个项目还没有可编辑的本体工作副本，创建也没成功（需要本体编辑权限）')
    }
    // getModel 与 mapping-definitions 也互不依赖，一起发
    const [modelPayloadRaw, mappingResponse] = await Promise.all([
      api.ontology.getModel(numericProjectId, id).catch(() => null),
      api.ontology.getMappingDefinitions(numericProjectId, id).catch(() => null),
    ])
    return {
      ontologyId: id,
      ontologyCreated: created,
      modelPayload: unwrapObject(modelPayloadRaw),
      definitions: unwrapList(mappingResponse, 'mapping_definitions'),
    }
  }

  const [tablesBySource, ontologyBundle] = await Promise.all([loadTables(), loadOntology()])
  const { ontologyId, ontologyCreated, modelPayload, definitions } = ontologyBundle
  const graph = modelPayload.model_json || modelPayload.graph || modelPayload.model || {}

  /**
   * 系统留下的「待定」标记（field_unresolved / status=unresolved）：没有目标属性，
   * 以前被当成"已映射"统计，导致同一字段既显示已映射又报冲突。这里单独拎出来，
   * 画布按"未映射"处理（需要重新选目标），但统计上单独说明，避免数字突然掉下来让人以为坏了。
   */
  const unresolvedFields = new Set()
  for (const definition of definitions) {
    const semantic = definition?.semantic_mapping || {}
    const mode = String(semantic.mapping_type || definition?.rule_mapping_type || '').toLowerCase()
    const status = String(definition?.status || '').toLowerCase()
    if (mode !== 'field_unresolved' && status !== 'unresolved') continue
    const source = definition?.source || {}
    const datasourceId = Number(source.datasource_id ?? 0)
    const tableName = text(source.table_name)
    const fieldName = text(source.field_name)
    if (!datasourceId || !tableName || !fieldName) continue
    unresolvedFields.add(fieldKeyOf(datasourceId, tableName, fieldName))
  }

  onProgress?.('装配建模画布…')

  const model = normalizeModel(graph)
  const { classes, relationships } = model

  const tables = []
  for (const source of sources) {
    for (const rawTable of tablesBySource.get(source.id) || []) {
      const table = normalizeTable(rawTable, source, tables.length)
      if (!table.tableName) continue
      table.fields = table.columns.map(column => ({
        ...column,
        key: fieldKeyOf(source.id, table.tableName, column.name),
        tableKey: table.key,
        tableName: table.tableName,
        datasourceId: source.id,
        datasourceName: source.name,
      }))
      delete table.columns
      table.fieldCount = table.fields.length
      tables.push(table)
    }
  }

  const generatedIdentityTargets = new Set(classes.flatMap(cls => cls.attributes
    .filter(attribute => attribute.systemGeneratedIdentity)
    .map(attribute => attribute.key)))
  const attributeSources = buildAttributeSources(definitions, generatedIdentityTargets)
  const classByName = new Map(classes.map(cls => [cls.className, cls]))

  // 表 → 它实际写入了哪些对象（左侧队列与「对象详情」据此跳转）
  const targetsByTable = new Map()
  for (const definition of definitions) {
    if (isSystemIdentityProjection(definition, generatedIdentityTargets)) continue
    const target = definition.target || {}
    const className = text(target.class_name || target.entity_key || '')
    if (!className || definition.status === 'ignored') continue
    for (const source of definitionSources(definition)) {
      const list = targetsByTable.get(source.key) || new Set()
      list.add(className)
      targetsByTable.set(source.key, list)
    }
  }
  for (const table of tables) {
    const set = new Set()
    for (const field of table.fields) {
      for (const className of targetsByTable.get(field.key) || []) set.add(className)
    }
    table.targetClassNames = Array.from(set)
    table.aliases = table.alias
  }

  const fieldByKey = new Map()
  for (const table of tables) {
    for (const field of table.fields) fieldByKey.set(field.key, { table, field })
  }

  // 字段的代表值：优先用结构识别时留下的 value_profile.top_values（不必再打样本接口）
  const fieldValueProfiles = new Map()
  for (const table of tables) {
    for (const field of table.fields) {
      const profile = field.valueProfile
      if (!profile) continue
      const topValues = (profile.top_values || []).map(item => item?.value).filter(value => value !== null && value !== undefined)
      fieldValueProfiles.set(field.key, {
        nullRate: Number(profile.null_rate || 0),
        distinctCount: Number(profile.distinct_count || 0),
        values: topValues.slice(0, SAMPLE_VALUE_LIMIT).map(value => String(value)),
      })
    }
  }

  return {
    projectId: numericProjectId,
    projectName: text(project.name || project.project_name || `项目 ${numericProjectId}`),
    ontologyId,
    ontologyCreated,
    sources,
    tables,
    classes,
    classByName,
    rawClasses: model.rawClasses,
    rawDomains: model.rawDomains,
    rawRelationships: model.rawRelationships,
    domains: model.domains,
    relationships,
    definitions,
    generatedIdentityTargets,
    unresolvedFields,
    attributeSources,
    fieldByKey,
    fieldValueProfiles,
    modelingScope,
  }
}

/** 按需拉一张表的样例（失败不抛，画布不能因为样本接口慢就白屏）。 */
export async function fetchTableSamples(table = {}, projectId = 0, limit = SAMPLE_ROW_LIMIT, propagateError = false) {
  if (!table?.datasourceId || !table?.tableName) return { columns: [], rows: [] }
  try {
    const response = await api.dataAccess.previewData(table.datasourceId, {
      project_id: projectId,
      table_name: table.tableName,
      table_ref: table.tableRef || undefined,
      schema_name: table.schemaName || undefined,
      limit,
    })
    const payload = response?.data && (response.data.columns || response.data.rows) ? response.data : response
    return {
      columns: Array.isArray(payload?.columns) ? payload.columns : [],
      rows: (Array.isArray(payload?.rows) ? payload.rows : []).slice(0, limit),
      emptyReason: payload?.sampling_meta?.empty_reason,
    }
  } catch (error) {
    if (propagateError) throw error
    return { columns: [], rows: [] }
  }
}

/** 从 columns+rows 推出每个字段的代表值。 */
export function sampleValuesByField(columns = [], rows = [], limit = SAMPLE_VALUE_LIMIT) {
  const result = {}
  for (const column of columns) {
    const values = []
    for (const row of rows) {
      const raw = row?.[column]
      if (raw === null || raw === undefined) continue
      const textValue = String(raw).trim()
      if (!textValue) continue
      if (!values.includes(textValue)) values.push(textValue)
      if (values.length >= limit) break
    }
    result[column] = values
  }
  return result
}
