const MAX_RECENT_ROUTES = 8

export function npcUserSignalsStorageKey(userId = 0) {
  return `npc_user_signals_${userId || 0}`
}

export function readNpcUserSignals(userId = 0, routeName = '') {
  const storage = safeLocalStorage()
  if (!storage) return createDefaultSignals(routeName)
  try {
    const raw = storage.getItem(npcUserSignalsStorageKey(userId))
    const parsed = raw ? JSON.parse(raw) : {}
    return normalizeSignals(parsed, routeName)
  } catch {
    return createDefaultSignals(routeName)
  }
}

export function recordNpcRouteVisit(userId = 0, routeName = '', now = new Date()) {
  const storage = safeLocalStorage()
  const previous = readNpcUserSignals(userId, routeName)
  const normalizedRoute = String(routeName || '')
  const isProjectManagement = normalizedRoute === 'platform-projects'
  const nextRecentRoutes = [
    normalizedRoute,
    ...previous.recent_route_names.filter((item) => item !== normalizedRoute),
  ].filter(Boolean).slice(0, MAX_RECENT_ROUTES)

  const next = {
    platform_visit_count: previous.platform_visit_count + (isProjectManagement ? 1 : 0),
    session_visit_count: previous.session_visit_count + 1,
    last_platform_visit_at: isProjectManagement
      ? now.toISOString()
      : previous.last_platform_visit_at,
    last_route_name: normalizedRoute || previous.last_route_name,
    recent_route_names: nextRecentRoutes,
  }

  if (storage) {
    try {
      storage.setItem(npcUserSignalsStorageKey(userId), JSON.stringify(next))
    } catch {
      // Browser storage may be disabled; server-side usage context still works.
    }
  }
  return normalizeSignals(next, routeName)
}

export function buildNpcClientUsage(userId = 0, routeName = '') {
  const signals = readNpcUserSignals(userId, routeName)
  const isProjectManagement = String(routeName || '') === 'platform-projects'
  return {
    ...signals,
    is_first_platform_visit: isProjectManagement && signals.platform_visit_count <= 1,
  }
}

function createDefaultSignals(routeName = '') {
  return normalizeSignals({ recent_route_names: routeName ? [String(routeName)] : [] }, routeName)
}

function normalizeSignals(value = {}, routeName = '') {
  const recentRoutes = Array.isArray(value.recent_route_names)
    ? value.recent_route_names.map((item) => String(item || '').slice(0, 80)).filter(Boolean)
    : []
  return {
    platform_visit_count: clampCount(value.platform_visit_count),
    session_visit_count: clampCount(value.session_visit_count),
    last_platform_visit_at: String(value.last_platform_visit_at || '').slice(0, 80),
    last_route_name: String(value.last_route_name || routeName || '').slice(0, 80),
    recent_route_names: recentRoutes.slice(0, MAX_RECENT_ROUTES),
  }
}

function clampCount(value) {
  const number = Number.parseInt(value, 10)
  if (!Number.isFinite(number)) return 0
  return Math.max(0, Math.min(number, 100000))
}

function safeLocalStorage() {
  try {
    return typeof localStorage === 'undefined' ? null : localStorage
  } catch {
    return null
  }
}
