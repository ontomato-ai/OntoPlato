/**
 * 手动建模画布 · 交互原型数据层（2026-10-23，用户拍板先做原型、不动正式画布）。
 *
 * 职责只有两件事：
 * 1. 把「数据来源表/字段/样例值 + 本体对象/属性/映射定义」装配成原型视图模型（纯数据，不含渲染）；
 * 2. 未指定项目时给出内置演示数据；真实项目始终只展示项目事实。
 *
 * 正式实现不应直接复用本文件：原型只做展示与本地交互（不写回本体）。
 */

/** 每张表拉多少行样例（够看清字段取值即可，避免原型首屏过慢）。 */
export const PROTOTYPE_SAMPLE_ROW_LIMIT = 10
/** 每个字段最多展示几个样例值。 */
export const PROTOTYPE_SAMPLE_VALUE_LIMIT = 4

const MAPPING_TYPE_META = {
  identity: { label: '身份主键', tone: 'identity' },
  direct: { label: '直接映射', tone: 'direct' },
  transform: { label: '转换映射', tone: 'transform' },
  expression: { label: '表达式', tone: 'transform' },
  computed: { label: '派生计算', tone: 'transform' },
  lookup: { label: '码表转换', tone: 'transform' },
  field_ignore: { label: '已忽略', tone: 'ignored' },
  ignored: { label: '已忽略', tone: 'ignored' },
}

const DOMAIN_FALLBACK_COLORS = ['#3B82F6', '#10B981', '#F59E0B', '#8B5CF6', '#EC4899', '#06B6D4', '#F97316']

export function mappingTypeMeta(type) {
  return MAPPING_TYPE_META[String(type || '').toLowerCase()] || { label: '字段映射', tone: 'default' }
}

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

export function attributeDisplayName(attribute = {}) {
  return String(attribute.alias || attribute.name_zh || attribute.name || '').trim()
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

function text(value) {
  return String(value ?? '').trim()
}

function clipSample(value) {
  if (value === null || value === undefined) return ''
  const raw = typeof value === 'object' ? JSON.stringify(value) : String(value)
  const trimmed = raw.trim()
  if (!trimmed) return ''
  return trimmed.length > 42 ? `${trimmed.slice(0, 42)}…` : trimmed
}

/** 从 preview 接口的 columns + rows 推出「每个字段的代表性样例值」。 */
export function buildFieldSamples(columns = [], rows = [], limit = PROTOTYPE_SAMPLE_VALUE_LIMIT) {
  const result = {}
  const list = Array.isArray(columns) ? columns : []
  for (const column of list) {
    const values = []
    for (const row of rows || []) {
      if (!row || typeof row !== 'object') continue
      const clipped = clipSample(row[column])
      if (!clipped) continue
      if (!values.includes(clipped)) values.push(clipped)
      if (values.length >= limit) break
    }
    result[column] = values
  }
  return result
}

function normalizeColumn(column = {}, index = 0) {
  const name = text(column.name || column.field_name || column.column_name || `field_${index + 1}`)
  const displayName = text(column.display_name || column.displayName || column.semantic_name || '')
  const comment = text(column.comment || column.description || column.semantic_description || '')
  return {
    name,
    alias: displayName && displayName !== name ? displayName : '',
    type: text(column.type || column.data_type || ''),
    comment,
    description: text(column.semantic_description || comment),
    nullable: column.nullable !== false,
    isPrimaryKey: Boolean(column.primary_key || column.is_primary_key || column.is_identifier),
    isForeignKey: Boolean(column.is_foreign_key || column.isForeignKey),
    role: text(column.field_role || ''),
  }
}

function normalizeTable(table = {}, index = 0) {
  const tableName = text(table.table_name || table.name || table.table_ref || `table_${index + 1}`)
  return {
    tableName,
    tableRef: text(table.table_ref || tableName),
    schemaName: text(table.schema_name || ''),
    comment: text(table.table_comment || table.comment || table.description || ''),
    rowCount: Number(table.row_count || table.rowCount || 0) || 0,
    columns: (table.columns || table.fields || []).map(normalizeColumn),
  }
}

function collectSourceFields(definition = {}) {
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
    rows.push({ datasourceId, tableName, fieldName, key })
  }
  push(source)
  for (const item of definition.source_fields || definition.sourceFields || []) push(item)
  return rows
}

function normalizeMappingDefinition(definition = {}) {
  const semantic = definition.semantic_mapping || {}
  const target = definition.target || {}
  const mappingType = text(definition.rule_mapping_type || semantic.mapping_type || '')
  const ignored = definition.status === 'ignored'
    || mappingType === 'field_ignore'
    || !text(target.class_name || target.entity_key)
  return {
    mappingId: text(definition.mapping_key || definition.id || ''),
    ignored,
    mappingType: ignored ? 'field_ignore' : (mappingType || 'direct'),
    confidence: Number(semantic.confidence || definition.confidence || 0) || 0,
    reasoning: text(semantic.reasoning_summary || definition.reasoning_summary || ''),
    transform: text(semantic.transform_description || definition.transform_description || ''),
    ruleSummary: text(definition.rule_summary || ''),
    className: text(target.class_name || target.entity_key || ''),
    classAlias: text(target.class_alias || ''),
    attributeName: text(target.attribute_name || ''),
    attributeAlias: text(target.attribute_alias || ''),
    sources: collectSourceFields(definition),
  }
}

function buildMappingIndex(definitions = []) {
  const fieldIndex = new Map()
  for (const definition of definitions) {
    const normalized = normalizeMappingDefinition(definition)
    for (const source of normalized.sources) {
      if (!fieldIndex.has(source.key)) fieldIndex.set(source.key, [])
      fieldIndex.get(source.key).push({
        ...normalized,
        datasourceId: source.datasourceId,
        tableName: source.tableName,
        fieldName: source.fieldName,
        fieldKey: source.key,
      })
    }
  }
  return fieldIndex
}

