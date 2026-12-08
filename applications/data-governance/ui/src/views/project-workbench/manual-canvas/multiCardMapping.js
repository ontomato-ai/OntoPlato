/**
 * 多卡字段映射的纯数据投影，不依赖 Vue、DOM、API 或模块级可变状态。
 * buildMultiCardMapping({ tables, classes, rules, focusMode, focusKey, layout? })
 * 输入沿用 manualCanvasData / canvasRules 的归一化结构；焦点是 table.key / className。
 * 一跳只挑与焦点直接相交的规则；一条多端规则的全部现存卡片同时保留，不继续扩散。
 * source.key 与 target.attrKey 是身份事实源，不按展示名重建或折叠。
 */
export const MULTI_CARD_LAYOUT = Object.freeze({
  tableX: 40, objectX: 680, cardWidth: 280, top: 40,
  headerHeight: 64, rowHeight: 34, cardGap: 32,
  operationWidth: 128, operationHeight: 38, operationGap: 12,
})

const string = value => String(value ?? '')
const compare = (a, b) => a < b ? -1 : a > b ? 1 : 0
const fieldKey = (table, field) => field.key ?? `${Number(table.datasourceId || 0)}::${string(table.tableName).toLowerCase()}::${string(field.name).toLowerCase()}`
const tableKey = table => table.key ?? `${Number(table.datasourceId || 0)}::${string(table.tableName).toLowerCase()}`
const attrKey = (object, attribute) => attribute.key ?? `${object.className}::${attribute.attr_key ?? attribute.name}`
const sourceKey = source => source.key ?? `${Number(source.datasourceId || 0)}::${string(source.tableName).toLowerCase()}::${string(source.fieldName).toLowerCase()}`
const targetKey = target => target.attrKey ?? `${target.className}::${target.attributeName}`
const ownerKey = key => string(key).slice(0, string(key).lastIndexOf('::'))
const unique = (rows, keyOf) => [...new Map(rows.map(row => [keyOf(row), row])).values()]

function operationKind(rule) {
  if ((rule.targets || []).length > 1 || rule.mode === 'split') return 'split'
  if ((rule.sources || []).length > 1 || ['merge', 'concat', 'coalesce'].includes(rule.mode)) return 'merge'
  if (['compute', 'reference_enrich'].includes(rule.mode)) return 'derive'
  return 'xform'
}

/**
 * 返回 tableCards/objectCards（rows 的 x/y 是世界坐标）、有效 rules、lines、operationNodes、
 * 字典 fieldEndpoints/attributeEndpoints、danglingEndpoints 和包含全部节点的 bounds。
 * 悬空端点只报告，不创建虚构卡片；焦点不存在则返回空投影，无映射焦点仍保留自身卡片。
 * 坐标按卡片键和规则键排序，同一输入重复调用或重排表/对象/规则数组不改变布局。
 */
