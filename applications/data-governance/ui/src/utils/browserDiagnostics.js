import { systemSettings as settings } from '@/api'

const errorTypes = new Set(['Error', 'TypeError', 'ReferenceError', 'SyntaxError', 'RangeError', 'URIError'])
const API_METHODS = new Set(['GET', 'POST', 'PUT', 'PATCH', 'DELETE'])
const ID_SEGMENT = /\/\d+(?=\/|$)/g

let lastRuntime = 0
let lastApiFailure = 0

function moduleOf(path) {
  return /settings/i.test(path) ? 'settings'
    : /workbench|\/projects?\//i.test(path) ? 'workbench' : path === '/login' ? 'login' : 'other'
}

// 只保留路由模板，丢掉实体 ID 与查询串，避免把业务标识写进诊断日志。
function templateRoute(url) {
  const path = String(url || '').split('?')[0]
  return path.replace(ID_SEGMENT, '/:id').slice(0, 200)
}

export function installBrowserDiagnostics(app) {
  function report(kind, error) {
    if (!localStorage.getItem('accessToken') || Date.now() - lastRuntime < 5000) return
    lastRuntime = Date.now()
    // 只上报错误类型、错误枚举与调用栈。不上报 URL、页面内容或业务数据；
    // 栈里只有文件与行列号，用来定位是哪个组件/函数炸的。
    const type = error instanceof Error ? error.name : 'Unknown'
    const stack = error instanceof Error ? String(error.stack || '') : ''
    const payload = {
      error_type: errorTypes.has(type) ? type : 'Unknown',
      kind,
      module: moduleOf(window.location.pathname),
    }
    if (stack) payload.stack = stack.split('\n').slice(0, 8).join('\n').slice(0, 2000)
    void settings.reportBrowserError(payload).catch(() => {})
  }

  const previousHandler = app.config.errorHandler
  app.config.errorHandler = (error, instance, info) => {
    report('vue_error', error)
    if (previousHandler) previousHandler(error, instance, info)
    else console.error(error)
  }
  window.addEventListener('error', event => {
    if (event instanceof ErrorEvent) report('script_error', event.error)
  })
  window.addEventListener('unhandledrejection', event => report('unhandled_rejection', event.reason))
}

/**
 * 接口失败上报。带上后端返回的 X-Request-ID，管理员排查时可以用它把
 * 前端这次失败与后端同一请求的日志对齐。
 */
export function reportApiFailure({ method, url, status, requestId }) {
  if (!localStorage.getItem('accessToken')) return
  if (Date.now() - lastApiFailure < 10000) return
  const verb = String(method || 'GET').toUpperCase()
  if (!API_METHODS.has(verb)) return
  const route = templateRoute(url)
  if (!route) return
  lastApiFailure = Date.now()
  const payload = { kind: 'api_failure', method: verb, module: moduleOf(window.location.pathname), route }
  const code = Number(status)
  if (Number.isInteger(code) && code >= 400 && code <= 599) payload.status_code = code
  if (requestId) payload.request_id = String(requestId).slice(0, 128)
  void settings.reportBrowserError(payload).catch(() => {})
}
