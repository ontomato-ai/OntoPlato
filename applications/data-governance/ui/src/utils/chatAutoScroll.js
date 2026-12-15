import { t } from '@/i18n'

export const CHAT_BOTTOM_TOLERANCE_PX = 8
export const CHAT_TURN_TOP_OFFSET_PX = 16

function normalizeScrollMetric(value) {
  const numericValue = Number(value)
  return Number.isFinite(numericValue) ? Math.max(0, numericValue) : 0
}

export function chatDistanceToBottom({
  scrollHeight = 0,
  clientHeight = 0,
  scrollTop = 0,
} = {}) {
  return Math.max(
    0,
    normalizeScrollMetric(scrollHeight)
      - normalizeScrollMetric(clientHeight)
      - normalizeScrollMetric(scrollTop),
  )
}

export function resolveChatAutoFollow({
  wasFollowing = true,
  previousScrollTop = 0,
  scrollTop = 0,
  scrollHeight = 0,
  clientHeight = 0,
  bottomTolerance = CHAT_BOTTOM_TOLERANCE_PX,
  programmatic = false,
  programmaticFollow,
} = {}) {
  const previousTop = normalizeScrollMetric(previousScrollTop)
  const currentTop = normalizeScrollMetric(scrollTop)
  const viewportHeight = normalizeScrollMetric(clientHeight)
  const contentHeight = normalizeScrollMetric(scrollHeight)
  const tolerance = normalizeScrollMetric(bottomTolerance)

  if (programmatic) {
    return typeof programmaticFollow === 'boolean' ? programmaticFollow : wasFollowing
  }

  if (currentTop < previousTop) return false
  if (contentHeight <= viewportHeight + tolerance) return true

  if (!wasFollowing) {
    return currentTop > previousTop
      && chatDistanceToBottom({
        clientHeight: viewportHeight,
        scrollHeight: contentHeight,
        scrollTop: currentTop,
      }) <= tolerance
  }

  return true
}

export function buildChatTurnNavigationItems(turns = []) {
  if (!Array.isArray(turns)) return []

  return turns.flatMap((turn) => {
    const userSection = Array.isArray(turn?.sections)
      ? turn.sections.find((section) => section?.kind === 'user')
      : null
    const userMessage = Array.isArray(userSection?.items)
      ? userSection.items.find((item) => item && item.blockKind !== 'user_response')
      : null
    if (!turn?.id || !userMessage?.id) return []

    return [{
      id: String(turn.id),
      messageId: String(userMessage.id),
      preview: normalizeChatTurnPreview(userMessage),
      timestamp: String(userMessage.timestamp || ''),
    }]
  })
}

export function resolveActiveChatTurnIndex({
  turnTops = [],
  scrollTop = 0,
  scrollHeight = 0,
  clientHeight = 0,
  bottomTolerance = CHAT_BOTTOM_TOLERANCE_PX,
  focusRatio = 0.24,
} = {}) {
  if (!Array.isArray(turnTops) || !turnTops.length) return -1

  const currentTop = normalizeScrollMetric(scrollTop)
  const contentHeight = normalizeScrollMetric(scrollHeight)
  const viewportHeight = normalizeScrollMetric(clientHeight)
  const tolerance = normalizeScrollMetric(bottomTolerance)
  if (
    contentHeight <= viewportHeight + tolerance
    || chatDistanceToBottom({
      clientHeight: viewportHeight,
      scrollHeight: contentHeight,
      scrollTop: currentTop,
    }) <= tolerance
  ) {
    return turnTops.length - 1
  }

  const ratio = Number.isFinite(Number(focusRatio)) ? Math.max(0, Number(focusRatio)) : 0.24
  const focusOffset = Math.min(160, Math.max(48, viewportHeight * ratio))
  const focusTop = currentTop + focusOffset
  let activeIndex = 0
  for (let index = 0; index < turnTops.length; index += 1) {
    const turnTop = normalizeScrollMetric(turnTops[index])
    if (turnTop > focusTop) break
    activeIndex = index
  }
  return activeIndex
}

export function resolveChatTurnScrollTop({
  turnTop = 0,
  scrollHeight = 0,
  clientHeight = 0,
  topOffset = CHAT_TURN_TOP_OFFSET_PX,
} = {}) {
  const maxScrollTop = Math.max(
    0,
    normalizeScrollMetric(scrollHeight) - normalizeScrollMetric(clientHeight),
  )
  const target = Math.max(0, normalizeScrollMetric(turnTop) - normalizeScrollMetric(topOffset))
  return Math.min(target, maxScrollTop)
}

function normalizeChatTurnPreview(message, maxLength = 96) {
  const content = String(message?.content || message?.summary || '')
    .replace(/\s+/g, ' ')
    .trim()
  const files = Array.isArray(message?.files) ? message.files : []
  const fallback = files.length ? t('上传了 {0} 个文件', [files.length]) : t('用户消息')
  const preview = content || fallback
  if (preview.length <= maxLength) return preview
  return `${preview.slice(0, Math.max(1, maxLength - 1)).trimEnd()}…`
}
