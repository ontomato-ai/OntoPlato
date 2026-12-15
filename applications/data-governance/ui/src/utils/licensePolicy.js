export function isDevLicenseBypassEnabled(env = import.meta.env) {
  return false
}

const TRANSIENT_LICENSE_CODES = new Set([
  'LICENSE_ADAPTER_UNAVAILABLE',
  'LICENSE_ADAPTER_HTTP_ERROR',
  'LICENSE_ADAPTER_INVALID_RESPONSE',
  'LICENSE_ADAPTER_DISABLED',
  'LICENSE_MACHINE_CODE_FAILED',
  'LICENSE_STATUS_UNAVAILABLE',
  'LICENSE_STATUS_UNCERTAIN',
  'SDK_UNAVAILABLE',
])

export function isTransientLicenseStatus(value) {
  if (!value) return true
  const code = String(
    value?.code
      || value?.response?.data?.code
      || value?.response?.data?.detail?.code
      || '',
  ).toUpperCase()
  if (TRANSIENT_LICENSE_CODES.has(code)) return true
  return Boolean(value?.request) && !value?.response
}

export function isLicenseDenied(value) {
  return value?.ok === false && !isTransientLicenseStatus(value)
}

export async function fetchLicenseStatus(getStatus, { attempts = 3, delayMs = 150 } = {}) {
  const totalAttempts = Math.max(1, Number(attempts) || 1)
  let lastError
  for (let attempt = 0; attempt < totalAttempts; attempt += 1) {
    try {
      const result = await getStatus()
      if (!isTransientLicenseStatus(result) || attempt === totalAttempts - 1) return result
    } catch (error) {
      lastError = error
      if (attempt === totalAttempts - 1) throw error
    }
    await new Promise(resolve => setTimeout(resolve, delayMs * (attempt + 1)))
  }
  throw lastError || new Error('license status unavailable')
}
