/* eslint-disable no-console */
const { chromium } = require('playwright')
;(async () => {
  const browser = await chromium.launch({ headless: true })
  const page = await browser.newPage({ viewport: { width: 1680, height: 1000 } })
  const errors = []
  page.on('pageerror', err => errors.push(`pageerror: ${err.message}`))
  page.on('console', msg => { if (msg.type() === 'error') errors.push(`console.error: ${msg.text().slice(0, 200)}`) })
  try {
    await page.goto('http://127.0.0.1:18182/login', { waitUntil: 'domcontentloaded' })
    await page.waitForSelector('input[placeholder*="账号"]')
    await page.fill('input[placeholder*="账号"]', 'admin')
    await page.fill('input[placeholder*="密码"]', 'admin123')
    await page.click('button:has-text("登 录"), button:has-text("登录")')
    await page.waitForTimeout(5000)
    await page.goto('http://127.0.0.1:18182/project/12/workbench?governance_todos=1', { waitUntil: 'domcontentloaded' })
    await page.waitForSelector('.governance-todo-row', { timeout: 45000 })
    await page.waitForTimeout(1500)
    const row = page.locator('.governance-todo-row').filter({ hasText: '尚未完成字段映射' }).first()
    if (!(await row.count())) { console.log('target row not found'); return }
    await row.click()
    await page.waitForTimeout(600)
    const openCanvas = page.locator('.governance-todo-detail-actions button').filter({ hasText: '打开映射画布' }).first()
    if (await openCanvas.count()) {
      await openCanvas.click()
      try {
        await page.waitForSelector('.mapping-rule-canvas', { timeout: 30000 })
        console.log('rule canvas open: true')
        console.log('canvas nodes:', await page.locator('.rule-canvas-node').count().catch(() => 0))
      } catch {
        console.log('rule canvas open: timeout')
      }
    } else {
      console.log('打开映射画布 button not found; buttons:', JSON.stringify(await page.locator('.governance-todo-detail-actions button').allInnerTexts().catch(() => [])))
    }
    console.log('JS errors:', errors.length ? errors.slice(0, 6) : 'none')
  } finally {
    await browser.close()
  }
})().catch(error => { console.error(error); process.exit(1) })
