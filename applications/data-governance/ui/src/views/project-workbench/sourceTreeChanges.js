import { isDataBatchChange, isPendingChange } from './changePresentation.js'

const token = value => String(value ?? '').trim().toLowerCase()
const tables = node => node.tableRef || node.tableName || node.title
const unavailable = new Set(['added', 'removed'])
const fields = node => node.fieldName || node.title

function nameFrom(value) {
  return typeof value === 'string' ? value : value?.table_ref || value?.table_name || value?.column_name || value?.name
}

function uniqueMatch(nodes, names, accessor) {
  for (const name of names.map(token).filter(Boolean)) {
    const matches = nodes.filter(node => token(accessor(node)) === name)
    if (matches.length === 1) return matches[0]
    if (matches.length > 1) return null
  }
  return null
}

export function isPendingSourceStructureChange(change) {
  if (!change || isDataBatchChange(change) || !isPendingChange(change)) return false
  const raw = change.raw || change
  const type = token(raw.change_type)
  return /^(?:column_|table_|source_|datasource_|pk_|fk_|index_)/.test(type)
    || (raw.kind === 'schema_change' && !/^(?:row_|data_|cdc_|enum_|value_|managed_file_edit)/.test(type))
}

export function projectSourceTreeChanges(tree, changes) {
  const pending = changes.filter(isPendingSourceStructureChange)
  const paths = new Map()
  if (!pending.length) return { nodes: tree, paths }
  const nodes = tree.map(source => ({
    ...source,
    children: (source.children || []).map(table => ({
      ...table,
      children: (table.children || []).map(field => ({ ...field })),
    })),
  }))
  const markers = new Map()
  function mark(node, kind, change) {
    if (!markers.has(node.key)) {
      node.structureChange = { groups: [] }
      markers.set(node.key, node.structureChange)
    }
    const groups = node.structureChange.groups
    let group = groups.find(item => item.kind === kind)
    if (!group) {
      group = { kind, changes: [] }
      groups.push(group)
    }
    group.changes.push(change)
  }
  function placeholder(children, parent, title, kind, label) {
    const key = `structure:${JSON.stringify([parent?.key, token(title)])}`
    let node = children.find(child => child.key === key)
    if (!node) {
      node = { key, title, alias: label, structurePlaceholder: kind, children: [] }
      children.push(node)
    }
    return node
  }
  for (const change of pending) {
    const raw = change.raw || change
    const type = token(raw.change_type)
    const tableName = change.tableName || raw.table_name
    const fieldName = change.fieldName || raw.column_name
    const before = raw.old_value ?? raw.before_value
    const after = raw.new_value ?? raw.after_value
    const kind = /^(?:source|datasource|table|column)_added$/.test(type) ? 'added'
      : /^(?:source|datasource|table|column)_(?:removed|deleted)$/.test(type) ? 'removed' : 'modified'
    const sourceId = Number(change.datasourceId || raw.data_source_id || raw.datasource_id)
    let source = sourceId ? nodes.find(node => Number(node.datasourceId) === sourceId)
      : uniqueMatch(nodes, [change.datasourceName || raw.source_name], node => node.title)
    if (!source && !tableName && /^(source|datasource)_/.test(type) && unavailable.has(kind)) {
      const title = change.datasourceName || raw.source_name || nameFrom(kind === 'removed' ? before : after)
      if (title) source = placeholder(nodes, { key: sourceId || 'source' }, title, kind)
    }
    if (!source) continue
    const path = [source]
    let exact = true
    if (tableName) {
      const names = type === 'table_renamed' ? [nameFrom(after), tableName, nameFrom(before)] : [raw.table_ref, tableName]
      let table = uniqueMatch(source.children, names, tables)
        || uniqueMatch(source.children, names, node => node.tableName)
      const ambiguous = source.children.filter(node => token(node.tableName) === token(tableName)).length > 1
      if (!table && !ambiguous && /^table_(added|removed|deleted|renamed)$/.test(type)) {
        table = placeholder(source.children, source, names.find(Boolean), kind, raw.table_label)
      }
      if (table) {
        path.push(table)
        if (fieldName) {
          const fieldNames = type === 'column_renamed' ? [nameFrom(after), fieldName, nameFrom(before)] : [fieldName]
          let field = uniqueMatch(table.children, fieldNames, fields)
          if (!field && /^column_(added|removed|deleted|renamed)$/.test(type)) {
            field = placeholder(table.children, table, fieldNames.find(Boolean), kind, raw.column_label)
          }
          if (field) path.push(field)
          else exact = false
        }
      } else exact = false
    }
    path.forEach((node, index) => mark(node, exact && index === path.length - 1 ? kind : 'descendant', change))
    if (!exact && path.length === 1) continue
    paths.set(String(change.id), path.map(node => String(node.key)))
  }
  for (const marker of markers.values()) marker.groups.sort((a, b) => Number(a.kind === 'descendant') - Number(b.kind === 'descendant'))
  return { nodes, markers, paths }
}
