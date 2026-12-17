export function normalizeProtectedDownloadUrl(rawUrl: string, origin = '') {
  const value = String(rawUrl || '').trim()
  if (!value) return ''
  let pathname = value
  try {
    const base = origin || 'http://localhost'
    const parsed = new URL(value, base)
    if (origin && parsed.origin !== origin) return value
    pathname = `${parsed.pathname}${parsed.search || ''}`
  } catch {
    pathname = value
  }
  return pathname.startsWith('/api/') ? pathname.slice(4) : pathname
}
