import {
  normalizeRelationCardinality,
  normalizeRelationDirection,
} from './ontologyStructureFilters.js'
import { t } from '@/i18n'


function unwrapApiData(response) {
  let value = response
  for (let index = 0; index < 2; index += 1) {
    if (!value || typeof value !== 'object' || Array.isArray(value) || !Object.prototype.hasOwnProperty.call(value, 'data')) {
      break
    }
    value = value.data
  }
  return value ?? {}
}

function asArray(value, keys = []) {
  const normalized = unwrapApiData(value)
  if (Array.isArray(normalized)) return normalized
  if (!normalized || typeof normalized !== 'object') return []
  for (const key of keys) {
    if (Array.isArray(normalized[key])) return normalized[key]
  }
  return []
}

function stringValue(...values) {
  return values.find(value => value !== undefined && value !== null && String(value).trim() !== '') || ''
}

function isTrue(value) {
  return value === true || value === 1 || value === '1' || value === 'true'
}

function normalizeStatus(value) {
  return String(value || '').trim().toLowerCase()
}

function entityKey(entity = {}) {
  return stringValue(entity.entity_key, entity.class_name, entity.object_key, entity.name_en, entity.name)
}

function attributeKey(attribute = {}) {
  return stringValue(attribute.attribute_key, attribute.property_key, attribute.attr_name, attribute.name_en, attribute.name)
}

function domainKey(domain = {}) {
  return stringValue(domain.domain_key, domain.key, domain.id)
}

function domainParentReference(domain = {}) {
  const parent = stringValue(
    domain.parent_domain_key,
    domain.parentDomainKey,
    domain.parent_domain_id,
    domain.parentDomainId,
  )
  if (parent) return parent
  if (!domain.parent_domain && !domain.parentDomain) return ''
  const parentDomain = domain.parent_domain || domain.parentDomain
  return typeof parentDomain === 'object'
    ? domainKey(parentDomain)
    : stringValue(parentDomain)
}

function sourceFieldRefs(item = {}) {
  const refs = item.source_field_refs || item.source_fields || item.lineage?.source_field_refs || []
  if (Array.isArray(refs)) return refs
  if (!refs || typeof refs !== 'object') return []
  // Structured ontology attributes use both the legacy array form and the
  // persisted `{ fields: [...] }` / single-field object forms.
  if (Array.isArray(refs.fields)) return refs.fields
  if (
    refs.field_name
    || refs.field
    || refs.column_name
    || refs.column
    || refs.table_name
    || refs.table
    || refs.source_table
  ) return [refs]
  return []
}

function normalizeAttribute(attribute = {}, object = {}, index = 0) {
  return {
    ...attribute,
    key: attributeKey(attribute) || `${object.key}_attribute_${index + 1}`,
    name: stringValue(
      attribute.name_zh,
      attribute.display_name,
      attribute.name_en,
      attribute.name,
      attributeKey(attribute),
    ),
    objectKey: object.key,
    objectName: object.name,
    dataType: stringValue(attribute.data_type, attribute.value_type, attribute.type),
    isIdentity: isTrue(attribute.is_identity) || isTrue(attribute.identity) || isTrue(attribute.is_primary_key),
    sourceFieldRefs: sourceFieldRefs(attribute),
  }
}

export function selectManagedOntology(models, selectedOntologyId = null) {
  const items = asArray(models, ['items', 'models', 'ontologies'])
  const selected = items.find(item => String(item?.id) === String(selectedOntologyId))
  if (selected) return selected
  return items.find(item => normalizeStatus(item?.status) === 'draft') || items[0] || null
}

function buildObjects(snapshot) {
  const domains = asArray(snapshot?.domains, ['items'])
  const domainsByKey = new Map(domains.map(domain => [domainKey(domain), domain]))
  const classes = asArray(snapshot?.classes || snapshot?.entities || snapshot?.objects, ['items'])
  const topLevelAttributes = asArray(snapshot?.attributes, ['items'])

  return classes.map((item, index) => {
    const key = entityKey(item) || `object_${index + 1}`
    const rawDomainKey = stringValue(item.domain_key, item.domain?.domain_key, item.domain_id)
    const domain = domainsByKey.get(rawDomainKey)
    const attributes = asArray(item.attributes || item.properties, ['items'])
    const linkedAttributes = attributes.length
      ? attributes
      : topLevelAttributes.filter(attribute => String(stringValue(
        attribute.entity_key,
        attribute.class_name,
        attribute.object_key,
        attribute.entity_id,
      )) === String(key))
    const objectBase = {
      ...item,
      key,
      name: stringValue(item.name_zh, item.display_name, item.name_en, item.name, key),
    }
    const normalizedAttributes = linkedAttributes.map((attribute, attributeIndex) => (
      normalizeAttribute(attribute, objectBase, attributeIndex)
    ))
    const identityAttributeKeys = normalizedAttributes
      .filter(attribute => attribute.isIdentity)
      .map(attribute => attribute.key)
      .filter(Boolean)

    return {
      ...objectBase,
      description: stringValue(item.description, item.definition),
      domainKey: rawDomainKey,
      domainName: stringValue(domain?.name_zh, domain?.name, item.domain_name, t('未分域')),
      attributeCount: linkedAttributes.length,
      identityAttributeKeys,
      attributes: normalizedAttributes,
    }
  })
}

