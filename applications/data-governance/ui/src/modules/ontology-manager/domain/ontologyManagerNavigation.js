import { t } from '@/i18n'
function descendantDomainKeys(domains = [], rootKey = '') {
  const selected = String(rootKey || '').trim()
  if (!selected) return new Set()
  const keys = new Set([selected])
  let changed = true
  while (changed) {
    changed = false
    for (const domain of domains) {
      const key = String(domain?.key || '').trim()
      const parentKey = String(domain?.parentKey || '').trim()
      if (!key || keys.has(key) || !keys.has(parentKey)) continue
      keys.add(key)
      changed = true
    }
  }
  return keys
}

export function filterOntologyObjects(objects = [], domainKeyValue = 'all', domains = []) {
  const rows = Array.isArray(objects) ? objects : []
  const selected = String(domainKeyValue || 'all')
  if (!selected || selected === 'all') return rows
  if (selected === '__unassigned__') {
    const knownDomainKeys = new Set(
      domains
        .filter(domain => !domain?.synthetic)
        .map(domain => String(domain?.key || '').trim())
        .filter(Boolean),
    )
    return rows.filter(item => {
      const key = String(item?.domainKey || '').trim()
      return !key || (knownDomainKeys.size > 0 && !knownDomainKeys.has(key))
    })
  }
  const scopedDomainKeys = descendantDomainKeys(domains, selected)
  return rows.filter(item => scopedDomainKeys.has(String(item?.domainKey || '').trim()))
}

function createsDomainCycle(domain, domainsByKey) {
  const originKey = String(domain?.key || '')
  let currentKey = String(domain?.parentKey || '')
  const visited = new Set()
  while (currentKey && !visited.has(currentKey)) {
    if (currentKey === originKey) return true
    visited.add(currentKey)
    currentKey = String(domainsByKey.get(currentKey)?.parentKey || '')
  }
  return false
}

function navigationNodeMatches(node, search) {
  const normalized = String(search || '').trim().toLocaleLowerCase('zh-CN')
  if (!normalized) return true
  return [
    node.title,
    node.entityKey,
    node.hierarchyPath,
    node.subtitle,
  ].some(value => String(value || '').toLocaleLowerCase('zh-CN').includes(normalized))
}

function filterNavigationNode(node, search) {
  if (!String(search || '').trim()) return node
  if (navigationNodeMatches(node, search)) return node
  const children = (node.children || [])
    .map(child => filterNavigationNode(child, search))
    .filter(Boolean)
  return children.length ? { ...node, children } : null
}

