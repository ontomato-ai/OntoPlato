import request from '@/utils/request'
import { normalizeProtectedDownloadUrl } from './protectedDownloadUrl'

export async function downloadProtectedFile(file: any, fallbackName = 'attachment') {
  const rawUrl = String(file?.download_url || file?.downloadUrl || file?.preview_url || file?.previewUrl || '').trim()
  if (!rawUrl) return
  const url = normalizeProtectedDownloadUrl(rawUrl, window.location.origin)
  const filename = file?.file_name || file?.name || file?.title || fallbackName
  const payload = await request<Blob>({
    url,
    method: 'GET',
    responseType: 'blob',
  })
  saveBlob(payload, filename)
}

function saveBlob(blob: Blob, filename: string) {
  const objectUrl = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = objectUrl
  link.download = filename || 'download'
  document.body.appendChild(link)
  link.click()
  link.remove()
  URL.revokeObjectURL(objectUrl)
}
