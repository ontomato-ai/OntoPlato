/**
 * 会话级缓存的保留策略（唯一口径）。
 *
 * 背景（2026-10-13 真机测量）：AI 工作台把**每个打开过的会话**都留在内存里
 * （`runtimeViewsByConversation` / `detailsByConversation` / `usageByConversation` /
 * `agentStateByConversation` / `streamsByConversation`），谁都不清理 —— 实测
 * **≈1MB / 会话**（GC 后仍保留），连续打开 7 个会话堆就从 47.5MB 涨到 54.7MB，
 * 浏览几百条会话就是几百 MB，直到刷新页面。
 *
 * 这里只做一件事：**记住最近用过的 N 个会话**，超出的通知各 store 把自己的那份缓存删掉。
 * 淘汰是安全的：会话详情与事件本来就是"按需重放"（首屏只取 tail，往上翻再拉），
 * 拖回来重新拉一次即可，不会丢数据。
 */

/** 保留几个会话的缓存（当前正在看的那个永远保留，不计入淘汰候选）。 */
export const RETAINED_CONVERSATION_LIMIT = 4

/** 最近使用在前。 */
const retentionOrder = []
const evictors = new Set()
let pinnedConversationId = ''

/** 各 store 注册自己的"清掉这个会话缓存"回调（重复注册同一个函数会被忽略）。 */
export function registerConversationCacheEvictor(evict) {
  if (typeof evict === 'function') evictors.add(evict)
}

/** 钉住"当前正在看的会话"：它是用户此刻的界面，绝不能被淘汰。 */
export function pinConversation(conversationId) {
  pinnedConversationId = String(conversationId || '').trim()
}

/** 记一次"这个会话刚被用到"，并按上限淘汰最旧的。返回被淘汰的会话 id。 */
export function retainConversation(conversationId) {
  const key = String(conversationId || '').trim()
  if (!key) return []
  const existingIndex = retentionOrder.indexOf(key)
  if (existingIndex >= 0) retentionOrder.splice(existingIndex, 1)
  retentionOrder.unshift(key)

  const evicted = []
  while (retentionOrder.length > RETAINED_CONVERSATION_LIMIT) {
    let victimIndex = -1
    for (let i = retentionOrder.length - 1; i >= 0; i -= 1) {
      if (retentionOrder[i] !== pinnedConversationId) {
        victimIndex = i
        break
      }
    }
    // 全是被钉住的（理论上只会有一个）→ 不再淘汰，避免把当前会话清掉
    if (victimIndex < 0) break
    const [victim] = retentionOrder.splice(victimIndex, 1)
    for (const evict of evictors) {
      try {
        evict(victim)
      } catch (error) {
        // 单个缓存清理失败不能影响其它缓存，也不该打断会话
        console.warn('[conversationCacheRetention] evict failed', victim, error)
      }
    }
    evicted.push(victim)
  }
  return evicted
}

/** 当前保留的会话 id（最近使用在前）——给测试与诊断用。 */
export function retainedConversationIds() {
  return [...retentionOrder]
}
