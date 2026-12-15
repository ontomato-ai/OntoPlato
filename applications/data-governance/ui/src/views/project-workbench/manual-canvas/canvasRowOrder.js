// Row order is canvas layout, not part of ontology attributes or intermediate-table mappings.
export function orderedCanvasKeys(keys, preference) {
  if (!Array.isArray(preference)) return keys.slice()
  const remaining = new Set(keys)
  return [...preference.filter(key => remaining.delete(key)), ...remaining]
}

export function moveVisibleCanvasRow(allKeys, visibleKeys, from, to, after) {
  const visible = new Set(visibleKeys)
  const rows = allKeys.filter(key => visible.has(key))
  if (from === to || !rows.includes(from) || !rows.includes(to)) return allKeys
  rows.splice(rows.indexOf(from), 1)
  rows.splice(rows.indexOf(to) + (after ? 1 : 0), 0, from)
  let i = 0
  // Don't move hidden rows when the object card is filtered.
  return allKeys.map(key => visible.has(key) ? rows[i++] : key)
}