function classKeyOf(cls = {}) {
  return text(cls.class_name || cls.className || cls.name || cls.id || '')
}

function buildClassIndex(classes = []) {
  const index = new Map()
  for (const cls of classes) {
    const key = classKeyOf(cls)
    if (!key) continue
    index.set(key, cls)
  }
  return index
}

/**
 * 装配原型视图数据。
 * @param {object} input
 * @param {number|string} input.projectId
 * @param {string} input.projectName
 * @param {Array} input.sources 数据来源列表（id/name/type）
 * @param {Map|object} input.tablesBySource datasourceId -> 原始 tables（/tables 接口返回）
 * @param {object} input.previewsByTable tableKey -> { columns, rows }
 * @param {object} input.model 本体 graph（classes/domains/relationships）
 * @param {Array} input.mappingDefinitions 字段映射定义
 */
export function buildPrototypeDataset({
  projectId = 0,
  projectName = '',
  sources = [],
  tablesBySource = new Map(),
  previewsByTable = {},
  model = {},
  mappingDefinitions = [],
} = {}) {
  const classes = Array.isArray(model.classes) ? model.classes : []
  const domains = Array.isArray(model.domains) ? model.domains : []
  const relationships = Array.isArray(model.relationships) ? model.relationships : []
  const classIndex = buildClassIndex(classes)
  const mappingIndex = buildMappingIndex(mappingDefinitions)

  // ── 对象：先按本体原样建立，属性保留全部（含未映射的） ──────────────
  const domainByKey = new Map()
  const classToDomain = new Map()
  domains.forEach((domain, index) => {
    const key = text(domain.id || domain.domain_key || domain.domainKey || domain.key || `domain_${index + 1}`)
    domainByKey.set(key, {
      key,
      name: text(domain.name_zh || domain.name || domain.label || key),
      description: text(domain.description || ''),
      color: text(domain.color || '') || DOMAIN_FALLBACK_COLORS[index % DOMAIN_FALLBACK_COLORS.length],
    })
  })

  const attributeClassMap = new Map()
  const normalizedClasses = []
  const attributeFallbackIndex = new Map()

  classes.forEach((cls, classIdx) => {
    const className = classKeyOf(cls)
    if (!className) return
    const domainKey = text(cls.domain || cls.domain_key || cls.domainKey || '')
    let domain = domainByKey.get(domainKey)
    if (!domain) {
      domain = {
        key: domainKey || '__ungrouped__',
        name: domainKey || '未分域对象',
        description: '',
        color: DOMAIN_FALLBACK_COLORS[(domainByKey.size + classIdx) % DOMAIN_FALLBACK_COLORS.length],
      }
      domainByKey.set(domain.key, domain)
    }
    classToDomain.set(className, domain.key)
    const attributes = (cls.attributes || []).map((attribute, attrIdx) => {
      const name = text(attribute.name || attribute.attribute_name || `attr_${attrIdx + 1}`)
      const alias = attributeDisplayName(attribute)
      const key = attributeKeyOf(className, name)
      const attr = {
        key,
        className,
        classAlias: text(cls.class_alias || cls.alias || cls.name_zh || className),
        name,
        alias: alias || name,
        type: text(attribute.type || attribute.data_type || ''),
        description: text(attribute.description || attribute.comment || ''),
        isPrimaryKey: Boolean(attribute.is_primary_key || attribute.isPrimaryKey || attrIdx === 0),
        isForeignKey: Boolean(attribute.is_foreign_key || attribute.isForeignKey),
        nullable: attribute.nullable !== false,
        sources: [],
        mapped: false,
        mappingType: '',
        mappingTypeLabel: '',
      }
      attributeClassMap.set(key, attr)
      return attr
    })
    const normalized = {
      key: className,
      className,
      alias: text(cls.class_alias || cls.alias || cls.name_zh || className),
      description: text(cls.description || cls.comment || ''),
      domainKey: domain.key,
      domainName: domain.name,
      domainColor: domain.color,
      attributes,
      relations: [],
      sourceTableCount: 0,
    }
    cls.attributes && normalized.attributes.forEach((attr, idx) => {
      const raw = cls.attributes[idx] || {}
      const sourceTable = text(raw.source_table || raw.sourceTable || '')
      const sourceField = text(raw.source_field || raw.sourceField || '')
      if (!sourceTable || !sourceField) return
      // 映射定义缺失时的兜底来源（正式画布同口径：模型自带 attribute.source_field 也算来源）
      const datasourceId = Number(
        (Array.isArray(raw.lineage) ? raw.lineage[0]?.datasource_id : raw.lineage?.datasource_id)
        || 0,
      )
      const fallback = {
        fieldKey: fieldKeyOf(datasourceId, sourceTable, sourceField),
        tableKey: tableKeyOf(datasourceId, sourceTable),
        datasourceId,
        tableName: sourceTable,
        fieldName: sourceField,
        mappingType: 'model_ref',
        mappingTypeLabel: '本体声明',
        confidence: 0,
      }
      attributeFallbackIndex.set(attr.key, [fallback])
    })
    normalizedClasses.push(normalized)
  })

  // ── 关系：只保留展示需要的摘要（对象卡脚注用） ─────────────────────
  const relationshipEndpoint = (value) => {
    if (typeof value === 'string') return text(value)
    if (value && typeof value === 'object') {
      return text(value.class_name || value.className || value.entity_key || value.name || '')
    }
    return ''
  }
  const relationList = relationships.map((relation, index) => {
    const sourceClass = relationshipEndpoint(relation.from_class || relation.fromClass)
      || relationshipEndpoint(relation.source_class || relation.sourceClass || relation.source)
      || relationshipEndpoint(relation.source_class_name)
    const targetClass = relationshipEndpoint(relation.to_class || relation.toClass)
      || relationshipEndpoint(relation.target_class || relation.targetClass || relation.target)
      || relationshipEndpoint(relation.target_class_name)
    return {
      key: text(relation.id || relation.relation_key || `rel_${index + 1}`),
      name: text(relation.edge_alias || relation.edge_name || relation.name || relation.relation_name || relation.alias || relation.label || '关联'),
      sourceClass,
      targetClass,
    }
  }).filter(relation => relation.sourceClass || relation.targetClass)
  for (const cls of normalizedClasses) {
    cls.relations = relationList
      .filter(relation => relation.sourceClass === cls.className || relation.targetClass === cls.className)
      .map(relation => {
        const outgoing = relation.sourceClass === cls.className
        const other = outgoing ? relation.targetClass : relation.sourceClass
        const otherCls = normalizedClasses.find(item => item.className === other)
        return {
          key: relation.key,
          name: relation.name,
          direction: outgoing ? 'out' : 'in',
          otherAlias: otherCls ? otherCls.alias : other,
          // 画布上画关系连线要按 className 找对象节点
          otherClass: other,
        }
      })
  }

  // ── 数据来源表：字段 + 样例 + 映射 ──────────────────────────────────
  const sourceList = (sources || []).map(source => ({
    id: Number(source.id || 0),
    name: text(source.name || source.title || `数据来源 ${source.id}`),
    type: text(source.type || ''),
  }))
  const sourceById = new Map(sourceList.map(source => [source.id, source]))
  const tables = []

  const tablesOf = (sourceId) => {
    const value = tablesBySource instanceof Map ? tablesBySource.get(sourceId) : tablesBySource?.[sourceId]
    return Array.isArray(value) ? value : []
  }

  for (const source of sourceList) {
    const rawTables = tablesOf(source.id)
    rawTables.forEach((rawTable, tableIdx) => {
      const table = normalizeTable(rawTable, tableIdx)
      if (!table.tableName) return
      const key = tableKeyOf(source.id, table.tableName)
      const preview = previewsByTable[key] || {}
      const previewColumns = Array.isArray(preview.columns) ? preview.columns : []
      const previewRows = Array.isArray(preview.rows) ? preview.rows : []
      const samples = buildFieldSamples(previewColumns, previewRows)
      const sampleColumns = previewColumns.length
        ? previewColumns
        : table.columns.map(column => column.name)
      const sampleRows = previewRows.slice(0, PROTOTYPE_SAMPLE_ROW_LIMIT)
      const sampleLoaded = Object.prototype.hasOwnProperty.call(previewsByTable, key)

      const fields = table.columns.map(column => {
        const fieldKey = fieldKeyOf(source.id, table.tableName, column.name)
        const definitions = mappingIndex.get(fieldKey) || []
        const mappedDefs = definitions.filter(item => !item.ignored && item.attributeName)
        const ignoredDefs = definitions.filter(item => item.ignored)
        const field = {
          key: fieldKey,
          datasourceId: source.id,
          datasourceName: source.name,
          tableKey: key,
          tableName: table.tableName,
          name: column.name,
          alias: column.alias,
          type: column.type,
          comment: column.comment,
          description: column.description,
          nullable: column.nullable,
          isPrimaryKey: column.isPrimaryKey,
          isForeignKey: column.isForeignKey,
          sampleValues: (samples[column.name] || []).slice(0, PROTOTYPE_SAMPLE_VALUE_LIMIT),
          mappings: [],
          ignored: false,
          status: 'unmapped',
        }
        field.mappings = mappedDefs.map(definition => {
          const mappedClass = classIndex.get(definition.className)
          const attr = attributeClassMap.get(attributeKeyOf(definition.className, definition.attributeName))
          return {
            mappingId: definition.mappingId,
            className: definition.className,
            classAlias: definition.classAlias || (mappedClass ? classKeyOf(mappedClass) && text(mappedClass.class_alias || mappedClass.alias || definition.className) : definition.className),
            attributeName: definition.attributeName,
            attributeAlias: definition.attributeAlias || (attr ? attr.alias : definition.attributeName),
            attributeKey: attributeKeyOf(definition.className, definition.attributeName),
            mappingType: definition.mappingType,
            mappingTypeLabel: mappingTypeMeta(definition.mappingType).label,
            mappingTone: mappingTypeMeta(definition.mappingType).tone,
            confidence: definition.confidence,
            reasoning: definition.reasoning,
            transform: definition.transform,
            ruleSummary: definition.ruleSummary,
            ignored: false,
          }
        })
        if (ignoredDefs.length && !mappedDefs.length) {
          field.ignored = true
          field.status = 'ignored'
          field.ignoreReason = ignoredDefs[0].reasoning
        } else if (field.mappings.length) {
          field.status = 'mapped'
        }
        return field
      })

      const targetClassNameSet = new Set()
      fields.forEach(field => field.mappings.forEach(mapping => targetClassNameSet.add(mapping.className)))
      const mappedFieldCount = fields.filter(field => field.status === 'mapped').length
      const ignoredFieldCount = fields.filter(field => field.status === 'ignored').length
      tables.push({
        key,
        datasourceId: source.id,
        datasourceName: source.name,
        datasourceType: source.type,
        tableName: table.tableName,
        tableRef: table.tableRef,
        schemaName: table.schemaName,
        alias: table.comment,
        rowCount: table.rowCount,
        fields,
        fieldCount: fields.length,
        mappedFieldCount,
        ignoredFieldCount,
        unmappedFieldCount: fields.length - mappedFieldCount - ignoredFieldCount,
        targetClassNames: Array.from(targetClassNameSet),
        targetClassAliases: Array.from(targetClassNameSet).map(className => {
          const cls = normalizedClasses.find(item => item.className === className)
          return cls ? cls.alias : className
        }),
        sampleColumns,
        sampleRows,
        sampleValuesByField: samples,
        sampleLoaded,
      })
    })
  }

  // 有映射的表排前面（先看主表，再看边角表），同组按表名稳定排序。
  tables.sort((a, b) => {
    if (a.datasourceId !== b.datasourceId) return a.datasourceId - b.datasourceId
    if (b.mappedFieldCount !== a.mappedFieldCount) return b.mappedFieldCount - a.mappedFieldCount
    return a.tableName.localeCompare(b.tableName)
  })

  const dataset = {
    projectId,
    projectName,
    demo: false,
    sources: sourceList,
    tables,
    classes: normalizedClasses,
    domains: Array.from(domainByKey.values()),
    relationships: relationList,
    attributeClassMap,
    attributeFallbackIndex,
    classToDomain,
  }
  return dataset
}

