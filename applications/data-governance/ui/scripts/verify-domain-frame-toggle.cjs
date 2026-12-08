/* eslint-disable no-console */
// 验证关系图谱的分域边框块开关：默认显示，点击后隐藏并保持节点/手柄不变，再点恢复。
const { chromium } = require('playwright')

const baseUrl = process.env.UI_BASE_URL || 'http://127.0.0.1:18182'
const projectId = process.env.PROJECT_ID || '6'

;(async () => {
  const browser = await chromium.launch({ headless: true, args: ['--disable-gpu', '--no-sandbox'] })
  const page = await browser.newPage({ viewport: { width: 1720, height: 1000 } })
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
    await page.waitForTimeout(5000)
    const rail = page.locator('[class*="workbench-rail"], [class*="navigation"] button, .workbench-left-nav button', { hasText: '本体模型' }).first()
    try { await rail.click({ timeout: 8000 }) } catch {}
    await page.locator('.relation-connection-handle').first().waitFor({ timeout: 25000 }).catch(() => null)
    await page.waitForTimeout(1200)

    const toggle = page.locator('[aria-label="隐藏各业务分域的边框块"], [aria-label="显示各业务分域的边框块"]').first()
    if (!(await toggle.count())) {
      console.log('RESULT: NO_DOMAIN_FRAME_TOGGLE')
      await browser.close()
      return
    }
    const label = async () => (await toggle.getAttribute('aria-label')) || ''
    const handleCount = async () => page.locator('.relation-connection-handle').count()

    const initialLabel = await label()
    const activeClassInitial = await toggle.evaluate(el => el.classList.contains('active'))
    const handlesBefore = await handleCount()
    console.log('initial:', JSON.stringify(initialLabel), '| active class:', activeClassInitial, '| handles:', handlesBefore)

    await toggle.click({ timeout: 4000 })
    await page.waitForTimeout(1200)
    const hiddenLabel = await label()
    const activeClassHidden = await toggle.evaluate(el => el.classList.contains('active'))
    const handlesHidden = await handleCount()
    console.log('after hide:', JSON.stringify(hiddenLabel), '| active class:', activeClassHidden, '| handles:', handlesHidden)

    await toggle.click({ timeout: 4000 })
    await page.waitForTimeout(1200)
    const restoredLabel = await label()
    const activeClassRestored = await toggle.evaluate(el => el.classList.contains('active'))
    const handlesRestored = await handleCount()
    console.log('after restore:', JSON.stringify(restoredLabel), '| active class:', activeClassRestored, '| handles:', handlesRestored)

    const ok = initialLabel.includes('隐藏')
      && activeClassInitial
      && hiddenLabel.includes('显示')
      && !activeClassHidden
      && handlesHidden === handlesBefore
      && restoredLabel.includes('隐藏')
      && activeClassRestored
      && handlesRestored === handlesBefore
      && !pageErrors.length
    console.log(ok ? 'RESULT: DOMAIN_FRAME_TOGGLE_OK' : 'RESULT: DOMAIN_FRAME_TOGGLE_CHECK_FAILED')
    console.log(pageErrors.length ? `pageErrors: ${pageErrors.join(' | ')}` : 'no page errors')
  } catch (err) {
    console.log(`RESULT: SCRIPT_ERROR ${err.message}`)
    console.log(pageErrors.length ? `pageErrors: ${pageErrors.join(' | ')}` : 'no page errors')
  } finally {
    await browser.close()
  }
})()
