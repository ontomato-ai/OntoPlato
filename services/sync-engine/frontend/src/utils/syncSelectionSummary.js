/** Count the relationship definitions touching any selected object. */
export function countSelectedRelationshipDefinitions(classes = [], selectedClasses = []) {
  const selected = new Set(Array.isArray(selectedClasses) ? selectedClasses : [])
  const keys = new Set()
  for (const item of Array.isArray(classes) ? classes : []) {
    if (!selected.has(item?.class_name)) continue
    if (!Array.isArray(item.relations)) {
      // Counts alone cannot distinguish shared edges, self links or role edges.
      if (Number(item.relation_count || 0) > 0) return null
      continue
    }
    for (const relationship of item.relations) {
      const key = String(relationship?.relationship_key || '').trim()
      if (!key) return null
      keys.add(key)
    }
  }
  return keys.size
}