/** 原型视图：叠加本页临时改动（改映射 / 忽略 / 描述编辑），不改动原始 dataset。 */
export function buildPrototypeView(dataset, state = {}) {
  if (!dataset) return null
  const overrides = state.overrides || {}
  const editedDescriptions = state.editedDescriptions || {}
  const editedAttributeDescriptions = state.editedAttributeDescriptions || {}
  const classIndex = new Map(dataset.classes.map(cls => [cls.className, cls]))
  const attributeMap = new Map()

  // 本体模型里「属性声明来源字段」的兜底数据只有表名/字段名、拿不到数据来源 id，
  // 这里解析回真实字段，保证点右侧属性时左侧能反向定位（与映射定义同一套 fieldKey）。
  const fieldLookup = new Map()
  for (const table of dataset.tables) {
    for (const field of table.fields) {
      fieldLookup.set(`${table.tableName.toLowerCase()}::${field.name.toLowerCase()}`, { table, field })
    }
  }
  const overriddenFieldKeys = new Set(Object.keys(overrides))

  const classes = dataset.classes.map(cls => {
    const attributes = cls.attributes.map(attribute => {
      const fallbackSources = (dataset.attributeFallbackIndex?.get(attribute.key) || [])
        .map(source => {
          const resolved = fieldLookup.get(`${source.tableName.toLowerCase()}::${source.fieldName.toLowerCase()}`)
          if (!resolved) return source
          return {
            ...source,
            fieldKey: resolved.field.key,
            tableKey: resolved.table.key,
            datasourceId: resolved.table.datasourceId,
            datasourceName: resolved.table.datasourceName,
            tableAlias: resolved.table.alias,
            fieldAlias: resolved.field.alias,
            fieldType: resolved.field.type,
            sampleValues: resolved.field.sampleValues,
          }
        })
        // 解析回真实字段之后再按「本页改动」过滤：兜底来源原来的 datasource_id 可能缺失，直接按 key 过滤会漏。
        .filter(source => !overriddenFieldKeys.has(source.fieldKey))
      const next = {
        ...attribute,
        description: editedAttributeDescriptions[attribute.key] ?? attribute.description,
        sources: fallbackSources,
        mapped: fallbackSources.length > 0,
        mappingType: fallbackSources.length ? 'model_ref' : '',
        mappingTypeLabel: fallbackSources.length ? '本体声明' : '',
      }
      attributeMap.set(attribute.key, next)
      return next
    })
    return {
      ...cls,
      description: editedDescriptions[cls.key] ?? cls.description,
      attributes,
      sourceTables: [],
    }
  })
  const classViewIndex = new Map(classes.map(cls => [cls.className, cls]))

  const tables = dataset.tables.map(table => {
    const fields = table.fields.map(field => {
      const override = overrides[field.key]
      if (!override) return field
      if (override.ignored) {
        return {
          ...field,
          ignored: true,
          status: 'ignored',
          mappings: [],
          ignoreReason: '原型演示：本页临时标记为忽略',
        }
      }
      const className = text(override.className)
      const attributeName = text(override.attributeName)
      if (!className || !attributeName) return field
      const cls = classViewIndex.get(className)
      const attribute = attributeMap.get(attributeKeyOf(className, attributeName))
      return {
        ...field,
        ignored: false,
        status: 'mapped',
        mappings: [{
          mappingId: 'prototype_override',
          className,
          classAlias: cls ? cls.alias : className,
          attributeName,
          attributeAlias: attribute ? attribute.alias : attributeName,
          attributeKey: attributeKeyOf(className, attributeName),
          mappingType: 'direct',
          mappingTypeLabel: '本页临时改动',
          mappingTone: 'transform',
          confidence: 1,
          reasoning: '原型演示：改映射只在本页生效，不写回本体',
          transform: '',
          ruleSummary: '',
          ignored: false,
          prototypeOverride: true,
        }],
      }
    })
    const mappedFieldCount = fields.filter(field => field.status === 'mapped').length
    const ignoredFieldCount = fields.filter(field => field.status === 'ignored').length
    const targetClassNames = Array.from(new Set(
      fields.flatMap(field => field.mappings.map(mapping => mapping.className)).filter(Boolean),
    ))
    return {
      ...table,
      fields,
      mappedFieldCount,
      ignoredFieldCount,
      unmappedFieldCount: fields.length - mappedFieldCount - ignoredFieldCount,
      // 本页改映射后表的目标对象也可能变，这里同步重算（否则表卡高亮 / 详情条还是旧对象）。
      targetClassNames,
      targetClassAliases: targetClassNames.map(className => classViewIndex.get(className)?.alias || className),
    }
  })

  // 把「字段 → 属性」的来源关系反写到属性上（改映射后两侧同时变）。
  for (const table of tables) {
    for (const field of table.fields) {
      if (field.status === 'ignored') continue
      for (const mapping of field.mappings) {
        const attribute = attributeMap.get(mapping.attributeKey)
        if (!attribute) continue
        if (attribute.sources.some(source => source.fieldKey === field.key && source.mappingType !== 'model_ref')) continue
        // 有真实映射定义时不保留「本体声明」兜底，避免同一字段出现两条来源。
        const existingFallbackIndex = attribute.sources.findIndex(source => (
          source.mappingType === 'model_ref'
          && source.tableName.toLowerCase() === table.tableName.toLowerCase()
          && source.fieldName.toLowerCase() === field.name.toLowerCase()
        ))
        if (existingFallbackIndex >= 0) attribute.sources.splice(existingFallbackIndex, 1)
        attribute.sources.push({
          fieldKey: field.key,
          tableKey: table.key,
          datasourceId: table.datasourceId,
          datasourceName: table.datasourceName,
          tableName: table.tableName,
          tableAlias: table.alias,
          fieldName: field.name,
          fieldAlias: field.alias,
          fieldType: field.type,
          sampleValues: field.sampleValues,
          mappingType: mapping.mappingType,
          mappingTypeLabel: mapping.mappingTypeLabel,
          mappingTone: mapping.mappingTone,
          confidence: mapping.confidence,
        })
      }
    }
  }

  for (const cls of classes) {
    for (const attribute of cls.attributes) {
      attribute.mapped = attribute.sources.length > 0
      attribute.mappingType = attribute.sources[0]?.mappingType || ''
      attribute.mappingTypeLabel = attribute.sources[0]?.mappingTypeLabel || ''
      attribute.sources.sort((a, b) => {
        const aOrder = a.tableName + a.fieldName
        const bOrder = b.tableName + b.fieldName
        return aOrder.localeCompare(bOrder)
      })
    }
    cls.mappedAttributeCount = cls.attributes.filter(attribute => attribute.mapped).length
    cls.sourceTables = Array.from(new Set(cls.attributes.flatMap(attribute => attribute.sources.map(source => source.tableName))))
    cls.sourceTableCount = cls.sourceTables.length
  }

  const fieldCount = tables.reduce((sum, table) => sum + table.fields.length, 0)
  const mappedFieldCount = tables.reduce((sum, table) => sum + table.mappedFieldCount, 0)
  const ignoredFieldCount = tables.reduce((sum, table) => sum + table.ignoredFieldCount, 0)
  const attributeCount = classes.reduce((sum, cls) => sum + cls.attributes.length, 0)
  const mappedAttributeCount = classes.reduce((sum, cls) => sum + cls.mappedAttributeCount, 0)

  return {
    ...dataset,
    tables,
    classes,
    summary: {
      tableCount: tables.length,
      fieldCount,
      mappedFieldCount,
      ignoredFieldCount,
      unmappedFieldCount: fieldCount - mappedFieldCount - ignoredFieldCount,
      objectCount: classes.length,
      attributeCount,
      mappedAttributeCount,
      coverageRate: fieldCount ? Math.round((mappedFieldCount / fieldCount) * 1000) / 10 : 0,
      relationCount: dataset.relationships.length,
    },
    classIndex,
    attributeMap,
  }
}

