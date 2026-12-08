/** 浏览器存储边界：getter、读取、写入失败均不能中断启动；失败写入只保留在当前页面。 */
export function createBrowserStorage(resolveStorage) {
  const remembered = new Map()
  const pending = new Map()
  const listeners = new Set()
  let degraded = false
  const fail = () => {
    if (degraded) return
    degraded = true
    for (const listener of listeners) {
      try { listener() } catch { /* 提示组件异常不能反向阻断存储调用。 */ }
    }
  }
  return {
    getItem(key) {
      key = String(key)
      if (pending.has(key)) return pending.get(key)
      try {
        const value = resolveStorage().getItem(key)
        remembered.set(key, value)
        return value
      } catch {
        fail()
        return remembered.get(key) ?? null
      }
    },
    setItem(key, value) {
      key = String(key)
      value = String(value)
      remembered.set(key, value)
      try {
        resolveStorage().setItem(key, value)
        pending.delete(key)
      } catch {
        pending.set(key, value)
        fail()
      }
    },
    removeItem(key) {
      key = String(key)
      remembered.delete(key)
      try {
        resolveStorage().removeItem(key)
        pending.delete(key)
      } catch {
        // 删除也要留墓碑，防止后续读取把旧令牌重新带回当前会话。
        pending.set(key, null)
        fail()
      }
    },
    isNativeStorage(value) {
      try { return value === resolveStorage() } catch { return false }
    },
    get degraded() { return degraded },
    subscribe(listener) {
      listeners.add(listener)
      return () => listeners.delete(listener)
    },
  }
}

export const browserStorage = createBrowserStorage(() => (
  typeof window !== 'undefined' ? window.localStorage : globalThis.localStorage
))
