/** 仅检查缓存令牌格式与过期时间；真实身份/授权始终由服务端验证。 */
export function isStoredAccessTokenCurrent(token, now = Date.now()) {
  try {
    const parts = String(token || '').split('.')
    if (parts.length !== 3 || !parts[1]) return false
    const base64 = parts[1].replace(/-/g, '+').replace(/_/g, '/')
    const payload = JSON.parse(atob(base64.padEnd(Math.ceil(base64.length / 4) * 4, '=')))
    return typeof payload?.exp === 'number'
      && Number.isFinite(payload.exp)
      && payload.exp * 1000 > now
  } catch {
    return false
  }
}