/* ------------------------------------------------------------------ */
/* 演示数据：接口不可用 / 未指定项目时兜底（结构完整，能完整演示交互）   */
/* ------------------------------------------------------------------ */

const DEMO_DS_ID = 9001
const DEMO_CLASS_ALIAS = {
  customer: '客户',
  contact: '联系人',
  opportunity: '商机',
  contract: '合同',
  product: '产品',
}

function demoColumns(rows = []) {
  return rows.map(([name, type, comment, displayName, isPrimaryKey, samples]) => ({
    name,
    type,
    comment,
    display_name: displayName || comment,
    primary_key: Boolean(isPrimaryKey),
    sample_values: samples || [],
  }))
}

function demoTableRows(columns = [], count = 3) {
  return Array.from({ length: count }, (_, index) => {
    const row = {}
    for (const column of columns) {
      const samples = column.sample_values || []
      row[column.name] = samples[index] ?? samples[samples.length - 1] ?? null
    }
    return row
  })
}

function createDemoRawData() {
  const customerColumns = demoColumns([
    ['id', 'int', '客户ID', '客户ID', true, [1, 2, 3]],
    ['customer_code', 'varchar(20)', '客户编码', '客户编码', false, ['CUS202401001', 'CUS202401002', 'CUS202402001']],
    ['company_name', 'varchar(100)', '公司名称', '公司名称', false, ['中鼎金融控股集团', '华星电子科技有限公司', '绿源食品集团']],
    ['short_name', 'varchar(50)', '简称', '简称', false, ['中鼎金控', '华星电子', '绿源食品']],
    ['credit_level', 'varchar(8)', '信用等级', '信用等级', false, ['A', 'B', 'B']],
    ['annual_revenue', 'decimal(18,2)', '年营收', '年营收', false, ['85000.00', '12000.00', '35000.00']],
    ['employee_count', 'int', '员工数', '员工数', false, [3200, 450, 1200]],
    ['province', 'varchar(20)', '省份', '省份', false, ['北京', '广东', '山东']],
    ['city', 'varchar(20)', '城市', '城市', false, ['北京', '深圳', '济南']],
    ['phone', 'varchar(30)', '电话', '电话', false, ['010-65881234', '0755-86543210', '0531-88991234']],
    ['status', 'varchar(20)', '状态', '状态', false, ['ACTIVE', 'ACTIVE', 'POTENTIAL']],
    ['created_at', 'datetime', '创建时间', '创建时间', false, ['2024-01-15 09:30:00', '2024-01-20 14:00:00', '2024-02-05 10:15:00']],
  ])
  const contactColumns = demoColumns([
    ['id', 'int', '联系人ID', '联系人ID', true, [11, 12, 13]],
    ['customer_id', 'int', '客户ID', '客户ID', false, [1, 2, 3]],
    ['name', 'varchar(50)', '姓名', '姓名', false, ['赵总', '钱经理', '孙董']],
    ['title', 'varchar(50)', '职位', '职位', false, ['董事长', '采购经理', '总经理']],
    ['phone', 'varchar(30)', '手机', '手机', false, ['13800001111', '13800002222', '13800003333']],
    ['email', 'varchar(100)', '邮箱', '邮箱', false, ['zhao@zd.com', 'qian@hx.com', 'sun@ly.com']],
    ['is_primary', 'tinyint(1)', '是否主联系人', '是否主联系人', false, [1, 1, 0]],
  ])
  const opportunityColumns = demoColumns([
    ['id', 'int', '商机ID', '商机ID', true, [101, 102, 103]],
    ['customer_id', 'int', '客户ID', '客户ID', false, [1, 2, 3]],
    ['opportunity_name', 'varchar(100)', '商机名称', '商机名称', false, ['中鼎数据治理一期', '华星供应链改造', '绿源渠道拓展']],
    ['stage', 'varchar(30)', '阶段', '阶段', false, ['方案', '谈判', '线索']],
    ['amount', 'decimal(18,2)', '金额', '金额', false, ['1200000.00', '860000.00', '300000.00']],
    ['owner_id', 'int', '负责人', '负责人', false, [2, 2, 3]],
  ])
  const contractColumns = demoColumns([
    ['id', 'int', '合同ID', '合同ID', true, [201, 202, 203]],
    ['customer_id', 'int', '客户ID', '客户ID', false, [1, 2, 3]],
    ['contract_no', 'varchar(40)', '合同编号', '合同编号', false, ['HT2024-0001', 'HT2024-0002', 'HT2024-0003']],
    ['amount', 'decimal(18,2)', '合同金额', '合同金额', false, ['1200000.00', '860000.00', '300000.00']],
    ['start_date', 'date', '开始日期', '开始日期', false, ['2024-02-01', '2024-03-15', '2024-04-01']],
    ['status', 'varchar(20)', '状态', '状态', false, ['SIGNED', 'DRAFT', 'SIGNED']],
  ])
  const productColumns = demoColumns([
    ['id', 'int', '产品ID', '产品ID', true, [301, 302, 303]],
    ['product_code', 'varchar(40)', '产品编码', '产品编码', false, ['PRD-001', 'PRD-002', 'PRD-003']],
    ['product_name', 'varchar(100)', '产品名称', '产品名称', false, ['数据治理平台', '主数据管理', '数据质量套件']],
    ['category', 'varchar(40)', '分类', '分类', false, ['平台', '平台', '套件']],
    ['price', 'decimal(18,2)', '单价', '单价', false, ['680000.00', '450000.00', '260000.00']],
    ['status', 'varchar(20)', '状态', '状态', false, ['ON_SALE', 'ON_SALE', 'OFF_SALE']],
  ])
  const legacyColumns = demoColumns([
    ['id', 'int', '主键', '主键', true, [1, 2]],
    ['dict_type', 'varchar(40)', '字典类型', '字典类型', false, ['customer_level', 'customer_level']],
    ['dict_value', 'varchar(40)', '字典值', '字典值', false, ['A', 'B']],
  ])

  const rawTables = [
    { table_name: 'crm_customer', table_comment: '客户主表', row_count: 128, columns: customerColumns },
    { table_name: 'crm_contact', table_comment: '联系人表', row_count: 356, columns: contactColumns },
    { table_name: 'crm_opportunity', table_comment: '商机表', row_count: 86, columns: opportunityColumns },
    { table_name: 'crm_contract', table_comment: '合同表', row_count: 64, columns: contractColumns },
    { table_name: 'crm_product', table_comment: '产品目录表', row_count: 24, columns: productColumns },
    { table_name: 'crm_customer_level', table_comment: '客户等级字典表', row_count: 6, columns: legacyColumns },
  ]

  const previewsByTable = {}
  for (const table of rawTables) {
    const rows = demoTableRows(table.columns, 3)
    previewsByTable[tableKeyOf(DEMO_DS_ID, table.table_name)] = {
      columns: table.columns.map(column => column.name),
      rows,
    }
  }

  const model = {
    domains: [
      { id: 'sales', name_zh: '销售管理', color: '#3B82F6', description: '客户、联系人、商机与合同的销售全流程' },
      { id: 'master_org', name_zh: '主数据', color: '#10B981', description: '跨业务复用的产品目录' },
    ],
    classes: [
      {
        class_name: 'customer',
        class_alias: '客户',
        domain: 'sales',
        description: '客户是销售、商机与合同的核心归属对象，具有独立身份和完整生命周期。',
        attributes: [
          { name: 'id', alias: '客户ID', type: 'int', is_primary_key: true, description: '客户在系统中的唯一标识。' },
          { name: 'customer_code', alias: '客户编码', type: 'varchar', description: '客户的业务编码，格式为 CUS+年月+序号。' },
          { name: 'company_name', alias: '公司名称', type: 'varchar', description: '客户公司的法定全称。' },
          { name: 'short_name', alias: '简称', type: 'varchar', description: '客户公司的常用简称。' },
          { name: 'credit_level', alias: '信用等级', type: 'varchar', description: '客户信用评级。' },
          { name: 'annual_revenue', alias: '年营收', type: 'decimal', description: '客户年营业收入（万元）。' },
          { name: 'employee_count', alias: '员工数', type: 'int', description: '客户员工规模。' },
          { name: 'province', alias: '省份', type: 'varchar', description: '客户所在省份。' },
          { name: 'city', alias: '城市', type: 'varchar', description: '客户所在城市。' },
          { name: 'phone', alias: '电话', type: 'varchar', description: '客户主联系电话。' },
          { name: 'status', alias: '状态', type: 'varchar', description: '客户生命周期状态。' },
          { name: 'created_at', alias: '创建时间', type: 'datetime', description: '客户记录创建时间。' },
        ],
      },
      {
        class_name: 'contact',
        class_alias: '联系人',
        domain: 'sales',
        description: '客户企业下的联系人，具有职务角色与联系方式，归属客户。',
        attributes: [
          { name: 'id', alias: '联系人ID', type: 'int', is_primary_key: true, description: '联系人唯一标识。' },
          { name: 'customer_id', alias: '所属客户', type: 'int', is_foreign_key: true, description: '联系人所属的客户。' },
          { name: 'name', alias: '姓名', type: 'varchar', description: '联系人姓名。' },
          { name: 'title', alias: '职位', type: 'varchar', description: '联系人在客户企业中的职位。' },
          { name: 'phone', alias: '手机', type: 'varchar', description: '联系人手机号。' },
          { name: 'email', alias: '邮箱', type: 'varchar', description: '联系人邮箱。' },
          { name: 'is_primary', alias: '是否主联系人', type: 'tinyint', description: '是否客户的主联系人。' },
        ],
      },
      {
        class_name: 'opportunity',
        class_alias: '商机',
        domain: 'sales',
        description: '销售过程中的商机，具有独立身份和多阶段推进生命周期，关联客户与负责人。',
        attributes: [
          { name: 'id', alias: '商机ID', type: 'int', is_primary_key: true, description: '商机唯一标识。' },
          { name: 'customer_id', alias: '所属客户', type: 'int', is_foreign_key: true, description: '商机归属客户。' },
          { name: 'opportunity_name', alias: '商机名称', type: 'varchar', description: '商机的业务名称。' },
          { name: 'stage', alias: '阶段', type: 'varchar', description: '商机当前销售阶段。' },
          { name: 'amount', alias: '金额', type: 'decimal', description: '商机预计成交金额。' },
          { name: 'owner_id', alias: '负责人', type: 'int', description: '商机负责人（销售）。' },
        ],
      },
      {
        class_name: 'contract',
        class_alias: '合同',
        domain: 'sales',
        description: '与客户签订的合同，具有独立身份和签署/履约生命周期，关联订单与客户。',
        attributes: [
          { name: 'id', alias: '合同ID', type: 'int', is_primary_key: true, description: '合同唯一标识。' },
          { name: 'customer_id', alias: '所属客户', type: 'int', is_foreign_key: true, description: '合同签约客户。' },
          { name: 'contract_no', alias: '合同编号', type: 'varchar', description: '合同业务编号。' },
          { name: 'amount', alias: '合同金额', type: 'decimal', description: '合同总金额。' },
          { name: 'start_date', alias: '开始日期', type: 'date', description: '合同生效日期。' },
          { name: 'status', alias: '状态', type: 'varchar', description: '合同签署状态。' },
        ],
      },
      {
        class_name: 'product',
        class_alias: '产品',
        domain: 'master_org',
        description: '产品目录主数据，被商机、报价和订单复用，具有独立维护价值。',
        attributes: [
          { name: 'id', alias: '产品ID', type: 'int', is_primary_key: true, description: '产品唯一标识。' },
          { name: 'product_code', alias: '产品编码', type: 'varchar', description: '产品业务编码。' },
          { name: 'product_name', alias: '产品名称', type: 'varchar', description: '产品名称。' },
          { name: 'category', alias: '分类', type: 'varchar', description: '产品分类。' },
          { name: 'price', alias: '单价', type: 'decimal', description: '产品标准单价。' },
          { name: 'status', alias: '状态', type: 'varchar', description: '产品上下架状态。' },
        ],
      },
    ],
    relationships: [
      { id: 'rel_customer_contact', name: '拥有联系人', source_class: 'customer', target_class: 'contact' },
      { id: 'rel_customer_opportunity', name: '拥有商机', source_class: 'customer', target_class: 'opportunity' },
      { id: 'rel_customer_contract', name: '签订合同', source_class: 'customer', target_class: 'contract' },
      { id: 'rel_contract_product', name: '包含产品', source_class: 'contract', target_class: 'product' },
    ],
  }

  const mapTypes = ['identity', 'direct', 'direct', 'direct', 'direct', 'direct', 'direct', 'direct', 'direct', 'direct', 'direct', 'direct']
  const mappingDefinitions = []
  const pushMapping = (tableName, fieldName, className, attributeName, mappingType) => {
    mappingDefinitions.push({
      id: `demo_${tableName}_${fieldName}`,
      source: { datasource_id: DEMO_DS_ID, table_name: tableName, field_name: fieldName },
      source_fields: [{ datasource_id: DEMO_DS_ID, table_name: tableName, field_name: fieldName }],
      target: {
        class_name: className,
        class_alias: DEMO_CLASS_ALIAS[className] || className,
        attribute_name: attributeName,
        attribute_alias: '',
      },
      semantic_mapping: {
        mapping_type: mappingType,
        confidence: mappingType === 'identity' ? 0.98 : 0.9,
        reasoning_summary: mappingType === 'identity'
          ? '对象身份规则生成的稳定主键映射'
          : '按字段语义与类型直接映射',
      },
      status: 'mapped',
    })
  }
  const demoMapTable = (tableName, className, pairs) => {
    pairs.forEach(([field, attr], index) => {
      pushMapping(tableName, field, className, attr, index === 0 ? 'identity' : 'direct')
    })
  }
  demoMapTable('crm_customer', 'customer', [
    ['id', 'id'], ['customer_code', 'customer_code'], ['company_name', 'company_name'],
    ['short_name', 'short_name'], ['credit_level', 'credit_level'], ['annual_revenue', 'annual_revenue'],
    ['employee_count', 'employee_count'], ['province', 'province'], ['city', 'city'],
    ['phone', 'phone'], ['status', 'status'], ['created_at', 'created_at'],
  ])
  demoMapTable('crm_contact', 'contact', [
    ['id', 'id'], ['customer_id', 'customer_id'], ['name', 'name'], ['title', 'title'],
    ['phone', 'phone'], ['email', 'email'], ['is_primary', 'is_primary'],
  ])
  demoMapTable('crm_opportunity', 'opportunity', [
    ['id', 'id'], ['customer_id', 'customer_id'], ['opportunity_name', 'opportunity_name'],
    ['stage', 'stage'], ['amount', 'amount'], ['owner_id', 'owner_id'],
  ])
  demoMapTable('crm_contract', 'contract', [
    ['id', 'id'], ['customer_id', 'customer_id'], ['contract_no', 'contract_no'],
    ['amount', 'amount'], ['start_date', 'start_date'], ['status', 'status'],
  ])
  demoMapTable('crm_product', 'product', [
    ['id', 'id'], ['product_code', 'product_code'], ['product_name', 'product_name'],
    ['category', 'category'], ['price', 'price'], ['status', 'status'],
  ])
  // 字典表整表忽略：正好演示「已忽略」这一种处置
  legacyColumns.forEach(column => {
    mappingDefinitions.push({
      id: `demo_ignore_${column.name}`,
      source: { datasource_id: DEMO_DS_ID, table_name: 'crm_customer_level', field_name: column.name },
      source_fields: [{ datasource_id: DEMO_DS_ID, table_name: 'crm_customer_level', field_name: column.name }],
      target: { class_name: '', attribute_name: '' },
      semantic_mapping: {
        mapping_type: 'field_ignore',
        confidence: 1,
        reasoning_summary: '客户等级字典表属于参考数据，不进入本体对象属性化',
      },
      status: 'ignored',
    })
  })

  return {
    projectId: 0,
    projectName: '演示项目 · CRM 销售',
    sources: [{ id: DEMO_DS_ID, name: 'crm_demo (MySQL)', type: 'mysql' }],
    tablesBySource: new Map([[DEMO_DS_ID, rawTables]]),
    previewsByTable,
    model,
    mappingDefinitions,
  }
}

