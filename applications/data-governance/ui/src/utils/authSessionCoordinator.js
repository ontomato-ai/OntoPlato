import { t } from '@/i18n'
const AUTH_STORAGE_KEYS = [
  'accessToken',
  'refreshToken',
  'userInfo',
  'permissionSnapshot',
  'currentProjectId',
]

function createSessionExpiredError(cause) {
  const error = new Error(t('登录状态已失效'))
  error.code = 'AUTH_SESSION_EXPIRED'
  if (cause) error.cause = cause
  return error
}

export function createAuthSessionCoordinator({
  storage,
  refreshSession,
  redirectToLogin,
}) {
  let refreshPromise = null
  let expirationStarted = false

  const expireSession = () => {
    if (expirationStarted) return
    expirationStarted = true
    for (const key of AUTH_STORAGE_KEYS) storage.removeItem(key)
    redirectToLogin()
  }

  const refreshAccessToken = async () => {
    if (expirationStarted) throw createSessionExpiredError()

    const currentRefreshToken = storage.getItem('refreshToken')
    if (!currentRefreshToken) {
      expireSession()
      throw createSessionExpiredError()
    }

    if (!refreshPromise) {
      refreshPromise = Promise.resolve()
        .then(() => refreshSession(currentRefreshToken))
        .then((payload) => {
          const accessToken = String(payload?.access_token || '').trim()
          if (!accessToken) throw new Error('Refresh response did not include an access token')
          const nextRefreshToken = String(payload?.refresh_token || currentRefreshToken).trim()
          storage.setItem('refreshToken', nextRefreshToken)
          storage.setItem('accessToken', accessToken)
          return accessToken
        })
        .catch((error) => {
          expireSession()
          throw createSessionExpiredError(error)
        })
        .finally(() => {
          refreshPromise = null
        })
    }

    return refreshPromise
  }

  return {
    refreshAccessToken,
    expireSession,
  }
}