function buildAttributes(objects) {
  return objects.flatMap(object => object.attributes)
}

function buildRelations(snapshot, objects) {
  const objectNames = new Map(objects.map(item => [item.key, item.name]))
  const relationships = asArray(snapshot?.relationships || snapshot?.relations, ['items'])
  return relationships.map((item, index) => {
    const sourceObjectKey = stringValue(item.from_class, item.source_entity_key, item.source, item.source_class)
    const targetObjectKey = stringValue(item.to_class, item.target_entity_key, item.target, item.target_class)
    return {
      ...item,
      key: stringValue(item.relationship_key, item.edge_name, item.name, `relation_${index + 1}`),
      name: stringValue(item.edge_alias, item.name_zh, item.edge_name, item.name, t('关系 {0}', [index + 1])),
      sourceObjectKey,
      sourceObjectName: objectNames.get(sourceObjectKey) || sourceObjectKey,
      targetObjectKey,
      targetObjectName: objectNames.get(targetObjectKey) || targetObjectKey,
      cardinality: normalizeRelationCardinality(
        item.cardinality,
        item.relation_cardinality,
        item.relation_type,
        item.relationship_rule?.cardinality,
        item.raw?.cardinality,
      ),
      direction: normalizeRelationDirection(
        item.direction,
        item.relation_direction,
        item.relationship_direction,
        item.relationship_rule?.direction,
        item.raw?.direction,
      ),
      sourceFieldRefs: sourceFieldRefs(item),
    }
  })
}

function knowledgeReferenceKey(targetType, targetKey) {
  return `${String(targetType || '').trim().toLowerCase()}:${String(targetKey || '').trim().toLowerCase()}`
}

function attachKnowledgeReferences(objects, relations, references) {
  const byTarget = new Map()
  for (const reference of asArray(references, ['items'])) {
    const key = knowledgeReferenceKey(reference.target_type, reference.target_key)
    if (!key || key === ':') continue
    const rows = byTarget.get(key) || []
    rows.push({
      ...reference,
      knowledgeLabel: stringValue(reference.knowledge_label, reference.knowledgeLabel, t('{0} #{1}', [reference.knowledge_type || t('知识资产'), reference.knowledge_id || '-'])),
    })
    byTarget.set(key, rows)
  }
  const attachedObjects = objects.map(object => ({
    ...object,
    knowledgeReferences: byTarget.get(knowledgeReferenceKey('object', object.key)) || [],
    attributes: object.attributes.map(attribute => ({
      ...attribute,
      knowledgeReferences: byTarget.get(knowledgeReferenceKey('attribute', `${object.key}.${attribute.key}`)) || [],
    })),
  }))
  const attachedRelations = relations.map(relation => ({
    ...relation,
    knowledgeReferences: byTarget.get(knowledgeReferenceKey('relation', relation.key))
      || byTarget.get(knowledgeReferenceKey('relationship', relation.key))
      || [],
  }))
  return { objects: attachedObjects, relations: attachedRelations }
}

function normalizeCapability(items, kind, keyFields) {
  return items.map((item, index) => ({
    ...item,
    kind,
    key: stringValue(...keyFields.map(field => item?.[field]), `${kind}_${index + 1}`),
    name: stringValue(item?.display_name, item?.name, item?.title, ...keyFields.map(field => item?.[field])),
    description: stringValue(item?.description, item?.summary),
  }))
}

function mappingItems(value) {
  return asArray(value, ['mapping_definitions', 'field_mappings', 'definitions', 'items'])
}

function mappingObjectKey(mapping = {}) {
  return stringValue(
    mapping.target_class,
    mapping.target_entity_key,
    mapping.target_object,
    mapping.entity_key,
    mapping.target?.entity_key,
    mapping.target?.class_name,
  )
}

