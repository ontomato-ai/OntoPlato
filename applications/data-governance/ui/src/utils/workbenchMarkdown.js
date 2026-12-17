import { marked } from 'marked'

marked.setOptions({
  breaks: true,
  gfm: true,
})

/**
 * markdown → HTML 的**渲染缓存**（用户 2026-10-16：不省流量，要页面不卡）。
 *
 * 背景：`renderWorkbenchMarkdown` 在模板里是**每次渲染都会调用**的纯函数；一条 219 步的轮
 * 展开时会对 219 个条目各解析一次 markdown（`marked.parse`）——真机实测展开卡 2691ms、
 * 折叠卡 2176ms。缓存后同一内容只解析一次。
 *
 * 简单 FIFO 淘汰（上限 300）：流式增量会产生"不断变长的新字符串"，旧 key 自然被挤出；
 * 命中主要来自"同一内容被重复渲染"（展开/折叠、滚动、状态变化）。
 */
const markdownHtmlCache = new Map()
const MARKDOWN_CACHE_LIMIT = 300

export function renderWorkbenchMarkdown(content) {
  const key = String(content || '')
  if (!key) return ''
  const cached = markdownHtmlCache.get(key)
  if (cached !== undefined) return cached
  const normalized = normalizeWorkbenchMarkdown(key)
  // 模型输出常在段尾留空行；`breaks: true` 会把它变成 `<br><br>`，渲染成**整行空白**。
  // 句末换行由段落间距表达即可，连续换行与纯换行段落一律折掉。
  const html = normalized
    ? wrapMarkdownTables(marked.parse(normalized))
        // 连续换行在 breaks 模式下会变成多个 <br>，渲染成整行空白；折叠成一个换行。
        .replace(/(?:<br\s*\/?>\s*){2,}/gi, '<br>')
        .replace(/(?:<br\s*\/?>\s*)+<\/p>/gi, '</p>')
        .replace(/<p>\s*(?:<br\s*\/?>\s*)+<\/p>/gi, '')
    : ''
  if (markdownHtmlCache.size >= MARKDOWN_CACHE_LIMIT) {
    const oldest = markdownHtmlCache.keys().next().value
    markdownHtmlCache.delete(oldest)
  }
  markdownHtmlCache.set(key, html)
  return html
}

export function normalizeWorkbenchMarkdown(content) {
  const cleaned = String(content || '')
    .replace(/\r\n?/g, '\n')
    .replace(/[\u200B-\u200D\uFEFF]/g, '')
    .replace(/[ \t]+\n/g, '\n')
    .replace(/\n{4,}/g, '\n\n\n')
    .trim()
  return normalizeAtxHeadingSpacing(cleaned)
}

function normalizeAtxHeadingSpacing(content) {
  const lines = String(content || '').split('\n')
  let inFence = false
  let fenceMarker = ''
  return lines.map((line) => {
    const fenceMatch = line.match(/^\s*(```+|~~~+)/)
    if (fenceMatch) {
      const marker = fenceMatch[1][0]
      if (!inFence) {
        inFence = true
        fenceMarker = marker
      } else if (marker === fenceMarker) {
        inFence = false
        fenceMarker = ''
      }
      return line
    }
    if (inFence) return line
    return line.replace(/^(#{1,6})(?!#)([^\s#].*)$/, '$1 $2')
  }).join('\n')
}

function wrapMarkdownTables(html) {
  let cleaned = String(html || '')
    .replace(/<li>\s*<ul>\s*<li>\s*<\/li>\s*<\/ul>\s*<\/li>\s*/g, '')
    .replace(/(<li>\s*(?:<p>)?)\*-\s*/g, '$1')
  cleaned = cleaned.replace(/<ul>\s*<\/ul>\s*/g, '')
  return cleaned
    .replace(/<table>([\s\S]*?)<\/table>/g, '<div class="markdown-table-scroll"><table>$1</table></div>')
    .trim()
}
