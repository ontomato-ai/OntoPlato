const DEFAULT_MARGIN = 18

export function npcDockStorageKey(userId = 'guest') {
  return `npc_dock_position_${userId || 'guest'}`
}

export function npcDockHiddenStorageKey(userId = 'guest') {
  return `npc_dock_hidden_${userId || 'guest'}`
}

export function defaultNpcDockPosition({ viewportWidth, viewportHeight, size }) {
  return {
    x: Math.max(DEFAULT_MARGIN, viewportWidth - size - Math.max(34, viewportWidth * 0.05)),
    y: Math.max(DEFAULT_MARGIN, viewportHeight - size - Math.max(38, viewportHeight * 0.07)),
  }
}

export function clampNpcDockPosition(position, bounds) {
  const size = Number(bounds?.size || 180)
  const viewportWidth = Number(bounds?.viewportWidth || window.innerWidth || 1440)
  const viewportHeight = Number(bounds?.viewportHeight || window.innerHeight || 900)
  const minX = DEFAULT_MARGIN
  const minY = DEFAULT_MARGIN
  const maxX = Math.max(DEFAULT_MARGIN, viewportWidth - size - DEFAULT_MARGIN)
  const maxY = Math.max(DEFAULT_MARGIN, viewportHeight - size - DEFAULT_MARGIN)
  return {
    x: Math.min(Math.max(Number(position?.x || 0), minX), maxX),
    y: Math.min(Math.max(Number(position?.y || 0), minY), maxY),
  }
}

export function readNpcDockPosition(storage, key) {
  try {
    const parsed = JSON.parse(storage.getItem(key) || '')
    if (Number.isFinite(parsed?.x) && Number.isFinite(parsed?.y)) return parsed
  } catch {
    // Ignore stale localStorage values.
  }
  return null
}

export function writeNpcDockPosition(storage, key, position) {
  try {
    storage.setItem(key, JSON.stringify({ x: Math.round(position.x), y: Math.round(position.y) }))
  } catch {
    // localStorage may be unavailable in private contexts.
  }
}

export function readNpcDockHidden(storage, key) {
  try {
    return storage.getItem(key) === '1'
  } catch {
    return false
  }
}

export function writeNpcDockHidden(storage, key, hidden) {
  try {
    if (hidden) {
      storage.setItem(key, '1')
      return
    }
    storage.removeItem(key)
  } catch {
    // localStorage may be unavailable in private contexts.
  }
}
