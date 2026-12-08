/** 外部服务的 HTML 响应保留在日志中，通知只呈现可读错误原因。 */
export function readableFeedbackText(content) {
  if (typeof content !== 'string') return content
  const htmlStart = content.search(/<!doctype\s+html\b|<html\b/i)
  return htmlStart < 0 ? content : content.slice(0, htmlStart).trim()
}

/** 拦截器与页面可能重复报告同一错误；只合并短时间内相同或附加前缀的错误。 */
export function createFeedbackDeduplicator(now = Date.now) {
  let recent = []
  return (type, content) => {
    if (type !== 'error' || typeof content !== 'string') return false
    const text = content.trim()
    const time = now()
    recent = recent.filter(item => time - item.time < 1000)
    const duplicate = recent.some(item => item.text === text || (
      Math.min(item.text.length, text.length) >= 20
      && (item.text.endsWith(text) || text.endsWith(item.text))
    ))
    if (!duplicate) recent.push({ text, time })
    return duplicate
  }
}
