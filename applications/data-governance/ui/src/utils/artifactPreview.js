import { t } from '@/i18n'
const EXTENSION_KIND = Object.freeze({
  pdf: 'pdf',
  docx: 'docx',
  xls: 'excel',
  xlsx: 'excel',
  xlsm: 'excel',
  pptx: 'pptx',
  html: 'html',
  htm: 'html',
  png: 'image',
  jpg: 'image',
  jpeg: 'image',
  gif: 'image',
  webp: 'image',
  bmp: 'image',
  svg: 'image',
  txt: 'text',
  md: 'markdown',
  markdown: 'markdown',
  csv: 'text',
  json: 'text',
  jsonl: 'text',
  xml: 'text',
  yaml: 'text',
  yml: 'text',
  log: 'text',
  sql: 'text',
  py: 'text',
  js: 'text',
  ts: 'text',
  mp3: 'audio',
  wav: 'audio',
  ogg: 'audio',
  m4a: 'audio',
  mp4: 'video',
  webm: 'video',
  mov: 'video',
})

// HTML 产物在预览 iframe 里的沙箱策略（唯一事实源，渲染层直接绑定这个常量）。
//
// 2026-10-29 用户拍板：预览里的交互必须"真能点"——AI 交付的 HTML 常常是**交互式页面**
// （CRM 演示页、看板、报告摘要），导航切换、Tab、筛选、详情弹窗都是 JS 驱动的。
// 早先的 `sandbox="allow-same-origin"`（无脚本）会把这类产物变成一张"静态截图"：
// 点了没反应，用户完全无法验收产物。
//
// 因此放开：
//   allow-scripts —— 内联 <script>、onclick 等内联处理器、事件监听
//   allow-forms   —— 表单控件/提交类交互
//   allow-modals  —— alert/confirm/prompt（产物里很常见，缺了会被浏览器静默吞掉）
//
// 但**故意不给 allow-same-origin**：与 allow-scripts 同时出现是已知的沙箱逃逸组合——
// 脚本一旦与平台页面同源，就能读写父页 DOM / cookie / localStorage，把"AI 生成内容"
// （可能被上传文档里的提示注入污染）升格成平台内 XSS。不给同源时 iframe 落在不透明源，
// 产物脚本只能在框内自娱自乐，动不了宿主页面。
export const ARTIFACT_HTML_SANDBOX = 'allow-scripts allow-forms allow-modals'

// 产物自己的网络出口保持封死（connect-src/frame-src/default-src 'none'）：
// 既防产物把数据外泄，也防它借用户登录态调用平台接口。
// 唯一放开的是内联脚本——单文件 HTML 的脚本以内联 <script>/onclick 形式存在。
const ARTIFACT_HTML_CONTENT_SECURITY_POLICY = [
  "default-src 'none'",
  "script-src 'unsafe-inline'",
  "img-src data: blob:",
  "style-src 'unsafe-inline'",
  'font-src data:',
  'media-src data: blob:',
  "frame-src 'none'",
  "connect-src 'none'",
  "form-action 'none'",
  "base-uri 'none'",
].join('; ')

