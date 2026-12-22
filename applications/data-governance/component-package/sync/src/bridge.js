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

// The platform projection bridge: reads and named operations resolved by the panel runtime for this member.
let platformBridge = null

export function setSyncPlatformBridge(bridge) {
  if (platformBridge && platformBridge !== bridge) throw Error('已有数据同步面板打开，请先关闭后再切换。')
  platformBridge = bridge
}

export function clearSyncPlatformBridge(bridge) {
  if (platformBridge === bridge) platformBridge = null
}

export function getSyncPlatformBridge() {
  return platformBridge
}