/** 内置演示数据集（每次新建一份，避免调用方改动互相污染）。 */
export function createDemoDataset() {
  const dataset = buildPrototypeDataset(createDemoRawData())
  return { ...dataset, demo: true }
}

/* ------------------------------------------------------------------ */
/* 真实项目加载                                                        */
/* ------------------------------------------------------------------ */

/**
 * 按需拉取一张表的样例数据（原型只用于展示样例值）。
 * 注意：不抛错，失败时返回空样例，原型不能因为样例接口慢/不可用而白屏。
 */
export async function fetchTablePreview(datasourceId, projectId, { tableName = '', tableRef = '', schemaName = '' } = {}) {
  if (!datasourceId || !tableName) return { columns: [], rows: [] }
  try {
    const client = (await import('@/api')).default
    const response = await client.dataAccess.previewData(datasourceId, {
      project_id: projectId,
      table_name: tableName,
      table_ref: tableRef || undefined,
      schema_name: schemaName || undefined,
      limit: PROTOTYPE_SAMPLE_ROW_LIMIT,
    })
    const payload = response?.data && (response.data.columns || response.data.rows) ? response.data : response
    return {
      columns: Array.isArray(payload?.columns) ? payload.columns : [],
      rows: Array.isArray(payload?.rows) ? payload.rows : [],
    }
  } catch (error) {
    return { columns: [], rows: [] }
  }
}

