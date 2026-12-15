/**
 * 文件预览用的 Markdown 渲染（与 AI 消息的 `workbenchMarkdown.js` 分开）。
 *
 * 输入是**用户上传的文件内容**，属于不可信输入，因此这里比 AI 消息渲染多三道约束：
 * 1. 原始 HTML 一律丢弃（`renderer.html` 返回空串），避免 .md 里内联 `<script>` /
 *    `<img onerror>` 直接进 DOM；
 * 2. 链接与图片只允许安全协议（http/https/mailto/tel/锚点/相对路径），
 *    `javascript:` / `data:` / `vbscript:` 一律降级（链接保留文字、图片保留 alt）；
 * 3. 外链统一 `target="_blank" rel="noopener noreferrer nofollow"`。
 *
 * 代码块用 highlight.js 上色，与帮助中心、执行链详情保持一致；超大文件不走
 * highlightAuto（会把主线程拖死），直接按纯文本交给调用方。
 */
import { Marked } from 'marked'
import { markedHighlight } from 'marked-highlight'
import hljs from 'highlight.js'

/** 超过该长度的 Markdown 不做语法高亮，避免一次渲染卡住页面。 */
export const MARKDOWN_HIGHLIGHT_MAX_CHARS = 200000

const SAFE_HREF = /^(?:https?:|mailto:|tel:|#|\/(?!\/)|\.{1,2}\/)/i

function escapeHtml(value) {
  return String(value ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;')
}

export function safeMarkdownHref(value) {
  const href = String(value ?? '').trim()
  if (!href) return ''
  return SAFE_HREF.test(href) ? href : ''
}

const markdown = new Marked({ gfm: true, breaks: true })

markdown.use(
  markedHighlight({
    langPrefix: 'hljs language-',
    highlight(code, lang) {
      if (code.length > MARKDOWN_HIGHLIGHT_MAX_CHARS) return code
      if (lang && hljs.getLanguage(lang)) {
        return hljs.highlight(code, { language: lang }).value
      }
      return hljs.highlightAuto(code).value
    },
  }),
)

markdown.use({
  renderer: {
    // 原始 HTML 一律不落地：Markdown 文本、代码块与表格仍由 marked 正常渲染。
    html() {
      return ''
    },
    link({ href, title, tokens }) {
      const text = this.parser.parseInline(tokens)
      const url = safeMarkdownHref(href)
      if (!url) return text
      const titleAttr = title ? ` title="${escapeHtml(title)}"` : ''
      return `<a href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer nofollow"${titleAttr}>${text}</a>`
    },
    image({ href, text, title }) {
      const url = safeMarkdownHref(href)
      if (!url) return escapeHtml(text || '')
      const titleAttr = title ? ` title="${escapeHtml(title)}"` : ''
      const alt = escapeHtml(text || '')
      return `<img src="${escapeHtml(url)}" alt="${alt}"${titleAttr} loading="lazy">`
    },
  },
})

export function renderMarkdownDocument(content) {
  const source = String(content ?? '')
  if (!source.trim()) return ''
  return markdown.parse(source)
}
