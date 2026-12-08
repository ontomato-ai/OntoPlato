/**
 * Harness 运行时流（resume / send）非 2xx 的可读错误：把后端的真实原因带给用户。
 *
 * 历史行为只报裸状态码 —— 用户看到「Harness Agent 执行失败：400」，
 * 完全不知道是"第 2 题没作答"还是"这条询问已失效"（2026-10-12 真机：多问题 ASK
 * 跳到最后一题点「跳过」触发 400 时就是这样），只能反复重点。
 */
import { t } from '@/i18n'

/** 从响应文本里取出可读原因（后端 4xx 返回 {code,message} / {detail} / {detail:{message}}）。 */
export function extractRuntimeStreamErrorDetail(rawText) {
  const text = String(rawText || '').trim()
  if (!text) return ''
  try {
    const parsed = JSON.parse(text)
    const detail = parsed?.detail
    const nested = detail && typeof detail === 'object' ? detail : {}
    const message = String(
      nested.message
      || (typeof detail === 'string' ? detail : '')
      || parsed?.message
      || parsed?.error
      || '',
    ).trim()
    return message.slice(0, 300)
  } catch {
    // 非 JSON：网关 HTML 之类没有可读原因，直接不带；纯文本错误才截取一小段。
    if (/^</.test(text)) return ''
    return text.slice(0, 200)
  }
}

/** 组装用户可见文案：状态码 + 后端原因（没有原因时给 404 一句可操作提示）。 */
export function buildRuntimeStreamErrorMessage(status, detail = '') {
  const reason = String(detail || '').trim()
  const fallback = !reason && Number(status) === 404
    ? t('会话或运行不存在，可能已被删除或尚未持久化；请刷新页面后重试')
    : ''
  const suffix = reason || fallback
  return suffix
    ? t('{0}（{1}）', [t('Harness Agent 执行失败：{0}', [status]), suffix])
    : t('Harness Agent 执行失败：{0}', [status])
}