function buildObjectAssetCounts(objects, relations, mappings) {
  return objects.map(object => ({
    ...object,
    relationCount: relations.filter(item => (
      String(item.sourceObjectKey) === String(object.key)
      || String(item.targetObjectKey) === String(object.key)
    )).length,
    mappingCount: mappings.filter(item => String(mappingObjectKey(item)) === String(object.key)).length,
  }))
}

function buildDomains(snapshot, objects, relations) {
  const rawDomains = asArray(snapshot?.domains, ['items'])
  const objectByDomain = new Map()
  for (const object of objects) {
    const key = String(object.domainKey || '').trim()
    if (!key) continue
    objectByDomain.set(key, (objectByDomain.get(key) || 0) + 1)
  }
  const domainRows = rawDomains.map((domain, index) => {
    const key = domainKey(domain) || `domain_${index + 1}`
    const objectCount = objectByDomain.get(String(key)) || 0
    const relationCount = relations.filter(item => {
      const source = objects.find(object => String(object.key) === String(item.sourceObjectKey))
      const target = objects.find(object => String(object.key) === String(item.targetObjectKey))
      return String(source?.domainKey || '') === String(key) || String(target?.domainKey || '') === String(key)
    }).length
    return {
      ...domain,
      key,
      name: stringValue(domain.name_zh, domain.display_name, domain.name, domain.name_en, key),
      description: stringValue(domain.description, domain.definition),
      color: stringValue(domain.color, '#6366f1'),
      objectCount,
      relationCount,
      sortOrder: Number(domain.sort_order || 0),
      sourceIndex: index,
      parentReference: domainParentReference(domain),
    }
  })
  const domainKeyByReference = new Map()
  for (const domain of domainRows) {
    for (const reference of [
      domain.key,
      domain.domain_key,
      domain.domain_id,
      domain.id,
      domain.name_en,
    ]) {
      const normalized = String(reference ?? '').trim()
      if (normalized) domainKeyByReference.set(normalized, domain.key)
    }
  }
  for (const domain of domainRows) {
    const parentKey = domainKeyByReference.get(String(domain.parentReference || '').trim()) || ''
    domain.parentKey = parentKey && parentKey !== domain.key ? parentKey : ''
  }
  const domainsByKey = new Map(domainRows.map(domain => [domain.key, domain]))
  const hierarchyPathFor = (domain, visited = new Set()) => {
    if (!domain || visited.has(domain.key)) return domain?.name || ''
    const nextVisited = new Set(visited)
    nextVisited.add(domain.key)
    const parent = domainsByKey.get(domain.parentKey)
    const parentPath = parent ? hierarchyPathFor(parent, nextVisited) : ''
    return parentPath ? `${parentPath} / ${domain.name}` : domain.name
  }
  for (const domain of domainRows) {
    domain.hierarchyPath = hierarchyPathFor(domain)
  }
  const unassignedCount = objects.filter(object => !String(object.domainKey || '').trim()).length
  if (unassignedCount) {
    domainRows.push({
      key: '__unassigned__',
      name: '未分域',
      description: t('尚未归属业务域的对象'),
      color: '#98a2b3',
      objectCount: unassignedCount,
      relationCount: relations.filter(item => {
        const source = objects.find(object => String(object.key) === String(item.sourceObjectKey))
        const target = objects.find(object => String(object.key) === String(item.targetObjectKey))
        return !String(source?.domainKey || '').trim() || !String(target?.domainKey || '').trim()
      }).length,
      sortOrder: Number.MAX_SAFE_INTEGER,
      sourceIndex: Number.MAX_SAFE_INTEGER,
      parentKey: '',
      hierarchyPath: t('未分域'),
      synthetic: true,
    })
  }
  const childrenByParentKey = new Map()
  for (const domain of domainRows) {
    if (!domain.parentKey) continue
    if (!childrenByParentKey.has(domain.parentKey)) childrenByParentKey.set(domain.parentKey, [])
    childrenByParentKey.get(domain.parentKey).push(domain)
  }
  const compareDomains = (left, right) => (
    left.sortOrder - right.sortOrder || left.sourceIndex - right.sourceIndex || String(left.name).localeCompare(String(right.name), 'zh-CN')
  )
  const orderedDomains = []
  const visitedKeys = new Set()
  const appendDomain = domain => {
    if (!domain || visitedKeys.has(domain.key)) return
    visitedKeys.add(domain.key)
    orderedDomains.push(domain)
    for (const child of (childrenByParentKey.get(domain.key) || []).sort(compareDomains)) {
      appendDomain(child)
    }
  }
  for (const domain of domainRows.filter(item => !item.parentKey).sort(compareDomains)) {
    appendDomain(domain)
  }
  for (const domain of domainRows.sort(compareDomains)) {
    appendDomain(domain)
  }
  return orderedDomains.map((domain) => {
    const normalized = { ...domain }
    delete normalized.parentReference
    delete normalized.sourceIndex
    return normalized
  })
}

