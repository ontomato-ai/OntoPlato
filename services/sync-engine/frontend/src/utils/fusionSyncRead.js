const fusionBuild = import.meta.env?.VITE_DATAGOV_SHELL === 'ontoplato'

export function isFusionSyncRead(browser = window) {
  return fusionBuild && browser.parent !== browser && new URLSearchParams(browser.location.search).get('fusionSyncRead') === '1'
}

export function readFusionSync(operation, value, browser = window) {
  const parent = browser.parent
  const origin = browser.location.origin
  const requestId = Array.from(browser.crypto.getRandomValues(new Uint32Array(4)), n => n.toString(16).padStart(8, '0')).join('-')
  return new Promise((resolve, reject) => {
    function complete() {
      browser.clearTimeout(timer)
      browser.removeEventListener('message', receive)
    }
    function receive(event) {
      const data = event.data
      if (event.source !== parent || event.origin !== origin || data?.type !== 'datagov:plugin-sync-result' || data.requestId !== requestId) return
      complete()
      if (data.status === 200 && data.data && typeof data.data === 'object') resolve(data.data)
      else reject(new Error(data.status === 403 ? '当前域没有同步记录读取权限' : '平台同步记录暂不可用'))
    }
    const timer = browser.setTimeout(() => { complete(); reject(new Error('读取平台同步记录超时')) }, 31000)
    browser.addEventListener('message', receive)
    try {
      parent.postMessage({ type: 'datagov:plugin-sync-read', requestId, operation, ...(operation === 'list' ? { page: value } : { batchId: value }) }, origin)
    } catch (error) {
      complete()
      reject(error)
    }
  })
}