/**
 * 后台预取样例：只取「有映射的表」前 N 张（没有映射时取前几张），避免 100+ 表项目打开原型等半分钟。
 * 每取到一张就回调，宿主就地补样例；不阻塞首屏。
 */
export async function prefetchTableSamples(dataset, projectId, { limit = 10, concurrency = 3, onTableSamples } = {}) {
  if (!dataset?.tables?.length) return 0
  const mapped = dataset.tables.filter(table => table.mappedFieldCount > 0)
  const targets = (mapped.length ? mapped : dataset.tables).slice(0, limit)
  let cursor = 0
  let done = 0
  const workers = Array.from({ length: Math.min(concurrency, targets.length) }, async () => {
    while (cursor < targets.length) {
      const table = targets[cursor]
      cursor += 1
      const preview = await fetchTablePreview(table.datasourceId, projectId, {
        tableName: table.tableName,
        tableRef: table.tableRef,
        schemaName: table.schemaName,
      })
      done += 1
      onTableSamples?.(table.key, preview, done, targets.length)
    }
  })
  await Promise.all(workers)
  return targets.length
}

/**
 * 加载真实项目数据；有效项目始终只返回真实数据或抛出接口错误。
 * @param {number|string} projectId
 * @param {{ onProgress?: (text: string) => void, apiClient?: object }} options
 */
