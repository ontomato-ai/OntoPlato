/* eslint-disable no-console */
// 临时验证脚本：真实登录后打开项目 8 本体治理待办中心，输出 DOM 文本。
const { chromium } = require('playwright')

const baseUrl = process.env.UI_BASE_URL || 'http://127.0.0.1:18182'
const projectId = process.env.PROJECT_ID || '8'
const targetText = process.env.TARGET_TEXT || '采购合同'

;(async () => {
  const browser = await chromium.launch({ headless: true })
  const page = await browser.newPage({ viewport: { width: 1560, height: 950 } })
  try {
    await page.goto(`${baseUrl}/login`, { waitUntil: 'domcontentloaded', timeout: 30000 })
    await page.waitForSelector('input[placeholder*="账号"]', { timeout: 20000 })
    await page.fill('input[placeholder*="账号"]', 'admin')
    await page.fill('input[placeholder*="密码"]', 'admin123')
    await page.click('button:has-text("登 录"), button:has-text("登录")')
    await page.waitForTimeout(6000)
    console.log('after-login-url:', page.url())
    await page.goto(`${baseUrl}/project/${projectId}/workbench?governance_todos=1`, { waitUntil: 'domcontentloaded', timeout: 30000 })
    try {
      await page.waitForSelector('.governance-todo-body', { timeout: 60000 })
    } catch {
      console.log('URL:', page.url())
      console.log('BODY-TEXT:', (await page.locator('body').innerText()).slice(0, 400))
      return
    }
    await page.waitForTimeout(2500)
    // 等待待办条目真正渲染（可能依赖治理摘要接口返回）
    try {
      await page.waitForSelector('.governance-todo-row', { timeout: 30000 })
    } catch {
      console.log('no rows after 30s; verdict:', (await page.locator('.governance-todo-verdict').innerText().catch(() => '<none>')).replace(/\s+/g, ' ').slice(0, 200))
      console.log('tabs:', (await page.locator('.governance-todo-group-tabs').innerText().catch(() => '<none>')).replace(/\s+/g, ' ').slice(0, 200))
      console.log('body:', (await page.locator('.governance-todo-body').innerText().catch(() => '<none>')).replace(/\s+/g, ' ').slice(0, 400))
      return
    }
    const rows = page.locator('.governance-todo-row')
    console.log('row-count:', await rows.count())
    for (let i = 0; i < Math.min(await rows.count(), 12); i += 1) {
      console.log(`ROW[${i}]:`, (await rows.nth(i).innerText()).replace(/\s+/g, ' ').slice(0, 160))
    }
    const target = rows.filter({ hasText: targetText }).first()
    if (await target.count()) {
      await target.click()
      await page.waitForTimeout(800)
      console.log('DETAIL:', (await page.locator('.governance-todo-detail').innerText()).replace(/\s+/g, ' ').slice(0, 900))
    } else {
      console.log(`no ${targetText} row found`)
    }
    await page.screenshot({ path: 'scripts/todo-center-check.png', fullPage: false })
  } finally {
    await browser.close()
  }
})().catch(error => { console.error(error); process.exit(1) })
