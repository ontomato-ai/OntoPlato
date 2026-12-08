// Typed request boundary in the embedded workbench. The platform credentials
// stay in the host; only the allowed operation and response data cross the frame.
export function requestOntoPlatoSync(operation, value, browser = window) {
  const { origin, token } = browser.__DATAGOV_EMBED_CONTEXT__ ?? {}
  const parent = browser.parent
  if (!origin || !token || parent === browser) return Promise.reject(new Error('未连接 OntoPlato 宿主'))
  const validList = operation === 'list' && Number.isInteger(value) && value >= 1 && value <= 100
  const validDetail = operation === 'detail' && typeof value === 'string' && /^[1-9]\d{0,18}$/.test(value) && BigInt(value) < 2n ** 63n
  if (!validList && !validDetail) return Promise.reject(new Error('同步查询参数无效'))
  const requestId = Array.from(browser.crypto.getRandomValues(new Uint32Array(4)), n => n.toString(16).padStart(8, '0')).join('-')
  return new Promise((resolve, reject) => {
    function cleanup() {
      browser.clearTimeout(timer)
      browser.removeEventListener('message', receive)
    }
    function receive(event) {
      const d = event.data
      if (event.source !== parent || event.origin !== origin || d?.type !== 'datagov:sync-result' || d.token !== token || d.requestId !== requestId) return
      cleanup()
      if (d.status === 200 && d.data && typeof d.data === 'object') resolve(d.data)
      else reject(Object.assign(new Error('平台同步记录读取失败'), { status: d.status }))
    }
    const timer = browser.setTimeout(() => { cleanup(); reject(new Error('平台同步记录读取超时')) }, 30000)
    browser.addEventListener('message', receive)
    try {
      parent.postMessage({ type: 'datagov:sync-read', operation, token, requestId, ...(validList ? { page: value } : { batchId: value }) }, origin)
    } catch (error) {
      cleanup()
      reject(error)
    }
  })
}