export async function loadPrototypeDataset(projectId, options = {}) {
  const onProgress = options.onProgress
  const client = options.apiClient || (await import('@/api')).default
  const numericProjectId = Number(projectId || 0)
  if (!numericProjectId) {
    return { dataset: createDemoDataset(), demo: true, reason: '未指定项目，使用内置演示数据' }
  }

  onProgress?.('读取项目与数据来源…')
  const [projectResponse, sourcesResponse] = await Promise.all([
    client.projects.get(numericProjectId),
    client.dataAccess.listSources({ project_id: numericProjectId }),
  ])
  const project = unwrapObject(projectResponse)
  const sources = unwrapList(sourcesResponse, 'sources').map(source => ({
    id: Number(source.id || 0),
    name: text(source.name || `数据来源 ${source.id}`),
    type: text(source.type || ''),
  })).filter(source => source.id)

  onProgress?.('读取数据来源表结构…')
  const tablesBySource = new Map()
  await Promise.all(sources.map(async source => {
    const response = await client.dataAccess.fetchSchemas(source.id, numericProjectId)
    tablesBySource.set(source.id, unwrapList(response, 'tables'))
  }))

  onProgress?.('读取本体对象与属性…')
  let model = {}
  let mappingDefinitions = []
  const models = unwrapList(await client.ontology.listModels(numericProjectId))
  const modelId = Number(models[0]?.id || 0)
  if (modelId) {
    const rawModel = unwrapObject(await client.ontology.getModel(numericProjectId, modelId))
    model = rawModel.model_json || rawModel.graph || rawModel || {}
    const mappingResponse = await client.ontology.getMappingDefinitions(numericProjectId, modelId)
    mappingDefinitions = unwrapList(mappingResponse, 'mapping_definitions')
  }

  onProgress?.('装配画布与字段映射…')
  // 样例不阻塞首屏：先出画布，宿主再调 `prefetchTableSamples` 后台补样例（见组件）。
  const dataset = buildPrototypeDataset({
    projectId: numericProjectId,
    projectName: text(project.name || project.project_name || `项目 ${numericProjectId}`),
    sources,
    tablesBySource,
    previewsByTable: {},
    model,
    mappingDefinitions,
  })
  return { dataset, demo: false, reason: '' }
}

