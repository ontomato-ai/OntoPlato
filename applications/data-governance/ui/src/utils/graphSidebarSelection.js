export function collectClassKeysFromTreeNode(node) {
  const result = []
  const walk = (current) => {
    if (!current) return
    if (!current._isDomain && current.key) {
      result.push(String(current.key))
    }
    (current.children || []).forEach(walk)
  }
  walk(node)
  return result
}

export function collectAllClassKeys(treeData = []) {
  const result = []
  ;(treeData || []).forEach(node => {
    result.push(...collectClassKeysFromTreeNode(node))
  })
  return [...new Set(result)]
}

export function resolveTreeCheckedClassKeys({
  currentCheckedKeys = [],
  nextCheckedKeys = [],
  eventNode = null,
  checked = false,
  treeData = [],
} = {}) {
  const allClassKeys = new Set(collectAllClassKeys(treeData))
  const current = new Set(
    (currentCheckedKeys || []).map(String).filter(key => allClassKeys.has(key))
  )

  if (eventNode?._isDomain) {
    const domainClassKeys = collectClassKeysFromTreeNode(eventNode)
    if (checked) {
      domainClassKeys.forEach(key => current.add(key))
    } else {
      domainClassKeys.forEach(key => current.delete(key))
    }
    return Array.from(current)
  }

  return (nextCheckedKeys || []).map(String).filter(key => allClassKeys.has(key))
}
