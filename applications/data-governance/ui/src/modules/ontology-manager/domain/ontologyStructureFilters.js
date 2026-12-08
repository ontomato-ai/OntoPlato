import { t } from '@/i18n'
const CARDINALITY_ALIASES = {
  '1:1': 'one_to_one',
  '1..1': 'one_to_one',
  'one_to_one': 'one_to_one',
  'one-to-one': 'one_to_one',
  '一对一': 'one_to_one',
  '1:n': 'one_to_many',
  '1..n': 'one_to_many',
  'one_to_many': 'one_to_many',
  'one-to-many': 'one_to_many',
  '一对多': 'one_to_many',
  'n:1': 'many_to_one',
  'n..1': 'many_to_one',
  'many_to_one': 'many_to_one',
  'many-to-one': 'many_to_one',
  '多对一': 'many_to_one',
  'n:n': 'many_to_many',
  'n..n': 'many_to_many',
  'many_to_many': 'many_to_many',
  'many-to-many': 'many_to_many',
  '多对多': 'many_to_many',
}

const DIRECTION_ALIASES = {
  forward: 'forward',
  normal: 'forward',
  正向: 'forward',
  reverse: 'reverse',
  reversed: 'reverse',
  反向: 'reverse',
  bidirectional: 'bidirectional',
  双向: 'bidirectional',
}

const CARDINALITY_LABELS = {
  one_to_one: t('一对一'),
  one_to_many: t('一对多'),
  many_to_one: t('多对一'),
  many_to_many: t('多对多'),
}

const DIRECTION_LABELS = {
  forward: t('正向'),
  reverse: t('反向'),
  bidirectional: t('双向'),
}

function text(value) {
  return String(value ?? '').trim()
}

function token(value) {
  return text(value).toLowerCase().replace(/\s+/g, '_')
}

export function normalizeRelationCardinality(...values) {
  const raw = text(values.find(value => text(value)))
  if (!raw) return ''
  return CARDINALITY_ALIASES[raw] || CARDINALITY_ALIASES[token(raw)] || raw
}

export function normalizeRelationDirection(...values) {
  const raw = text(values.find(value => text(value)))
  if (!raw) return ''
  return DIRECTION_ALIASES[raw] || DIRECTION_ALIASES[token(raw)] || raw
}

export function relationCardinalityLabel(...values) {
  const normalized = normalizeRelationCardinality(...values)
  return CARDINALITY_LABELS[normalized] || normalized || t('待补充')
}

export function relationDirectionLabel(...values) {
  const normalized = normalizeRelationDirection(...values)
  return DIRECTION_LABELS[normalized] || normalized || t('待补充')
}

function rowDomainKeys(row = {}, objectsByKey) {
  const directFields = [
    ['domainKey', row.domainKey],
    ['domain_key', row.domain_key],
    ['objectDomainKey', row.objectDomainKey],
    ['object_domain_key', row.object_domain_key],
    ['sourceDomainKey', row.sourceDomainKey],
    ['source_domain_key', row.source_domain_key],
    ['targetDomainKey', row.targetDomainKey],
    ['target_domain_key', row.target_domain_key],
  ]
  const direct = [
    ...directFields.map(([, value]) => value),
    row.source?.domainKey,
    row.source?.domain_key,
    row.target?.domainKey,
    row.target?.domain_key,
  ]
    .map(text)
    .filter(Boolean)
  if (direct.length) return direct
  if (directFields.some(([key]) => Object.prototype.hasOwnProperty.call(row, key))) {
    return ['__unassigned__']
  }
  const keys = [row.sourceObjectKey, row.targetObjectKey, row.objectKey]
    .map(text)
    .filter(Boolean)
  return keys.flatMap(key => {
    const object = objectsByKey.get(key)
    if (!object) return []
    const domain = text(object.domainKey || object.domain_key)
    return [domain || (object.domainKey !== undefined || object.domain_key !== undefined ? '__unassigned__' : '')]
      .filter(Boolean)
  })
}

function descendantKeys(domains, selectedKey) {
  const selected = text(selectedKey)
  if (!selected || selected === 'all') return null
  const rows = Array.isArray(domains) ? domains : []
  const keys = new Set([selected])
  let changed = true
  while (changed) {
    changed = false
    for (const domain of rows) {
      const key = text(domain?.key || domain?.domain_key)
      const parent = text(domain?.parentKey || domain?.parent_domain_key)
      if (key && parent && keys.has(parent) && !keys.has(key)) {
        keys.add(key)
        changed = true
      }
    }
  }
  return keys
}

function includesTerm(row, resource, search) {
  const term = text(search).toLowerCase()
  if (!term) return true
  const fields = resource === 'domains'
    ? [row.name, row.title, row.hierarchyPath, row.hierarchy_path, row.description]
    : resource === 'objects'
      ? [row.name, row.key, row.entity_key, row.domainName, row.domain_name, row.description]
      : resource === 'attributes'
        ? [row.name, row.key, row.attr_key, row.objectName, row.object_name, row.description, row.dataType, row.data_type]
        : [row.name, row.key, row.relationship_key, row.sourceObjectName, row.targetObjectName, row.description, row.cardinality, row.direction]
  return fields.some(value => text(value).toLowerCase().includes(term))
}

export function filterStructureRows({
  resource,
  rows = [],
  domains = [],
  objects = [],
  search = '',
  domainKey = 'all',
  objectKey = 'all',
  sourceObjectKey = 'all',
  targetObjectKey = 'all',
  cardinality = 'all',
  direction = 'all',
} = {}) {
  const sourceRows = Array.isArray(rows) ? rows : []
  const objectsByKey = new Map((Array.isArray(objects) ? objects : []).map(item => [text(item.key || item.entity_key), item]))
  const scopedDomains = descendantKeys(domains, domainKey)
  return sourceRows.filter(row => {
    if (!includesTerm(row, resource, search)) return false
    if (scopedDomains) {
      const rowDomains = rowDomainKeys(row, objectsByKey)
      if (!rowDomains.some(key => scopedDomains.has(key))) return false
    }
    if (resource === 'attributes' && text(objectKey) && objectKey !== 'all' && text(row.objectKey || row.object_key) !== text(objectKey)) return false
    if (resource === 'relations') {
      if (text(sourceObjectKey) && sourceObjectKey !== 'all' && text(row.sourceObjectKey || row.source_entity_key) !== text(sourceObjectKey)) return false
      if (text(targetObjectKey) && targetObjectKey !== 'all' && text(row.targetObjectKey || row.target_entity_key) !== text(targetObjectKey)) return false
      const rowCardinality = normalizeRelationCardinality(
        row.cardinality,
        row.relation_type,
        row.relationship_cardinality,
        row.relationship_rule?.cardinality,
        row.raw?.cardinality,
      )
      const rowDirection = normalizeRelationDirection(
        row.direction,
        row.relation_direction,
        row.relationship_direction,
        row.relationship_rule?.direction,
        row.raw?.direction,
      )
      if (cardinality === 'missing' ? rowCardinality : (
        text(cardinality) && cardinality !== 'all' && rowCardinality !== normalizeRelationCardinality(cardinality)
      )) return false
      if (direction === 'missing' ? rowDirection : (
        text(direction) && direction !== 'all' && rowDirection !== normalizeRelationDirection(direction)
      )) return false
    }
    return true
  })
}
