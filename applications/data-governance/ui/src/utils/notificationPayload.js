/**
 * 通知列表在 Axios 响应拦截器、BaseResponse 与历史调用方之间的解包归一化。
 * 新调用通常已剥掉 `BaseResponse.data`，旧页面/缓存数据仍可能保留一层或多层包装。
 */
export function normalizeNotificationListPayload(response) {
  let payload = response
  for (let depth = 0; depth < 4; depth += 1) {
    if (Array.isArray(payload)) return { items: payload }
    if (!payload || typeof payload !== 'object') return { items: [] }
    if (Array.isArray(payload.items) || Array.isArray(payload.notifications)) return payload
    if (!Object.prototype.hasOwnProperty.call(payload, 'data')) return { items: [] }
    payload = payload.data
  }
  return { items: [] }
}
