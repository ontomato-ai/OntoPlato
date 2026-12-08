/* eslint-disable no-console */
// 验证：点击本体模型树中的业务域只联动过滤关系图谱，不再打开右侧详情浮框。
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

    const domainRow = page.locator('.tree-node-title--ontology-domain').first()
    if (!(await domainRow.count())) {
      console.log('RESULT: NO_DOMAIN_ROW')
      await browser.close()
      return
    }

    // 1) 直接点击域：不应打开详情浮框
    await domainRow.locator('.tree-node-name').first().click({ timeout: 5000 }).catch(() => null)
    await page.waitForTimeout(1200)
    const panelAfterDomainClick = await page.locator('.resource-detail-panel').count()
    console.log('resource panel count after domain click:', panelAfterDomainClick)

    // 2) 先通过画布点开对象浮框，再点域：浮框应被关闭
    const wrapBox = await page.locator('.workbench-relation-graph-wrap').first().boundingBox()
    const handles = await page.locator('.relation-connection-handle').evaluateAll(els => els.map(el => ({
      x: parseFloat(el.style.left) || 0,
      y: parseFloat(el.style.top) || 0,
    })))
    let panelOpenedByObject = false
    if (wrapBox && handles.length) {
      for (const handle of handles.slice(0, 4)) {
        if (panelOpenedByObject) break
        for (const offsetX of [38, 32, 42]) {
          if (panelOpenedByObject) break
          await page.mouse.click(wrapBox.x + handle.x - offsetX, wrapBox.y + handle.y)
          await page.waitForTimeout(700)
          const panel = page.locator('.resource-detail-panel')
          if (await panel.count()) {
            const text = await panel.textContent().catch(() => '')
            if (text.includes('对象定义')) panelOpenedByObject = true
          }
        }
      }
    }
    console.log('object panel opened via canvas:', panelOpenedByObject)
    if (panelOpenedByObject) {
      await domainRow.locator('.tree-node-name').first().click({ timeout: 5000 }).catch(() => null)
      await page.waitForTimeout(1200)
    }
    const panelAfterDomainClickAgain = await page.locator('.resource-detail-panel').count()
    console.log('resource panel count after domain click (with object panel open):', panelAfterDomainClickAgain)

    const ok = panelAfterDomainClick === 0 && panelAfterDomainClickAgain === 0 && !pageErrors.length
    console.log(ok ? 'RESULT: DOMAIN_PANEL_REMOVED_OK' : 'RESULT: DOMAIN_PANEL_CHECK_FAILED')
    console.log(pageErrors.length ? `pageErrors: ${pageErrors.join(' | ')}` : 'no page errors')
  } catch (err) {
    console.log(`RESULT: SCRIPT_ERROR ${err.message}`)
    console.log(pageErrors.length ? `pageErrors: ${pageErrors.join(' | ')}` : 'no page errors')
  } finally {
    await browser.close()
  }
})()
