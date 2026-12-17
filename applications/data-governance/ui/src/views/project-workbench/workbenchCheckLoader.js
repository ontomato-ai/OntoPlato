/** 合并工作台检查请求，并隔离切项目后的旧响应与轮询。 */
export function createWorkbenchCheckLoader({ fetchChecks, startCheck, applyResult, onError, schedule = setTimeout, cancel = clearTimeout, now = Date.now }) {
  let activeKey = ''
  let activeDetails = false
  let generation = 0
  let timer = null
  let polls = 0
  const inflight = new Map()
  const cache = new Map()

  function stop() {
    if (timer !== null) cancel(timer)
    timer = null
  }

  function load(projectId, ontologyId, { force = false, poll = false, details = false, manual = false, acknowledgeActiveAi = false } = {}) {
    const key = `${projectId}:${ontologyId}`
    if (activeKey !== key) {
      activeKey = key
      activeDetails = false
      generation += 1
      inflight.clear()
      polls = 0
      stop()
    }
    activeDetails = activeDetails || details || manual
    if (manual) {
      const existing = inflight.get(`${key}:manual`)
      if (existing) return existing
      generation += 1
      inflight.clear()
      polls = 0
    } else if (inflight.has(`${key}:manual`)) {
      return inflight.get(`${key}:manual`)
    }
    const requestKey = manual ? `${key}:manual` : `${key}:${activeDetails}`
    const pending = inflight.get(requestKey)
    if (pending) {
      const pendingGeneration = generation
      // 保存发生在旧请求途中时，必须在旧请求结束后重新核对版本，不能吞掉刷新。
      return force ? pending.then(() => activeKey === key && generation === pendingGeneration
        ? load(projectId, ontologyId, { force: true, details: activeDetails }) : undefined) : pending
    }
    const cached = cache.get(requestKey)
    if (!manual && !force && !poll && cached && now() - cached.at < 5000) {
      applyResult(cached.data, projectId, ontologyId)
      return Promise.resolve(cached.data)
    }
    stop()
    if (force || manual) {
      cache.delete(`${key}:false`)
      cache.delete(`${key}:true`)
    }
    const requestGeneration = generation
    const requestedDetails = activeDetails
    const request = Promise.resolve().then(() => manual
      ? startCheck(projectId, ontologyId, acknowledgeActiveAi)
      : fetchChecks(projectId, ontologyId, { force, details: requestedDetails }))
      .then(response => {
        const data = response?.data || response || {}
        if (activeKey !== key || generation !== requestGeneration) return data
        cache.set(requestKey, { data, at: now() })
        if (cache.size > 20) cache.delete(cache.keys().next().value)
        if (activeDetails && !requestedDetails) return data
        applyResult(data, projectId, ontologyId)
        if (data.check_state?.status === 'refreshing' && polls < 150) {
          polls += 1
          timer = schedule(() => {
            timer = null
            void load(projectId, ontologyId, { poll: true, details: requestedDetails })
          }, Math.min(1000 + polls * 250, 5000))
        } else if (data.check_state?.status !== 'refreshing') {
          polls = 0
        }
        return data
      })
      .catch(error => {
        if (activeKey === key && generation === requestGeneration && (!activeDetails || requestedDetails)) {
          onError(error, projectId, ontologyId)
          if (manual) throw error
        }
      })
      .finally(() => {
        if (inflight.get(requestKey) === request) inflight.delete(requestKey)
      })
    inflight.set(requestKey, request)
    return request
  }

  return { load, stop, clear() { stop(); activeKey = ''; generation += 1; inflight.clear(); cache.clear() } }
}
