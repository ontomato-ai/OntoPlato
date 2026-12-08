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
    await page.goto('http://127.0.0.1:18182/project/20/workbench?governance_todos=1', { waitUntil: 'domcontentloaded' })
    await page.waitForTimeout(10000)
    try {
      await page.waitForSelector('.governance-todo-stats', { timeout: 30000 })
      console.log('stats section:', (await page.locator('.governance-todo-stats').innerText()).replace(/\s+/g, ' '))
      console.log('publish button:', await page.locator('button').filter({ hasText: '发布本体版本' }).count())
      console.log('direct-ratio issue rows:', await page.locator('.governance-todo-row').filter({ hasText: '直接映射或身份映射为主' }).count())
    } catch (error) {
      console.log('stats not found:', error.message.split('\n')[0])
    }
  } finally {
    await browser.close()
  }
})().catch(error => { console.error(error); process.exit(1) })
