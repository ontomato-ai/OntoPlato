// Shared request bridge between the original sync Vue components and the
// platform panel context. The panel module owns the authorized session and
// exposes it through provide('gewu.dataSync.ops.v1').
let requestOps = null

export function setSyncRequestOps(ops) {
  requestOps = ops
}

export function clearSyncRequestOps(ops) {
  if (!ops || requestOps === ops) requestOps = null
}

export function getSyncRequestOps() {
  if (!requestOps) throw new Error('数据同步上下文尚未就绪')
  return requestOps
}
