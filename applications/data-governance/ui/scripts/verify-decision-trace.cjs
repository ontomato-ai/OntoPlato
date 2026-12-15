/* eslint-disable no-console */
// 验证本体治理弹窗：建模决策留痕 TAB 已隐藏，治理入口收敛到 草稿/待提交版本/已固化版本。
const { chromium } = require('playwright')

const baseUrl = process.env.UI_BASE_URL || 'http://127.0.0.1:18182'
const projectId = process.env.PROJECT_ID || '6'

;(async () => {
  const browser = await chromium.launch({ headless: true, args: ['--disable-gpu', '--no-sandbox'] })
  const page = await browser.newPage({ viewport: { width: 1680, height: 1000 } })
  const pageErrors = []
  page.on('pageerror', err => pageErrors.push(err.message))
  try {
    await page.goto(`${baseUrl}/`, { waitUntil: 'domcontentloaded', timeout: 30000 })
    await page.evaluate(async () => {
      const fd = new URLSearchParams()
      fd.append('username', 'admin'); fd.append('password', 'admin123')
      const res = await fetch('/api/v1/auth/login', { method: 'POST', headers: { 'Content-Type': 'application/x-www-form-urlencoded' }, body: fd.toString() })
      const data = await res.json()
      const user = data.user || {}
      localStorage.setItem('accessToken', data.access_token)
      localStorage.setItem('refreshToken', data.refresh_token || '')
      localStorage.setItem('userInfo', JSON.stringify({ id: user.id, username: user.username, name: user.full_name || user.username, full_name: user.full_name || user.username, email: user.email, status: user.status || 'active', must_change_password: user.must_change_password ?? false, token_version: user.token_version ?? 1, is_superuser: user.is_superuser ?? false }))
    })
    await page.goto(`${baseUrl}/project/${projectId}/workbench?view=ontology`, { waitUntil: 'domcontentloaded', timeout: 30000 })
    await page.waitForTimeout(4000)

    // 切到本体建模画布，打开底部“状态”→本体治理弹窗
    const rail = page.locator('[class*="workbench-rail"], [class*="navigation"] button, .workbench-left-nav button', { hasText: '本体模型' }).first()
    try { await rail.click({ timeout: 8000 }) } catch {}
    await page.waitForTimeout(2000)
    const lifecycleBtn = page.locator('.ontology-quality-status__item--lifecycle').first()
    try { await lifecycleBtn.click({ timeout: 8000 }) } catch {}
    await page.waitForTimeout(1500)

    const modal = page.locator('.workbench-governance-modal')
    await modal.waitFor({ timeout: 30000 }).catch(() => null)
    if (!(await modal.count())) {
      console.log('RESULT: GOVERNANCE_MODAL_NOT_VISIBLE')
      await browser.close()
      return
    }
    const tabTexts = await modal.locator('.ant-tabs-tab').allTextContents()
    const normalizedTabs = tabTexts.map(text => text.replace(/\d+/g, '').trim()).filter(Boolean)
    console.log('governance tabs:', JSON.stringify(normalizedTabs))
    const traceHidden = !normalizedTabs.some(text => text.includes('建模决策留痕'))
    const coreTabsOk = ['草稿', '待提交版本', '已固化版本'].every(label => normalizedTabs.some(text => text.includes(label)))

    const titles = await modal.locator('.drawer-section-head strong').allTextContents().catch(() => [])
    const loadingSkeleton = await modal.locator('.governance-loading-skeleton').count()
    const errorPanel = await modal.locator('.governance-state-panel--error').count()
    console.log('section titles:', JSON.stringify(titles))
    console.log(`loading skeleton: ${loadingSkeleton}; error panel: ${errorPanel}`)

    const ok = traceHidden
      && coreTabsOk
      && titles.length > 0
      && loadingSkeleton === 0
      && errorPanel === 0
    console.log(ok ? 'RESULT: DECISION_TRACE_TAB_OK' : 'RESULT: DECISION_TRACE_TAB_BROKEN')
    console.log(pageErrors.length ? `pageErrors: ${pageErrors.join(' | ')}` : 'no page errors')
  } catch (err) {
    console.log(`RESULT: SCRIPT_ERROR ${err.message}`)
    console.log(pageErrors.length ? `pageErrors: ${pageErrors.join(' | ')}` : 'no page errors')
  } finally {
    await browser.close()
  }
})()

