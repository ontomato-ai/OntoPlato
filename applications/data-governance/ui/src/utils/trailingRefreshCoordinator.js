function mergeRefreshOptions(current = {}, incoming = {}) {
  const merged = { ...current, ...incoming }
  const keys = new Set([...Object.keys(current), ...Object.keys(incoming)])
  keys.forEach((key) => {
    if (current[key] === true || incoming[key] === true) merged[key] = true
  })
  return merged
}

/**
 * Serialize refreshes while retaining the strongest request that arrived in flight.
 * Invalidation advances the lifecycle epoch so stale responses cannot update a new view.
 */
export function createTrailingRefreshCoordinator(execute) {
  if (typeof execute !== 'function') {
    throw new TypeError('createTrailingRefreshCoordinator requires an executor')
  }

  let lifecycleEpoch = 0
  let pending = null
  let activePromise = null

  async function drain() {
    try {
      while (pending) {
        const task = pending
        pending = null
        if (task.epoch !== lifecycleEpoch) continue
        await execute(task.options, {
          epoch: task.epoch,
          isCurrent: () => task.epoch === lifecycleEpoch,
        })
      }
    } finally {
      activePromise = null
      if (pending) activePromise = drain()
    }
  }

  function schedule(options = {}) {
    const next = options && typeof options === 'object' ? { ...options } : {}
    if (pending?.epoch === lifecycleEpoch) {
      pending.options = mergeRefreshOptions(pending.options, next)
    } else {
      pending = { epoch: lifecycleEpoch, options: next }
    }
    if (!activePromise) activePromise = drain()
    return activePromise
  }

  function invalidate() {
    lifecycleEpoch += 1
    pending = null
  }

  return {
    schedule,
    invalidate,
    isCurrent: (epoch) => epoch === lifecycleEpoch,
  }
}

export function createLatestRequestCoordinator() {
  let epoch = 0
  const inFlightByKey = new Map()

  function run(key, execute) {
    if (typeof execute !== 'function') {
      throw new TypeError('createLatestRequestCoordinator.run requires an executor')
    }
    const requestKey = String(key ?? '')
    const existing = inFlightByKey.get(requestKey)
    if (existing?.epoch === epoch) return existing.promise

    const requestEpoch = ++epoch
    const lifecycle = {
      epoch: requestEpoch,
      key: requestKey,
      isCurrent: () => requestEpoch === epoch,
    }
    const promise = Promise.resolve()
      .then(() => lifecycle.isCurrent() ? execute(lifecycle) : undefined)
      .finally(() => {
        if (inFlightByKey.get(requestKey)?.promise === promise) {
          inFlightByKey.delete(requestKey)
        }
      })
    inFlightByKey.set(requestKey, { epoch: requestEpoch, promise })
    return promise
  }

  function invalidate() {
    epoch += 1
    inFlightByKey.clear()
  }

  return {
    run,
    invalidate,
    isCurrent: requestEpoch => requestEpoch === epoch,
  }
}

export function createAsyncTtlCache({ ttlMs = 30_000, now = () => Date.now() } = {}) {
  const freshnessMs = Math.max(0, Number(ttlMs) || 0)
  let generation = 0
  let cachedKey = ''
  let cachedValue
  let hasCachedValue = false
  let resolvedAt = 0
  let inFlight = null

  function get(key, load, { force = false } = {}) {
    if (typeof load !== 'function') {
      throw new TypeError('createAsyncTtlCache.get requires a loader')
    }
    const requestKey = String(key ?? '')
    const isFresh = hasCachedValue
      && cachedKey === requestKey
      && (now() - resolvedAt) < freshnessMs
    if (!force && isFresh) return Promise.resolve(cachedValue)
    if (inFlight?.key === requestKey) return inFlight.promise

    const requestGeneration = ++generation
    const promise = Promise.resolve()
      .then(load)
      .then((value) => {
        if (requestGeneration === generation) {
          cachedKey = requestKey
          cachedValue = value
          hasCachedValue = true
          resolvedAt = now()
        }
        return value
      })
      .finally(() => {
        if (inFlight?.promise === promise) inFlight = null
      })
    inFlight = { key: requestKey, promise }
    return promise
  }

  function set(key, value) {
    generation += 1
    inFlight = null
    cachedKey = String(key ?? '')
    cachedValue = value
    hasCachedValue = true
    resolvedAt = now()
    return value
  }

  function invalidate() {
    generation += 1
    cachedKey = ''
    cachedValue = undefined
    hasCachedValue = false
    resolvedAt = 0
    inFlight = null
  }

  return { get, set, invalidate }
}