function buildOverviewFromSnapshot({
  models = [],
  ontology = null,
  snapshot = {},
  mappings = [],
  bundles = [],
  revisions = [],
  releaseCandidates = [],
  versions = [],
  tools = [],
  skills = [],
  knowledgeReferences = [],
} = {}) {
  const baseObjects = buildObjects(snapshot)
  const baseRelations = buildRelations(snapshot, baseObjects)
  const { objects, relations } = attachKnowledgeReferences(
    baseObjects,
    baseRelations,
    knowledgeReferences,
  )
  const attributes = buildAttributes(objects)
  const domains = buildDomains(snapshot, objects, relations)
  const normalizedMappings = mappingItems(mappings)
  const objectsWithCounts = buildObjectAssetCounts(objects, relations, normalizedMappings)
  const revisionItems = asArray(revisions, ['revisions', 'items'])
  const candidates = asArray(releaseCandidates, ['candidates', 'items'])
  const versionItems = asArray(versions, ['versions', 'items'])
  const publishedVersions = versionItems.filter(item => {
    const kind = normalizeStatus(item?.release_kind)
    const snapshotType = normalizeStatus(item?.snapshot_type)
    const status = normalizeStatus(item?.status)
    return kind === 'published'
      || (!kind && snapshotType === 'published_release')
      || (!kind && !snapshotType && status === 'published')
  })
  const pendingReleaseCandidates = candidates.filter(item => ![
    'published', 'rejected', 'superseded', 'cancelled', 'canceled',
  ].includes(normalizeStatus(item?.status)))
  const toolItems = normalizeCapability(asArray(tools, ['tools', 'items']), 'tool', ['tool_key', 'key', 'name'])
  const skillItems = normalizeCapability(asArray(skills, ['skills', 'items']), 'skill', ['skill_key', 'key', 'name'])

  return {
    models: asArray(models, ['items', 'models', 'ontologies']),
    ontology,
    domains,
    objects: objectsWithCounts,
    attributes,
    relations,
    mappings: normalizedMappings,
    bundles: asArray(bundles, ['bundles', 'items']),
    revisions: revisionItems,
    releaseCandidates: candidates,
    versions: versionItems,
    stats: {
      objectCount: objects.length,
      attributeCount: attributes.length,
      relationshipCount: relations.length,
      mappingDefinitionCount: normalizedMappings.length,
      mappingBundleCount: asArray(bundles, ['bundles', 'items']).length,
      revisionCount: revisionItems.length,
      publishedVersionCount: publishedVersions.length,
      pendingReleaseCount: pendingReleaseCandidates.length,
    },
    lifecycle: {
      workingCopyStatus: ontology?.status || '',
      latestRevision: revisionItems[0] || null,
      latestPublishedVersion: publishedVersions[0] || null,
      pendingReleaseCandidates,
    },
    capabilities: {
      tools: toolItems,
      skills: skillItems,
    },
  }
}

export { filterOntologyObjects } from './ontologyManagerNavigation.js'

export function buildOntologySnapshotOverview({ ontology, snapshot, mappings = null } = {}) {
  const normalizedSnapshot = unwrapApiData(snapshot)
  return buildOverviewFromSnapshot({
    ontology,
    snapshot: normalizedSnapshot,
    mappings: mappings
      || normalizedSnapshot?.field_mappings
      || normalizedSnapshot?.mapping_definitions
      || normalizedSnapshot?.mappings
      || [],
  })
}

export function buildOntologyManagerOverview({
  models,
  selectedOntologyId = null,
  graph,
  mappingDefinitions,
  mappingBundles,
  revisions,
  releaseCandidates,
  versions,
  tools,
  skills,
  knowledgeReferences,
} = {}) {
  const modelItems = asArray(models, ['items', 'models', 'ontologies'])
  const ontology = selectManagedOntology(modelItems, selectedOntologyId)
  const snapshot = unwrapApiData(graph)
  return buildOverviewFromSnapshot({
    models: modelItems,
    ontology,
    snapshot,
    mappings: mappingDefinitions,
    bundles: mappingBundles,
    revisions,
    releaseCandidates,
    versions,
    tools,
    skills,
    knowledgeReferences,
  })
}
