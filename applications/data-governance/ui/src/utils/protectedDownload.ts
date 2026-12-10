import { normalizeProtectedDownloadUrl } from './protectedDownloadUrl'

export async function downloadProtectedFile(file: any, fallbackName = 'attachment') {
  const rawUrl = String(file?.download_url || file?.downloadUrl || file?.preview_url || file?.previewUrl || '').trim()
  if (!rawUrl) return
  const url = normalizeProtectedDownloadUrl(rawUrl, window.location.origin)
  const filename = file?.file_name || file?.name || file?.title || fallbackName
  // 二进制文件走原生 fetch：axios 拦截器会把 Blob 当业务响应解析，和文件内容无关地报错。
  const token = localStorage.getItem('accessToken') || ''
  const response = await fetch(url.startsWith('/v1/') ? '/api' + url : url, {
    method: 'GET',
    headers: token ? { Authorization: 'Bearer ' + token } : {},
  })
  if (!response.ok) throw new Error('download failed: HTTP ' + response.status)
  saveBlob(await response.blob(), filename)
}

function saveBlob(blob: Blob, filename: string) {
  const objectUrl = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = objectUrl
  link.download = filename || 'download'
  document.body.appendChild(link)
  link.click()
  link.remove()
  // 立刻 revoke 会让部分浏览器直接取消下载：等下载真正开始再释放。
  window.setTimeout(() => URL.revokeObjectURL(objectUrl), 30_000)
}
