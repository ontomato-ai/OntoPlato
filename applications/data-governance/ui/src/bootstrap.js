/**
 * 应用入口引导。
 *
 * 顺序很关键：**先加载当前语言的语言包，再动态载入 main.js**。
 * 原因：仓库里有大量模块级常量会直接调用 `t()`（例如 `workbenchConfig.js`、
 * `glossary.js` 里的标签表），它们在模块被求值的那一刻就固化了字符串。
 * 只有让语言包先就绪，这些常量才能拿到正确语言；否则非中文用户会看到一批
 * 永远停在中文的标签，且刷新也不会变。
 */
import { setupI18n } from './i18n'
import { applyUiLocale } from './i18n/ui'
import { getActiveLocale } from './i18n'
import { t } from '@/i18n'


async function ensureFusionAccessToken() {
  // 嵌入平台时用平台 token 换治理会话；项目号缺失（/project/0/）时由后端按当前域解析并改写地址。
  const platformToken = window.localStorage.getItem('data_agent_token')
  if (!platformToken) return
  const params = new URLSearchParams(window.location.search)
  const rawProject = params.get('projectId') || params.get('project_id') || ''
  const projectId = /^[1-9]\d*$/.test(rawProject) ? rawProject : ''
  try {
    const query = projectId ? `?projectId=${encodeURIComponent(projectId)}` : ''
    const response = await fetch(`/api/datagov-session${query}`, {
      method: 'POST',
      headers: { tk: platformToken },
    })
    if (!response.ok) return
    const body = await response.json()
    if (body && typeof body.accessToken === 'string' && body.accessToken) {
      window.localStorage.setItem('accessToken', body.accessToken)
    }
    if (!projectId && body && body.projectId) {
      const nextPath = window.location.pathname.replace(/\/project\/0(?=\/|$)/, `/project/${body.projectId}`)
      if (nextPath !== window.location.pathname) {
        window.history.replaceState(window.history.state, '', `${nextPath}${window.location.search}${window.location.hash}`)
      }
    }
  } catch {
    // 换票失败保留现状，由后续接口错误提示暴露。
  }
}

async function boot() {
  const compatibility = window.__APP_BROWSER_COMPATIBILITY__

  if (!compatibility || !compatibility.compatible) return

  // 语言初始化失败不应阻塞应用启动：最差情况是回落简体中文原文
  try {
    await setupI18n()
  } catch (error) {
    console.error(t('[i18n] 语言包初始化失败，回落简体中文'), error)
  }

  try {
    await applyUiLocale(getActiveLocale())
  } catch (error) {
    console.error(t('[i18n] 组件库语言包初始化失败'), error)
  }

  await ensureFusionAccessToken()
  const { mountApp } = await import('./main.js')
  {
    document.documentElement.dataset.datagovShell = 'ontoplato'
  }
  mountApp()
  window.__APP_STARTUP_RECOVERY__?.markMounted()
}

boot().catch((error) => {
  const compatibility = window.__APP_BROWSER_COMPATIBILITY__
  if (compatibility && compatibility.showStartupFailure) {
    compatibility.showStartupFailure(error)
  } else {
    console.error(t('[bootstrap] 应用启动失败'), error)
  }
})
