import { browserStorage } from './browserStorage.js'

export const GOVERNANCE_AUTH_STORAGE_KEYS = [
  'accessToken',
  'refreshToken',
  'userInfo',
  'permissionSnapshot',
  'currentProjectId',
]

function parsePositiveProjectId(value) {
  const normalized = String(value ?? '').trim()
  return /^[1-9]\d*$/.test(normalized) ? normalized : ''
}

export function isEmbeddedPlatformContext(win = typeof window !== 'undefined' ? window : null) {
  if (!win) return false
  if (win.__DATAGOV_EMBED_CONTEXT__) return true
  try {
    const search = win.location?.search || ''
    if (new URLSearchParams(search).has('datagovPreviewReady')) return true
  } catch {
    // Ignore malformed search strings while detecting embed markers.
  }
  try {
    if (win.parent && win.parent !== win) return true
  } catch {
    return true
  }
  return false
}

export function clearGovernanceAuthStorage(storage = browserStorage) {
  for (const key of GOVERNANCE_AUTH_STORAGE_KEYS) {
    storage.removeItem(key)
  }
}

export function extractRequestedProjectId(locationLike) {
  const pathname = String(locationLike?.pathname || '')
  const pathMatch = /\/project\/(\d+)(?:\/|$)/.exec(pathname)
  const fromPath = parsePositiveProjectId(pathMatch?.[1])
  if (fromPath) return fromPath
  const params = new URLSearchParams(String(locationLike?.search || ''))
  return (
    parsePositiveProjectId(params.get('projectId'))
    || parsePositiveProjectId(params.get('project_id'))
  )
}

export function buildResolvedProjectUrl(locationLike, resolvedProjectId) {
  const projectId = parsePositiveProjectId(resolvedProjectId)
  const pathname = String(locationLike?.pathname || '')
  const search = String(locationLike?.search || '')
  const hash = String(locationLike?.hash || '')
  if (!projectId) return `${pathname}${search}${hash}`

  const nextPath = pathname.replace(/\/project\/0(?=\/|$)/, `/project/${projectId}`)
  const params = new URLSearchParams(search)
  if (params.has('projectId')) {
    params.set('projectId', projectId)
  }
  if (params.has('project_id')) {
    params.set('project_id', projectId)
  }
  const nextSearch = params.toString()
  return `${nextPath}${nextSearch ? `?${nextSearch}` : ''}${hash}`
}

/**
 * Exchange the host platform session token for a domain-scoped governance token
 * before mounting the SPA when embedded inside OntoPlato.
 *
 * Clears any previously stored governance session keys up front in embedded mode
 * so a missing platform session or a refused/failed exchange can never fall back
 * to an earlier governance identity.
 */
export async function ensureFusionAccessToken({
  win = typeof window !== 'undefined' ? window : null,
  storage = browserStorage,
  fetchImpl = typeof fetch === 'function' ? fetch : null,
} = {}) {
  if (!isEmbeddedPlatformContext(win)) {
    return { embedded: false, ok: true }
  }

  clearGovernanceAuthStorage(storage)

  const platformToken = String(storage.getItem('data_agent_token') || '').trim()
  if (!platformToken || typeof fetchImpl !== 'function') {
    return { embedded: true, ok: false, reason: 'missing_platform_token' }
  }

  const requestedProjectId = extractRequestedProjectId(win.location)
  const query = requestedProjectId ? `?projectId=${encodeURIComponent(requestedProjectId)}` : ''

  try {
    const response = await fetchImpl(`/api/datagov-session${query}`, {
      method: 'POST',
      headers: { tk: platformToken },
    })
    if (!response?.ok) {
      return { embedded: true, ok: false, reason: 'session_refused', status: response?.status ?? 0 }
    }
    const body = await response.json().catch(() => null)
    const accessToken = typeof body?.accessToken === 'string' ? body.accessToken.trim() : ''
    if (!accessToken) {
      return { embedded: true, ok: false, reason: 'invalid_session' }
    }
    storage.setItem('accessToken', accessToken)

    const resolvedProjectId = parsePositiveProjectId(body?.projectId) || requestedProjectId
    if (resolvedProjectId && win.location && win.history?.replaceState) {
      const currentUrl = `${win.location.pathname || ''}${win.location.search || ''}${win.location.hash || ''}`
      const nextUrl = buildResolvedProjectUrl(win.location, resolvedProjectId)
      if (nextUrl !== currentUrl) {
        win.history.replaceState(win.history.state, '', nextUrl)
      }
    }
    return { embedded: true, ok: true, projectId: resolvedProjectId || null }
  } catch {
    return { embedded: true, ok: false, reason: 'exchange_failed' }
  }
}
