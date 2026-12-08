import { t } from '@/i18n'
function text(value) {
  return String(value || '').trim()
}

function itemSelectors(item = {}) {
  const datasourceId = Number(item.datasource_id || item.datasourceId || 0)
  const tableId = Number(item.table_schema_id || item.tableSchemaId || 0)
  const tableNames = [item.table_name, item.tableName, item.table_ref, item.tableRef]
    .map(text)
    .filter(Boolean)
  const fieldKeys = [item.field_key, item.fieldKey, item.field_name, item.fieldName]
    .map(text)
    .filter(Boolean)
  if (item.target_type === 'datasource' || item.targetType === 'datasource') {
    return [`d:${datasourceId}`]
  }
  if (item.target_type === 'table' || item.targetType === 'table') {
    return [
      ...(tableId ? [`t:${tableId}`] : []),
      ...tableNames.map(tableName => `t:${datasourceId}:${tableName}`),
    ]
  }
  return [
    ...fieldKeys.flatMap(fieldKey => [
      ...(tableId ? [`f:${tableId}:${fieldKey}`] : []),
      ...tableNames.map(tableName => `f:${datasourceId}:${tableName}:${fieldKey}`),
    ]),
  ]
}

function nodeSelectors(node = {}) {
  const nodeType = text(node.nodeType || node.dataRef?.nodeType)
  const datasourceId = Number(node.datasourceId || node.dataRef?.datasourceId || node.rawSource?.id || 0)
  const raw = node.raw || node.dataRef?.raw || {}
  if (nodeType === 'datasource') return [`d:${datasourceId}`]
  const tableId = Number(
    node.tableSchemaId
    || node.dataRef?.tableSchemaId
    || raw.id
    || node.parentTableSchemaId
    || 0,
  )
  const tableNames = [node.tableName, node.tableRef, raw.table_name, raw.table_ref]
    .map(text)
    .filter(Boolean)
  if (nodeType === 'table') {
    return [
      ...(tableId ? [`t:${tableId}`] : []),
      ...tableNames.map(tableName => `t:${datasourceId}:${tableName}`),
    ]
  }
  const sourceRef = raw.source_ref && typeof raw.source_ref === 'object' ? raw.source_ref : {}
  const fieldKeys = [
    sourceRef.physical_key,
    node.fieldKey,
    node.title,
    raw.name,
    raw.field_name,
  ].map(text).filter(Boolean)
  return fieldKeys.flatMap(fieldKey => [
    ...(tableId ? [`f:${tableId}:${fieldKey}`] : []),
    ...tableNames.map(tableName => `f:${datasourceId}:${tableName}:${fieldKey}`),
  ])
}

export function buildModelingScopeIndex(payload = {}) {
  const index = new Map()
  for (const item of Array.isArray(payload.items) ? payload.items : []) {
    for (const selector of itemSelectors(item)) {
      if (index.has(selector) && index.get(selector)?.resource_key !== item.resource_key) {
        index.set(selector, null)
      } else if (!index.has(selector)) {
        index.set(selector, item)
      }
    }
  }
  return index
}

export function normalizeScope(item = {}, payload = {}) {
  return {
    available: true,
    resourceKey: text(item.resource_key || item.resourceKey),
    parentKey: text(item.parent_key || item.parentKey),
    directState: text(item.direct_state || item.directState || 'inherit'),
    effectiveState: text(item.effective_state || item.effectiveState || 'include'),
    inheritedFrom: text(item.inherited_from || item.inheritedFrom),
    descendantState: text(item.descendant_state || item.descendantState),
    reason: text(item.reason),
    fieldKey: text(item.field_key || item.fieldKey),
    revision: Number(payload.revision || 0),
    scopeHash: text(payload.scope_hash || payload.scopeHash),
    includeExceptionCount: Number(item.include_exception_count || item.includeExceptionCount || 0),
    excludeExceptionCount: Number(item.exclude_exception_count || item.excludeExceptionCount || 0),
  }
}

export function findModelingScope(index, node, payload) {
  const item = nodeSelectors(node).map(selector => index.get(selector)).find(Boolean)
  return item ? normalizeScope(item, payload) : null
}

/** 仅隐藏已确认排除的分支，保留参与例外的祖先路径。 */
export function filterIncludedModelingTree(nodes = [], parentExcluded = false) {
  const visible = []
  for (const node of nodes) {
    const scope = node.modelingScope
    const excluded = scope
      ? scope.available !== false && scope.effectiveState === 'exclude'
      : parentExcluded
    const children = filterIncludedModelingTree(node.children || [], excluded)
    if (!excluded || children.length) {
      visible.push({ ...node, ...(node.children ? { children } : {}) })
    }
  }
  return visible
}

