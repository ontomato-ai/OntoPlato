/** 多组加载器共享并发预算，避免一个数据来源拆出的多类请求挤满后端连接池。 */
export function createRequestLimiter(limit = 4) {
  const concurrency = Math.max(1, Math.floor(Number(limit) || 1))
  const queue = []
  let active = 0
  function drain() {
    while (active < concurrency && queue.length) {
      const { task, resolve, reject } = queue.shift()
      active += 1
      Promise.resolve().then(task).then(resolve, reject).finally(() => {
        active -= 1
        drain()
      })
    }
  }
  return task => new Promise((resolve, reject) => {
    queue.push({ task, resolve, reject })
    drain()
  })
}
