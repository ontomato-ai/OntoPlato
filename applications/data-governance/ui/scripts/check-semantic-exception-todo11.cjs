/* eslint-disable no-console */
const { chromium } = require('playwright')
;(async () => {
  const browser = await chromium.launch({ headless: true })
  const page = await browser.newPage({ viewport: { width: 1680, height: 1000 } })
  try {
    await page.goto('http://127.0.0.1:18182/login', { waitUntil: 'domcontentloaded' })
    await page.waitForSelector('input[placeholder*="账号"]')
    await page.fill('input[placeholder*="账号"]', 'admin')
    await page.fill('input[placeholder*="密码"]', 'admin123')
    await page.click('button:has-text("登 录"), button:has-text("登录")')
    await page.waitForTimeout(5000)
    await page.goto('http://127.0.0.1:18182/project/20/workbench', { waitUntil: 'domcontentloaded' })
    await page.waitForTimeout(14000)
    // 页头「治理待办」打开待办中心
    await page.locator('.project-governance-trigger').first().click()
    await page.waitForSelector('.governance-todo-row', { timeout: 30000 })
    await page.locator('.governance-todo-row').filter({ hasText: '部分源字段证据不足' }).click()
    await page.waitForTimeout(1000)
    const detail = page.locator('.governance-todo-detail')
    console.log('buttons:', (await detail.locator('.governance-todo-detail-actions button').allInnerTexts()).map(t => t.replace(/\s+/g, '')))
    const suggestion = await detail.locator('section').filter({ hasText: '处理建议' }).innerText()
    console.log('suggestion head:', suggestion.replace(/\s+/g, ' ').trim().slice(0, 90))
    await detail.locator('button').filter({ hasText: '查看字段覆盖' }).first().click()
    await page.waitForTimeout(3000)
    console.log('todo modal visible:', await page.locator('.workbench-governance-todo-modal').isVisible().catch(() => false))
    const coverageVisible = await page.locator('.workbench-coverage-modal').isVisible().catch(() => false)
    console.log('coverage modal visible:', coverageVisible)
    if (coverageVisible) {
      const title = await page.locator('.coverage-modal-title').innerText().catch(() => '')
      console.log('coverage modal title:', title.replace(/\s+/g, ' ').trim())
      const body = await page.locator('.workbench-coverage-modal').innerText()
      console.log('coverage modal body head:', body.replace(/\s+/g, ' ').trim().slice(0, 260))
    }
  } finally {
    await browser.close()
  }
})().catch(error => { console.error('SCRIPT ERROR:', String(error).split('\n')[0]); process.exit(1) })
