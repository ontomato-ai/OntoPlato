// Panel module for the Gewu data-sync panel. It owns the authorized platform
// session exchange and exposes a small ops object to the original sync Vue
// components rendered by the domain component (via provide/inject).
import { provide } from 'vue'
import { mountPanel, usePanelContext } from '@ontomato/sdk/panel'

const DEFAULT_API_BASE = '/apps/app-datagov-workbench/api'
const SESSION_PATH = '/api/datagov-session'

function readPlatformToken() {
  try {
    return String(localStorage.getItem('data_agent_token') || '').trim()
  } catch {
    return ''
  }
}

function apiBase() {
  try {
    const configured = window.__GEWU_DATA_SYNC_API_BASE__
      || localStorage.getItem('gewu.dataSync.apiBase')
      || ''
    if (configured) return String(configured).replace(/\/+$/, '')
  } catch {
    // Fall through to the deployed default.
  }
  return DEFAULT_API_BASE
}

const session = { token: '', expiresAt: 0, projectId: 0, pending: null }

async function readResponse(response) {
  const text = await response.text()
  if (!text) return null
  try {
    return JSON.parse(text)
  } catch {
    return text
  }
}

function responseError(status, payload) {
  const detail = payload && typeof payload === 'object'
    ? (payload.detail ?? payload.message ?? payload)
    : payload
  let message = ''
  if (typeof detail === 'string') message = detail
  else if (detail && typeof detail === 'object') message = String(detail.message || detail.msg || '')
  const error = new Error(message || `请求失败（HTTP ${status}）`)
  error.status = status
  error.detail = detail
  return error
}

async function rawRequest(method, path, query, body, token) {
  const headers = { Accept: 'application/json' }
  if (token) headers.Authorization = `Bearer ${token}`
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  const response = await fetch(`${apiBase()}${path}${query || ''}`, {
    method,
    headers,
    credentials: 'omit',
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  const payload = await readResponse(response)
  if (!response.ok) throw responseError(response.status, payload)
  return payload
}

function toMillis(value) {
  const numeric = Number(value || 0)
  if (!numeric) return 0
  return numeric < 1e12 ? numeric * 1000 : numeric
}

function pickProjectId(payload) {
  const list = Array.isArray(payload)
    ? payload
    : (Array.isArray(payload?.items) ? payload.items
      : (Array.isArray(payload?.projects) ? payload.projects
        : (Array.isArray(payload?.data) ? payload.data : [])))
  for (const item of list) {
    const id = Number(item?.id || item?.project_id || 0)
    if (id > 0) return id
  }
  return 0
}

async function startSession() {
  const platformToken = readPlatformToken()
  if (!platformToken) throw new Error('平台会话不可用，请重新登录后再打开数据同步')
  const response = await fetch(SESSION_PATH, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', tk: platformToken, 'X-Requested-With': 'XMLHttpRequest' },
    credentials: 'same-origin',
    body: '{}',
  })
  const payload = await readResponse(response)
  if (!response.ok) throw responseError(response.status, payload)
  const token = String(payload?.accessToken || payload?.access_token || '').trim()
  if (!token) throw new Error('平台未返回数据治理访问凭据')
  session.token = token
  session.expiresAt = toMillis(payload?.expiresAt || payload?.expires_at) || (Date.now() + 4 * 60 * 1000)
  let projectId = Number(payload?.projectId || payload?.project_id || 0)
  if (!projectId) {
    const projects = await rawRequest('GET', '/v1/projects', '', undefined, token)
    projectId = pickProjectId(projects)
  }
  if (!projectId) throw new Error('当前账号没有可访问的数据治理项目')
  session.projectId = projectId
  return session
}

async function ensure() {
  if (session.token && session.expiresAt - 5000 > Date.now() && session.projectId) return session
  if (!session.pending) {
    session.pending = startSession().finally(() => { session.pending = null })
  }
  return session.pending
}

async function apiRequest({ method = 'GET', url = '', query = '', body } = {}) {
  await ensure()
  const path = url.startsWith('/') ? url : `/${url}`
  return rawRequest(String(method).toUpperCase(), path, query, body, session.token)
}

const ops = Object.freeze({
  ensure,
  projectId: () => session.projectId,
  apiRequest,
})

await mountPanel({
  setup() {
    usePanelContext()
    provide('gewu.dataSync.ops.v1', ops)
    return {}
  },
})
