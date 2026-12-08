/**
 * 超长 AI 回复的渲染兜底（2026-09-30 用户反馈：一轮对话 AI 可能输出很多东西，
 * 内网机器上整段 markdown 解析 + 排版很吃性能）。
 *
 * 判据与裁剪都放在这里，组件只负责调用：默认只渲染前 LIMIT 个字符，
 * 其余等用户点「展开全文」再渲染。纯函数便于单测（见 frontend/tests/chatLongContent.test.js）。
 */

export const LONG_CONTENT_RENDER_LIMIT = 10000

/** 归一化阈值：非法或非正数一律当成"不启用兜底"（0），避免调用方传 0 时把内容整段吃掉。 */
function normalizeLimit(limit) {
  const value = Number(limit)
  return Number.isFinite(value) && value > 0 ? Math.floor(value) : 0
}

export function isLongChatContent(content, limit = LONG_CONTENT_RENDER_LIMIT) {
  const bounded = normalizeLimit(limit)
  if (!bounded) return false
  return String(content || '').length > bounded
}

export function hiddenChatContentLength(content, limit = LONG_CONTENT_RENDER_LIMIT) {
  const text = String(content || '')
  const bounded = normalizeLimit(limit)
  if (!bounded) return 0
  return Math.max(0, text.length - bounded)
}

/** 返回真正交给 markdown 渲染的文本：未超长、已展开或未启用阈值时都是全文。 */
export function clipChatContent(content, options = {}) {
  const text = String(content || '')
  const bounded = normalizeLimit(options.limit ?? LONG_CONTENT_RENDER_LIMIT)
  if (options.expanded || !bounded) return text
  if (text.length <= bounded) return text
  return text.slice(0, bounded)
}
