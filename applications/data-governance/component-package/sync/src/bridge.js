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
// Refreshing the sync tab replaces its native component with a new key. Vue can
// mount the replacement before the previous instance's cleanup runs, so keep
// registrations by identity instead of treating that overlap as an error.
const platformBridges = []

export function setSyncPlatformBridge(bridge) {
  if (!bridge) return
  const index = platformBridges.indexOf(bridge)
  if (index >= 0) platformBridges.splice(index, 1)
  platformBridges.push(bridge)
}

export function clearSyncPlatformBridge(bridge) {
  const index = platformBridges.indexOf(bridge)
  if (index >= 0) platformBridges.splice(index, 1)
}

export function getSyncPlatformBridge() {
  return platformBridges.at(-1) || null
}