export function artifactFileExtension(artifact = {}) {
  const candidate = String(
    artifact.file_name
    || artifact.name
    || artifact.title
    || artifact.download_url
    || artifact.downloadUrl
    || '',
  ).split(/[?#]/, 1)[0]
  const match = candidate.match(/\.([A-Za-z0-9]+)$/)
  return match ? match[1].toLowerCase() : ''
}

export function resolveArtifactPreviewKind(artifact = {}) {
  const extensionKind = EXTENSION_KIND[artifactFileExtension(artifact)]
  if (extensionKind) return extensionKind

  const mime = String(artifact.mime_type || artifact.mimeType || '').toLowerCase()
  if (mime.includes('pdf')) return 'pdf'
  if (mime.includes('wordprocessingml')) return 'docx'
  if (mime.includes('spreadsheet') || mime.includes('excel')) return 'excel'
  if (mime.includes('presentationml')) return 'pptx'
  if (mime.includes('html')) return 'html'
  if (mime.startsWith('image/')) return 'image'
  // Markdown 走渲染分支（安全渲染），不能落进纯文本分支
  if (mime.includes('markdown')) return 'markdown'
  if (mime.startsWith('text/') || mime.includes('json') || mime.includes('xml') || mime.includes('yaml')) return 'text'
  if (mime.startsWith('audio/')) return 'audio'
  if (mime.startsWith('video/')) return 'video'
  return 'unsupported'
}

const EXTENSION_FORMAT_LABEL = Object.freeze({
  pdf: 'PDF',
  docx: 'Word',
  xls: 'Excel',
  xlsx: 'Excel',
  xlsm: 'Excel',
  pptx: 'PowerPoint',
  html: 'HTML',
  htm: 'HTML',
  png: 'PNG',
  jpg: 'JPEG',
  jpeg: 'JPEG',
  gif: 'GIF',
  webp: 'WebP',
  bmp: 'BMP',
  svg: 'SVG',
  txt: t('文本'),
  md: 'Markdown',
  markdown: 'Markdown',
  csv: 'CSV',
  json: 'JSON',
  jsonl: 'JSONL',
  xml: 'XML',
  yaml: 'YAML',
  yml: 'YAML',
  log: t('日志'),
  sql: 'SQL',
  py: 'Python',
  js: 'JavaScript',
  ts: 'TypeScript',
  mp3: 'MP3',
  wav: 'WAV',
  ogg: 'OGG',
  m4a: 'M4A',
  mp4: 'MP4',
  webm: 'WebM',
  mov: 'MOV',
})

export function resolveArtifactFormatLabel(artifact = {}) {
  const extension = artifactFileExtension(artifact)
  if (EXTENSION_FORMAT_LABEL[extension]) return EXTENSION_FORMAT_LABEL[extension]

  const kind = resolveArtifactPreviewKind(artifact)
  const labels = {
    pdf: 'PDF',
    docx: 'Word',
    excel: 'Excel',
    pptx: 'PowerPoint',
    html: 'HTML',
    image: t('图片'),
    markdown: 'Markdown',
    text: t('文本'),
    audio: t('音频'),
    video: t('视频'),
  }
  return labels[kind] || extension.toUpperCase() || t('文件')
}

export function resolveArtifactBinaryUrl(artifact = {}) {
  return String(
    artifact.preview_url
    || artifact.previewUrl
    || artifact.download_url
    || artifact.downloadUrl
    || '',
  ).trim()
}

export function isSafeArtifactPreviewUrl(rawUrl, origin) {
  const value = String(rawUrl || '').trim()
  if (!value || !origin) return false
  try {
    const base = new URL(origin)
    const parsed = new URL(value, base)
    return ['http:', 'https:'].includes(parsed.protocol) && parsed.origin === base.origin
  } catch {
    return false
  }
}

export function extractArtifactDownloadUrlFromPreview(payload) {
  if (!payload || typeof payload !== 'object') return ''
  const data = payload.data && typeof payload.data === 'object' ? payload.data : payload
  return String(data.download_url || data.downloadUrl || '').trim()
}

export async function resolveArtifactPreviewEnvelopeBlob(blob) {
  if (!(blob instanceof Blob) || !String(blob.type || '').toLowerCase().includes('json')) return blob
  try {
    const payload = JSON.parse(await blob.text())
    const data = payload?.data && typeof payload.data === 'object' ? payload.data : payload
    if (typeof data?.preview !== 'string') return blob
    const mimeType = String(data.mime_type || data.mimeType || 'text/html; charset=utf-8').trim()
    return new Blob([data.preview], { type: mimeType || 'text/html; charset=utf-8' })
  } catch {
    return blob
  }
}

export function buildSandboxedHtmlDocument(source) {
  const html = String(source || '')
  const policy = ARTIFACT_HTML_CONTENT_SECURITY_POLICY
  const securityHead = `<meta http-equiv="Content-Security-Policy" content="${policy}"><meta name="referrer" content="no-referrer">`
  if (/<head(?:\s[^>]*)?>/i.test(html)) {
    return html.replace(/<head(?:\s[^>]*)?>/i, (head) => `${head}${securityHead}`)
  }
  if (/<html(?:\s[^>]*)?>/i.test(html)) {
    return html.replace(/<html(?:\s[^>]*)?>/i, (root) => `${root}<head>${securityHead}</head>`)
  }
  return `<!doctype html><html><head>${securityHead}</head><body>${html}</body></html>`
}