export function buildMultiCardMapping({ tables = [], classes = [], rules = [], focusMode = 'table', focusKey = '', pinnedTables = [], pinnedObjects = [], layout = {} } = {}) {
  if (!['table', 'object'].includes(focusMode)) throw new TypeError('focusMode 必须是 table 或 object')
  const geo = { ...MULTI_CARD_LAYOUT, ...layout }
  for (const [key, value] of Object.entries(geo)) {
    if (!Number.isFinite(value) || value < 0 || (['cardWidth', 'rowHeight', 'operationWidth', 'operationHeight'].includes(key) && value === 0)) {
      throw new TypeError(`layout.${key} 必须是有效的非负数，尺寸必须大于零`)
    }
  }
  const tableMap = new Map(tables.map(table => [tableKey(table), table]))
  const objectMap = new Map(classes.map(object => [object.className, object]))
  const result = {
    tableCards: [], objectCards: [], rules: [], lines: [], operationNodes: [],
    fieldEndpoints: {}, attributeEndpoints: {}, danglingEndpoints: [],
    bounds: { x: 0, y: 0, width: 0, height: 0 },
  }
  const hasFocus = (focusMode === 'table' ? tableMap : objectMap).has(focusKey)

  const fieldOwners = new Map()
  const attributeOwners = new Map()
  for (const [key, table] of tableMap) {
    for (const field of table.fields || table.columns || []) fieldOwners.set(fieldKey(table, field), key)
  }
  for (const [key, object] of objectMap) {
    for (const attribute of object.attributes || []) attributeOwners.set(attrKey(object, attribute), key)
  }
  const sourceOwner = source => fieldOwners.get(sourceKey(source)) ?? ownerKey(sourceKey(source))
  const targetOwner = target => attributeOwners.get(targetKey(target)) ?? ownerKey(targetKey(target))
  const liveRules = rules.filter(rule => rule && !rule.removed && rule.mode !== 'field_ignore')
  const selected = liveRules.filter(rule => hasFocus && (focusMode === 'table'
    ? (rule.sources || []).some(source => sourceOwner(source) === focusKey)
    : (rule.targets || []).some(target => targetOwner(target) === focusKey)))
  const selectedTables = new Set(hasFocus && focusMode === 'table' ? [focusKey] : [])
  const selectedObjects = new Set(hasFocus && focusMode === 'object' ? [focusKey] : [])
  for (const rule of selected) {
    for (const source of rule.sources || []) if (tableMap.has(sourceOwner(source))) selectedTables.add(sourceOwner(source))
    for (const target of rule.targets || []) if (objectMap.has(targetOwner(target))) selectedObjects.add(targetOwner(target))
  }

  const manualTables = new Set(pinnedTables)
  const manualObjects = new Set(pinnedObjects)
  for (const key of manualTables) if (tableMap.has(key)) selectedTables.add(key)
  for (const key of manualObjects) if (objectMap.has(key)) selectedObjects.add(key)
  const selectedSet = new Set(selected)
  for (const rule of liveRules) {
    if (selectedSet.has(rule)) continue
    const sources = rule.sources || []
    const targets = rule.targets || []
    const touchesManualCard = sources.some(source => manualTables.has(sourceOwner(source)))
      || targets.some(target => manualObjects.has(targetOwner(target)))
    if (touchesManualCard && targets.length && sources.every(source => selectedTables.has(sourceOwner(source)))
      && targets.every(target => selectedObjects.has(targetOwner(target)))) selected.push(rule)
  }

  const placeCards = (keys, map, kind, x, endpointMap) => {
    let y = geo.top
    return [...keys].sort(compare).map(key => {
      const data = map.get(key)
      const id = `${kind}:${key}`
      const rows = (kind === 'table' ? data.fields || data.columns || [] : data.attributes || []).map((row, index) => {
        const rowKey = kind === 'table' ? fieldKey(data, row) : attrKey(data, row)
        const point = { kind: kind === 'table' ? 'field' : 'attribute', key: rowKey, cardId: id,
          x: kind === 'table' ? x + geo.cardWidth : x, y: y + geo.headerHeight + (index + 0.5) * geo.rowHeight }
        // 使用 defineProperty 保留任意稳定键（包括 __proto__），仍输出普通数据对象。
        Object.defineProperty(endpointMap, rowKey, { value: point, enumerable: true, configurable: true })
        return { ...row, key: rowKey, index, x: point.x, y: point.y }
      })
      const height = geo.headerHeight + Math.max(1, rows.length) * geo.rowHeight
      const card = { ...data, id, key, x, y, width: geo.cardWidth, height, rows }
      y += height + geo.cardGap
      return card
    })
  }
  result.tableCards = placeCards(selectedTables, tableMap, 'table', geo.tableX, result.fieldEndpoints)
  result.objectCards = placeCards(selectedObjects, objectMap, 'object', geo.objectX, result.attributeEndpoints)

  const identityOf = rule => string(rule.id ?? rule.mappingId ?? JSON.stringify([
    rule.mode, (rule.sources || []).map(sourceKey).sort(compare), (rule.targets || []).map(targetKey).sort(compare),
  ]))
  const sorted = selected.map(rule => ({ rule, key: identityOf(rule) })).sort((a, b) => compare(a.key, b.key))
  const occurrences = new Map()
  let operationBottom = geo.top
  for (const { rule, key } of sorted) {
    const count = occurrences.get(key) || 0
    occurrences.set(key, count + 1)
    const ruleId = rule.id ?? rule.mappingId ?? key
    const drawingId = JSON.stringify([key, count])
    result.rules.push(rule)
    const resolve = (rows, keyOf, endpoints, kind, ownerOf, owners) => unique(rows, keyOf).flatMap(row => {
      const endpointKey = keyOf(row)
      const point = Object.hasOwn(endpoints, endpointKey) ? endpoints[endpointKey] : null
      if (point) return [point]
      result.danglingEndpoints.push({ ruleId, kind, key: endpointKey,
        reason: owners.has(ownerOf(row)) ? 'row_not_found' : 'card_not_found' })
      return []
    })
    const sources = resolve(rule.sources || [], sourceKey, result.fieldEndpoints, 'field', sourceOwner, tableMap)
    const targets = resolve(rule.targets || [], targetKey, result.attributeEndpoints, 'attribute', targetOwner, objectMap)
    const addLine = (source, target, suffix) => result.lines.push({ id: `${drawingId}:${suffix}`, ruleId, source, target })
    const direct = (!rule.mode || ['direct', 'identity'].includes(rule.mode))
      && (rule.sources || []).length === 1 && (rule.targets || []).length === 1
    if (direct) {
      if (sources.length && targets.length) addLine(sources[0], targets[0], 'direct')
      continue
    }
    const points = [...sources, ...targets]
    if (!points.length) continue
    const x = (geo.tableX + geo.cardWidth + geo.objectX - geo.operationWidth) / 2
    const y = Math.max(operationBottom, points.reduce((sum, point) => sum + point.y, 0) / points.length - geo.operationHeight / 2)
    const id = `operation:${drawingId}`
    const input = { kind: 'operation', key: `${id}:in`, x, y: y + geo.operationHeight / 2 }
    const output = { kind: 'operation', key: `${id}:out`, x: x + geo.operationWidth, y: input.y }
    result.operationNodes.push({ id, ruleId, rule, kind: operationKind(rule), x, y,
      width: geo.operationWidth, height: geo.operationHeight, input, output })
    operationBottom = y + geo.operationHeight + geo.operationGap
    sources.forEach(point => addLine(point, input, `in:${point.key}`))
    targets.forEach(point => addLine(output, point, `out:${point.key}`))
  }
  const nodes = [...result.tableCards, ...result.objectCards, ...result.operationNodes]
  if (nodes.length) {
    const x = Math.min(...nodes.map(node => node.x))
    const y = Math.min(...nodes.map(node => node.y))
    result.bounds = { x, y, width: Math.max(...nodes.map(node => node.x + node.width)) - x,
      height: Math.max(...nodes.map(node => node.y + node.height)) - y }
  }
  return result
}
