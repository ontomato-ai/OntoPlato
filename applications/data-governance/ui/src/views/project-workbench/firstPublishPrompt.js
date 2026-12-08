import { browserStorage } from '../../utils/browserStorage.js'

/**
 * 「首次发布」主动提示的口径与一次性标记。
 *
 * 触发条件（同时满足）：
 * - 项目已有可用本体；
 * - 当前用户有发布权限；
 * - **当前项目+本体的本体治理待办已加载完成**（`governanceTodosReady`）——否则
 *   `stats.can_publish` 是共享状态里上一个项目残留的值，会误判（真机踩到：
 *   从可发布项目切进一个满是阻断的项目，请求还没回来就把「首个正式版本」弹了）；
 * - 本体治理待办进入可发布态（无阻断且规则/编译产物齐全，后端 `stats.can_publish`）；
 * - **版本历史已加载完成**（否则 `latestPublishedVersion` 还是空的，会把已发布过的
 *   项目误判成「从未发布」——真机验证踩到过这个坑）；
 * - 项目**从未发布过**任何本体版本。
 *
 * 弹过一次（发布或稍后）就记住，避免反复打扰；后续发布入口仍在
 * 「本体治理待办 → 发布本体版本」与项目产物版本治理里。
 */

export function shouldPromptFirstPublish({
  ontologyId = 0,
  canPublishPermission = false,
  canPublish = false,
  governanceTodosReady = false,
  latestPublishedVersion = '',
  versionHistoryLoaded = false,
} = {}) {
  if (!firstPublishPromptPrerequisites({
    ontologyId,
    canPublishPermission,
    canPublish,
    governanceTodosReady,
  })) return false
  if (!versionHistoryLoaded) return false
  return !String(latestPublishedVersion || '').trim()
}

/**
 * 廉价前置条件（不需要先拉版本历史）：用于「值得去加载版本历史，再决定弹不弹」。
 * 缺少这层时，条件里一旦包含 `versionHistoryLoaded`，就会形成死锁——历史没加载 →
 * 条件为假 → 永远不去加载。
 *
 * `governanceTodosReady` 不属于「去加载」的前置（待办由工作台自己加载），而是
 * 「判据必须基于本项目的事实」的守门条件。
 */
export function firstPublishPromptPrerequisites({
  ontologyId = 0,
  canPublishPermission = false,
  canPublish = false,
  governanceTodosReady = false,
} = {}) {
  if (!Number(ontologyId || 0)) return false
  if (!canPublishPermission) return false
  if (!governanceTodosReady) return false
  return Boolean(canPublish)
}

export function firstPublishPromptStorageKey(projectId) {
  return `datagov.first-publish-prompt.${Number(projectId || 0)}`
}

export function isFirstPublishPromptHandled(projectId, storage = browserStorage) {
  try {
    return Boolean(storage?.getItem(firstPublishPromptStorageKey(projectId)))
  } catch {
    return false
  }
}

export function markFirstPublishPromptHandled(projectId, reason = 'dismissed', storage = browserStorage) {
  try {
    storage?.setItem(firstPublishPromptStorageKey(projectId), String(reason || 'dismissed'))
    return true
  } catch {
    // localStorage 不可用（隐私模式等）时只影响“记住”能力，不影响本次提示
    return false
  }
}
