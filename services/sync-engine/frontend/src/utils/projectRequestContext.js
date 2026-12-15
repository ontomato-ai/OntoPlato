const PROJECT_KEYS = ['project_id', 'projectId']
const PROJECT_PATH_PATTERN = /\/projects?\/(\d+)(?=\/|$)/

export function normalizeProjectId(value) {
  const text = String(value ?? '').trim()
  if (!/^\d+$/.test(text)) return null

  const numeric = Number(text)
  return Number.isSafeInteger(numeric) && numeric > 0 ? String(numeric) : null
}

function appendProjectValues(target, value) {
  if (Array.isArray(value)) target.push(...value)
  else target.push(value)
}

function readProjectValues(source) {
  if (typeof source === 'string') {
    try {
      return readProjectValues(JSON.parse(source))
    } catch {
      return []
    }
  }
  if (!source) return []

  const values = []

  if (typeof source.getAll === 'function') {
    for (const key of PROJECT_KEYS) {
      for (const value of source.getAll(key)) appendProjectValues(values, value)
    }
    return values
  }

  if (typeof source.get === 'function') {
    for (const key of PROJECT_KEYS) {
      const value = source.get(key)
      if (value !== null && value !== undefined) appendProjectValues(values, value)
    }
  }

  for (const key of PROJECT_KEYS) {
    if (Object.prototype.hasOwnProperty.call(source, key)) appendProjectValues(values, source[key])
  }
  return values
}

function toUrl(value) {
  const href = typeof value === 'string' ? value : value?.href
  if (!href) return null

  try {
    return new URL(href, 'http://project-context.invalid')
  } catch {
    return null
  }
}

function readUrlProjectIds(value) {
  const url = toUrl(value)
  if (!url) return []

  const values = readProjectValues(url.searchParams)
  const pathProjectId = url.pathname.match(PROJECT_PATH_PATTERN)?.[1]
  if (pathProjectId) values.push(pathProjectId)
  return values
}

function readProjectHeaderValues(headers) {
  if (!headers) return []
  if (typeof headers.get === 'function') {
    const value = headers.get('X-Project-Id')
    return value === null || value === undefined ? [] : [value]
  }

  return Object.keys(headers)
    .filter((name) => name.toLowerCase() === 'x-project-id')
    .flatMap((name) => {
      const values = []
      appendProjectValues(values, headers[name])
      return values
    })
}

function setHeaderValue(headers, name, value) {
  if (typeof headers.set === 'function') {
    headers.set(name, value)
    return
  }

  removeHeaderValue(headers, name)
  headers[name] = value
}

function removeHeaderValue(headers, name) {
  if (typeof headers.delete === 'function') {
    headers.delete(name)
    return
  }

  for (const key of Object.keys(headers)) {
    if (key.toLowerCase() === name.toLowerCase()) delete headers[key]
  }
}

function setProjectHeader(headers, value) {
  setHeaderValue(headers, 'X-Project-Id', value)
}

function removeProjectHeader(headers) {
  removeHeaderValue(headers, 'X-Project-Id')
}

export function applyPluginRuntimeContextHeader(headers, value) {
  if (value) setHeaderValue(headers, 'X-Plugin-Runtime-Context-Url', value)
  else removeHeaderValue(headers, 'X-Plugin-Runtime-Context-Url')
}

function normalizedCandidates(source, values) {
  return values
    .map((value) => [source, normalizeProjectId(value)])
    .filter(([, value]) => value)
}

function resolveCandidateValues(candidates) {
  const unique = [...new Set(candidates.map(([, value]) => value))]
  if (unique.length > 1) {
    const detail = candidates.map(([source, value]) => `${source}=${value}`).join(', ')
    throw new Error(`请求项目上下文不一致: ${detail}`)
  }
  return unique[0] || null
}

export function resolveRequestProjectId(config = {}, locationLike = null) {
  const candidates = [
    ...normalizedCandidates('config.projectId', [config.projectId]),
    ...normalizedCandidates('header.X-Project-Id', readProjectHeaderValues(config.headers)),
    ...normalizedCandidates('params.project_id', readProjectValues(config.params)),
    ...normalizedCandidates('data.project_id', readProjectValues(config.data)),
    ...normalizedCandidates('url.project_id', readUrlProjectIds(config.url)),
  ]
  const requestProjectId = resolveCandidateValues(candidates)
  if (requestProjectId) return requestProjectId

  return resolveCandidateValues(normalizedCandidates('location.project_id', readUrlProjectIds(locationLike)))
}

export function applyProjectRequestContext(config, locationLike = null) {
  config.headers ||= {}
  const projectId = resolveRequestProjectId(config, locationLike)

  if (projectId) {
    setProjectHeader(config.headers, projectId)
    config.projectId = projectId
  } else {
    removeProjectHeader(config.headers)
  }

  return projectId
}

export function buildPluginRuntimeContextUrl(projectId, locationLike) {
  const normalized = normalizeProjectId(projectId)
  const currentUrl = toUrl(locationLike)
  if (!normalized || !currentUrl) return ''

  const hostOrigin = currentUrl.searchParams.get('hostOrigin') || currentUrl.origin
  try {
    const url = new URL(hostOrigin, currentUrl.origin)
    url.pathname = `/api/v1/plugins/runtime-context/remote.data_sync_service/projects/${normalized}`
    url.search = ''
    url.hash = ''
    return url.toString()
  } catch {
    return ''
  }
}