export function buildOntologyNavigationTree({ domains = [], objects = [], search = '' } = {}) {
  const domainRows = Array.isArray(domains) ? domains : []
  const objectRows = Array.isArray(objects) ? objects : []
  const domainOrder = new Map(domainRows.map((domain, index) => [String(domain?.key || ''), index]))
  const rawDomainsByKey = new Map(domainRows.map(domain => [String(domain?.key || ''), domain]))
  const domainsByKey = new Map()

  for (const domain of domainRows) {
    const key = String(domain?.key || '').trim()
    if (!key || domainsByKey.has(key)) continue
    domainsByKey.set(key, {
      children: [],
      color: domain.color || '#6366f1',
      description: domain.description || '',
      directObjectCount: 0,
      entityKey: key,
      hierarchyPath: domain.hierarchyPath || domain.name || key,
      key: `domain:${key}`,
      nodeType: 'domain',
      objectCount: 0,
      relationCount: Number(domain.relationCount || 0),
      sortOrder: Number(domain.sortOrder || 0),
      synthetic: Boolean(domain.synthetic),
      title: domain.name || key,
    })
  }

  const unassignedObjects = objectRows.filter(object => {
    const key = String(object?.domainKey || '').trim()
    return !key || !domainsByKey.has(key)
  })
  if (unassignedObjects.length && !domainsByKey.has('__unassigned__')) {
    domainsByKey.set('__unassigned__', {
      children: [],
      color: '#98a2b3',
      description: t('尚未归属业务域的对象'),
      directObjectCount: 0,
      entityKey: '__unassigned__',
      hierarchyPath: t('未分域'),
      key: 'domain:__unassigned__',
      nodeType: 'domain',
      objectCount: 0,
      relationCount: 0,
      sortOrder: Number.MAX_SAFE_INTEGER,
      synthetic: true,
      title: t('未分域'),
    })
    domainOrder.set('__unassigned__', Number.MAX_SAFE_INTEGER)
  }

  objectRows.forEach((object, index) => {
    const rawDomainKey = String(object?.domainKey || '').trim()
    const parent = domainsByKey.get(rawDomainKey) || domainsByKey.get('__unassigned__')
    if (!parent) return
    parent.directObjectCount += 1
    parent.children.push({
      attributeCount: Number(object.attributeCount || 0),
      children: [],
      domainColor: parent.color,
      domainKey: parent.entityKey,
      entityKey: object.key,
      hierarchyPath: `${parent.hierarchyPath} / ${object.name || object.key}`,
      key: `object:${object.key}`,
      mappingCount: Number(object.mappingCount || 0),
      nodeType: 'object',
      relationCount: Number(object.relationCount || 0),
      sourceIndex: index,
      subtitle: t('{0} 个属性 · {1} 个映射', [object.attributeCount || 0, object.mappingCount || 0]),
      title: object.name || object.key,
    })
  })

  const roots = []
  for (const domain of domainRows) {
    const key = String(domain?.key || '').trim()
    const node = domainsByKey.get(key)
    if (!node) continue
    const parentKey = String(domain?.parentKey || '').trim()
    const parent = parentKey && !createsDomainCycle(domain, rawDomainsByKey)
      ? domainsByKey.get(parentKey)
      : null
    if (parent && parent !== node) parent.children.push(node)
    else roots.push(node)
  }
  const syntheticUnassigned = domainsByKey.get('__unassigned__')
  if (syntheticUnassigned && !roots.includes(syntheticUnassigned)) roots.push(syntheticUnassigned)

  const compareNodes = (left, right) => {
    if (left.nodeType !== right.nodeType) return left.nodeType === 'domain' ? -1 : 1
    if (left.nodeType === 'domain') {
      const sortOrder = left.sortOrder - right.sortOrder
      if (sortOrder) return sortOrder
      const sourceOrder = (domainOrder.get(left.entityKey) ?? Number.MAX_SAFE_INTEGER)
        - (domainOrder.get(right.entityKey) ?? Number.MAX_SAFE_INTEGER)
      if (sourceOrder) return sourceOrder
    } else {
      const sourceOrder = left.sourceIndex - right.sourceIndex
      if (sourceOrder) return sourceOrder
    }
    return String(left.title || '').localeCompare(String(right.title || ''), 'zh-CN')
  }
  const completeNode = (node, path = new Set()) => {
    if (path.has(node.key)) return 0
    const nextPath = new Set(path)
    nextPath.add(node.key)
    node.children.sort(compareNodes)
    let objectCount = node.directObjectCount
    for (const child of node.children) {
      if (child.nodeType === 'domain') objectCount += completeNode(child, nextPath)
    }
    node.objectCount = objectCount
    return objectCount
  }
  roots.sort(compareNodes)
  roots.forEach(root => completeNode(root))

  const root = {
    children: roots,
    entityKey: 'all',
    key: 'all',
    nodeType: 'all',
    objectCount: objectRows.length,
    title: t('全部对象'),
  }
  if (!String(search || '').trim()) return [root]
  if (navigationNodeMatches(root, search)) return [root]
  const filteredChildren = roots.map(node => filterNavigationNode(node, search)).filter(Boolean)
  return filteredChildren.length ? [{ ...root, children: filteredChildren }] : []
}