export function excludedModelingScopeLast(items, scopeOf = item => item.modelingScope) {
  const included = []
  const excluded = []
  for (const item of items) {
    const scope = scopeOf(item)
    const group = scope?.available !== false && scope?.effectiveState === 'exclude' ? excluded : included
    group.push(item)
  }
  return included.concat(excluded)
}

export function mergeModelingScope(tree = [], payload = {}) {
  const index = buildModelingScopeIndex(payload)

  function visit(node, parentTableId = 0) {
    const raw = node.raw || {}
    const nodeType = text(node.nodeType || node.dataRef?.nodeType)
    const tableId = nodeType === 'table'
      ? Number(raw.id || node.tableSchemaId || 0)
      : Number(node.tableSchemaId || parentTableId || 0)
    const candidate = { ...node, tableSchemaId: tableId || node.tableSchemaId }
    const modelingScope = findModelingScope(index, candidate, payload) || {
          available: payload.loaded !== false,
          resourceKey: '',
          parentKey: '',
          directState: 'inherit',
          effectiveState: payload.loaded === false ? 'unknown' : 'include',
          inheritedFrom: '',
          descendantState: '',
          reason: '',
          fieldKey: '',
          revision: Number(payload.revision || 0),
          scopeHash: text(payload.scope_hash || payload.scopeHash),
          includeExceptionCount: 0,
          excludeExceptionCount: 0,
        }
    return {
      ...candidate,
      modelingScope,
      children: Array.isArray(node.children)
        ? node.children.map(child => visit({
            ...child,
            datasourceId: child.datasourceId || node.datasourceId,
            tableName: child.tableName || node.tableName,
            tableRef: child.tableRef || node.tableRef,
          }, tableId || parentTableId))
        : node.children,
    }
  }

  return (tree || []).map(node => visit(node))
}

export function applyModelingScopeUpdate(payload = {}, update = {}) {
  const requestedByKey = new Map(
    (Array.isArray(update.requested_changes) ? update.requested_changes : [])
      .map(item => [text(item.resource_key), item]),
  )
  const effectiveByKey = new Map(
    (Array.isArray(update.effective_changes) ? update.effective_changes : [])
      .map(item => [text(item.resource_key), item]),
  )
  return {
    ...payload,
    items: (Array.isArray(payload.items) ? payload.items : []).map((item) => {
      const resourceKey = text(item.resource_key)
      const requested = requestedByKey.get(resourceKey)
      const effective = effectiveByKey.get(resourceKey)
      if (!requested && !effective) return item
      return {
        ...item,
        ...(requested ? {
          direct_state: requested.direct_state,
          reason: requested.reason || null,
        } : {}),
        ...(effective ? { effective_state: effective.after_effective_state } : {}),
      }
    }),
    revision: Number(update.revision ?? payload.revision ?? 0),
    scope_hash: text(update.scope_hash ?? payload.scope_hash),
  }
}

export function modelingScopeLabel(scope = {}) {
  if (scope.available === false || scope.effectiveState === 'unknown') return t('范围未加载')
  if (scope.directState === 'exclude') return t('不参与建模')
  if (scope.directState === 'include') return t('参与建模')
  return scope.effectiveState === 'exclude' ? t('继承排除') : t('继承参与')
}

export function modelingScopeTooltip(scope = {}) {
  const parts = [modelingScopeLabel(scope)]
  if (scope.descendantState === 'mixed') {
    const included = Number(scope.includeExceptionCount || 0)
    const excluded = Number(scope.excludeExceptionCount || 0)
    if (included) parts.push(t('含 {0} 个参与例外', [included]))
    if (excluded) parts.push(t('含 {0} 个排除例外', [excluded]))
    if (!included && !excluded) parts.push(t('包含子级范围例外'))
  }
  if (scope.reason) parts.push(t('原因：{0}', [scope.reason]))
  return parts.join('；')
}

export function modelingScopeTone(scope = {}) {
  if (scope.available === false || scope.effectiveState === 'unknown') return 'unknown'
  if (scope.descendantState === 'mixed') return 'mixed'
  if (scope.effectiveState === 'exclude') return scope.directState === 'exclude' ? 'exclude' : 'inherited-exclude'
  return scope.directState === 'include' ? 'include' : 'inherited-include'
}
