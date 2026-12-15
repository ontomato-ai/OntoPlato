import { fetchLicenseStatus, isTransientLicenseStatus } from './licensePolicy.js'

const DEFAULT_VALID_TTL_MS = 60_000
const DEFAULT_TRANSIENT_TTL_MS = 5_000
const cache = new Map()
const inflight = new Map()
const keyRevisions = new Map()
let globalRevision = 0

/** Share one license-status request across the app shell and router guard. */
export async function getCoordinatedLicenseStatus(
  identityKey,
  getStatus,
  {
    force = false,
    validTtlMs = DEFAULT_VALID_TTL_MS,
    transientTtlMs = DEFAULT_TRANSIENT_TTL_MS,
  } = {},
) {
  const key = String(identityKey || 'anonymous')
  const now = Date.now()
  const cached = cache.get(key)
  if (!force && cached && cached.expiresAt > now) return cached.value
  if (!force && inflight.has(key)) return inflight.get(key)
  const requestGlobalRevision = globalRevision
  const requestKeyRevision = keyRevisions.get(key) || 0

  const request = fetchLicenseStatus(getStatus)
    .then((value) => {
      if (
        globalRevision === requestGlobalRevision
        && (keyRevisions.get(key) || 0) === requestKeyRevision
      ) {
        const ttl = isTransientLicenseStatus(value) ? transientTtlMs : validTtlMs
        cache.set(key, {
          value,
          expiresAt: Date.now() + Math.max(0, Number(ttl) || 0),
        })
      }
      return value
    })
    .finally(() => {
      if (inflight.get(key) === request) inflight.delete(key)
    })
  inflight.set(key, request)
  return request
}

export function invalidateLicenseStatus(identityKey) {
  if (identityKey === undefined || identityKey === null) {
    globalRevision += 1
    cache.clear()
    inflight.clear()
    return
  }
  const key = String(identityKey || 'anonymous')
  keyRevisions.set(key, (keyRevisions.get(key) || 0) + 1)
  cache.delete(key)
  inflight.delete(key)
}
