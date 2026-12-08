// 只交接动作类型；不向宿主传资料正文、文件标识或登录凭据。
export function requestOntoPlatoKnowledge(action, browser = window) {
  if (!['document', 'datasource', 'interview'].includes(action) || browser.parent === browser) return false
  const { origin, token } = browser.__DATAGOV_EMBED_CONTEXT__ ?? {}
  if (!token || !origin) return false
  browser.parent.postMessage({ type: 'datagov:knowledge-draft', action, token }, origin)
  return true
}
