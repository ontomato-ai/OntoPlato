// Typed request boundary for the domain connection catalogue. The platform
// credentials stay in the host; only identifiers and adapter kinds cross the frame.
export function requestOntoPlatoSources(browser = window) {
  const { origin, token } = browser.__DATAGOV_EMBED_CONTEXT__ ?? {}
  const parent = browser.parent
  if (!origin || !token || parent === browser) return Promise.reject(new Error('未连接 OntoPlato 宿主'))
  const requestId = Array.from(browser.crypto.getRandomValues(new Uint32Array(4)), n => n.toString(16).padStart(8, '0')).join('-')
  return new Promise((resolve, reject) => {
    function cleanup() {
      browser.clearTimeout(timer)
      browser.removeEventListener('message', receive)
    }
    function receive(event) {
      const data = event.data
      if (event.source !== parent || event.origin !== origin) return
      if (data?.type !== 'datagov:source-catalog-result' || data.token !== token || data.requestId !== requestId) return
      cleanup()
      if (data.status === 200 && Array.isArray(data.data)) resolve(data.data)
      else reject(Object.assign(new Error('平台连接目录读取失败'), { status: data.status }))
    }
    const timer = browser.setTimeout(() => { cleanup(); reject(new Error('平台连接目录读取超时')) }, 12000)
    browser.addEventListener('message', receive)
    try {
      parent.postMessage({ type: 'datagov:source-catalog', token, requestId }, origin)
    } catch (error) {
      cleanup()
      reject(error)
    }
  })
}
// The physical tables behind the domain connection, projected to names only.
export function requestOntoPlatoSourceTables(options = {}, browser = window) {
  const { origin, token } = browser.__DATAGOV_EMBED_CONTEXT__ ?? {}
  const parent = browser.parent
  if (!origin || !token || parent === browser) return Promise.reject(new Error('未连接 OntoPlato 宿主'))
  const requestId = Array.from(browser.crypto.getRandomValues(new Uint32Array(4)), n => n.toString(16).padStart(8, '0')).join('-')
  return new Promise((resolve, reject) => {
    function cleanup() {
      browser.clearTimeout(timer)
      browser.removeEventListener('message', receive)
    }
    function receive(event) {
      const data = event.data
      if (event.source !== parent || event.origin !== origin) return
      if (data?.type !== 'datagov:source-tables-result' || data.token !== token || data.requestId !== requestId) return
      cleanup()
      if (data.status === 200 && data.data) resolve(data.data)
      else reject(Object.assign(new Error('平台表清单读取失败'), { status: data.status }))
    }
    const timer = browser.setTimeout(() => { cleanup(); reject(new Error('平台表清单读取超时')) }, 12000)
    browser.addEventListener('message', receive)
    try {
      parent.postMessage({ type: 'datagov:source-tables', token, requestId, schema: options.schema, limit: options.limit, datasourceId: options.datasourceId }, origin)
    } catch (error) {
      cleanup()
      reject(error)
    }
  })
}