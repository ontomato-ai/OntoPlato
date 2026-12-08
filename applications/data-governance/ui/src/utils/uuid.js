const byteHex = byte => byte.toString(16).padStart(2, '0')

function randomBytes(source) {
  const bytes = new Uint8Array(16)
  if (typeof source?.getRandomValues === 'function') {
    try {
      source.getRandomValues(bytes)
      return bytes
    } catch {
      // 非安全上下文或受限环境继续使用本地随机回退。
    }
  }
  for (let index = 0; index < bytes.length; index++) bytes[index] = Math.floor(Math.random() * 256)
  return bytes
}

// randomUUID 只存在于安全上下文；导入幂等键仍需在 HTTP/旧浏览器中可用。
export function createUuid(source = globalThis.crypto) {
  if (typeof source?.randomUUID === 'function') {
    try {
      const value = source.randomUUID()
      if (typeof value === 'string' && value) return value
    } catch {
      // 回退到 getRandomValues 或 Math.random。
    }
  }
  const bytes = randomBytes(source)
  bytes[6] = (bytes[6] & 0x0f) | 0x40
  bytes[8] = (bytes[8] & 0x3f) | 0x80
  const hex = Array.from(bytes, byteHex).join('')
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`
}
