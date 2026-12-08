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
    await page.goto('http://127.0.0.1:18182/project/8/workbench', { waitUntil: 'domcontentloaded' })
    await page.waitForTimeout(8000)
    // 打开右上角会话下拉
    const select = page.locator('.title-conversation-select').first()
    if (!(await select.count())) { console.log('conversation select not found'); return }
    await select.click()
    await page.waitForTimeout(800)
    const options = page.locator('.head-conversation-dropdown .conversation-select-option, .ant-select-dropdown .conversation-select-option')
    console.log('option rows:', await options.count())
    console.log('yellow unread dots:', await page.locator('.conversation-option-unread-dot').count().catch(() => 0))
    console.log('status dots:', await page.locator('.conversation-option-status-dot').count().catch(() => 0))
    // 检查第一行 meta 是否在标题下方（同列）而非右侧
    const first = options.first()
    if (await first.count()) {
      const layout = await first.evaluate(el => {
        const title = el.querySelector('.conversation-option-title')
        const meta = el.querySelector('.conversation-option-meta')
        if (!title || !meta) return 'missing title/meta'
        const t = title.getBoundingClientRect()
        const m = meta.getBoundingClientRect()
        return `title(x=${Math.round(t.x)},y=${Math.round(t.y)}) meta(x=${Math.round(m.x)},y=${Math.round(m.y)}) below=${m.y > t.y}`
      })
      console.log('first row layout:', layout)
    }
    await page.screenshot({ path: 'scripts/conv-dropdown-check.png', fullPage: false })
  } finally {
    await browser.close()
  }
})().catch(error => { console.error(error); process.exit(1) })
