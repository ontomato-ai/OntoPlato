import { t } from '@/i18n'

function normalizeGuideSelector(highlight = {}) {
  const guideKey = String(highlight.guide_key || highlight.guideKey || '').trim()
  if (guideKey) return `[data-ai-guide="${escapeCssIdent(guideKey)}"]`
  return String(highlight.selector || '').trim()
}

function escapeCssIdent(value) {
  if (typeof CSS !== 'undefined' && typeof CSS.escape === 'function') {
    return CSS.escape(value)
  }
  return String(value).replace(/["\\]/g, '\\$&')
}

function waitForElement(selector, timeoutMs = 3200) {
  if (!selector) return Promise.resolve(null)
  const existing = document.querySelector(selector)
  if (existing) return Promise.resolve(existing)
  return new Promise((resolve) => {
    const startedAt = Date.now()
    const timer = window.setInterval(() => {
      const element = document.querySelector(selector)
      if (element || Date.now() - startedAt > timeoutMs) {
        window.clearInterval(timer)
        resolve(element || null)
      }
    }, 80)
  })
}

function routeTarget(action = {}) {
  const route = action.route && typeof action.route === 'object' ? action.route : {}
  if (route.path && route.query) return { path: route.path, query: route.query }
  if (route.path) return route.path
  if (route.name) return { name: route.name, params: route.params || {}, query: route.query || {} }
  return null
}

function sameRoute(currentRoute, target) {
  if (!target) return true
  if (typeof target === 'string') return currentRoute.fullPath === target || currentRoute.path === target
  if (target.path) {
    const targetQuery = target.query && typeof target.query === 'object' ? target.query : {}
    const samePath = currentRoute.path === target.path
    const sameQuery = Object.entries(targetQuery).every(([key, value]) => String(currentRoute.query?.[key] ?? '') === String(value))
    return samePath && sameQuery
  }
  if (target.name && currentRoute.name === target.name) return true
  return false
}

function clearGuide() {
  document.querySelectorAll('.ai-guide-highlight').forEach((element) => {
    element.classList.remove('ai-guide-highlight')
  })
  document.querySelectorAll('.ai-guide-overlay').forEach((element) => element.remove())
}

function placeOverlay(element, highlight = {}) {
  const rect = element.getBoundingClientRect()
  const overlay = document.createElement('div')
  overlay.className = 'ai-guide-overlay'
  overlay.innerHTML = `
    <strong>${escapeHtml(highlight.title || t('看这里'))}</strong>
    <span>${escapeHtml(highlight.description || t('这里是当前操作入口。'))}</span>
  `
  document.body.appendChild(overlay)
  const overlayRect = overlay.getBoundingClientRect()
  const top = Math.max(12, rect.top - overlayRect.height - 12)
  const left = Math.min(
    Math.max(12, rect.left + rect.width / 2 - overlayRect.width / 2),
    Math.max(12, window.innerWidth - overlayRect.width - 12),
  )
  overlay.style.left = `${left}px`
  overlay.style.top = `${top}px`
}

function escapeHtml(value) {
  return String(value || '').replace(/[&<>"']/g, (char) => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#39;',
  }[char]))
}

async function runGuideAction(router, currentRoute, action) {
  if (!action || action.type !== 'ui_guide' || action.auto_execute !== true) return
  const target = routeTarget(action)
  if (target && !sameRoute(currentRoute, target)) {
    await router.push(target)
    await new Promise((resolve) => window.setTimeout(resolve, 180))
  }
  const highlights = Array.isArray(action.highlights) ? action.highlights : []
  const highlight = highlights[0] || {}
  const selector = normalizeGuideSelector(highlight)
  const element = await waitForElement(selector)
  clearGuide()
  if (!element) return
  element.scrollIntoView({ behavior: 'smooth', block: 'center', inline: 'center' })
  element.classList.add('ai-guide-highlight')
  placeOverlay(element, highlight)
  window.setTimeout(clearGuide, 9000)
}

export function createUiGuideRuntime({ router, route }) {
  async function handle(event) {
    const actions = Array.isArray(event?.detail?.actions) ? event.detail.actions : []
    for (const action of actions) {
      await runGuideAction(router, route, action)
    }
  }
  window.addEventListener('ai-runtime:ui-guide', handle)
  return {
    dispose() {
      window.removeEventListener('ai-runtime:ui-guide', handle)
      clearGuide()
    },
  }
}
