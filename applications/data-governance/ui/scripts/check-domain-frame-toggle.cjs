/* eslint-disable no-console */
const { chromium } = require('playwright')
;(async () => {
  const browser = await chromium.launch({ headless: true })
  const page = await browser.newPage({ viewport: { width: 1680, height: 1000 } })
  page.on('pageerror', err => console.log('PAGE EXCEPTION:', String(err).slice(0, 200)))
  try {
    await page.goto('http://127.0.0.1:18182/login', { waitUntil: 'domcontentloaded' })
    await page.waitForSelector('input[placeholder*="账号"]')
    await page.fill('input[placeholder*="账号"]', 'admin')
    await page.fill('input[placeholder*="密码"]', 'admin123')
    await page.click('button:has-text("登 录"), button:has-text("登录")')
    await page.waitForTimeout(5000)
    await page.goto('http://127.0.0.1:18182/project/20/workbench', { waitUntil: 'domcontentloaded' })
    await page.waitForTimeout(14000)
    await page.locator('.navigation-item').filter({ hasText: '本体模型' }).first().click()
    await page.waitForTimeout(5000)
    // 切到关系图谱视图
    const relationTab = page.locator('.tb-view-tab').filter({ hasText: '关系图谱' }).first()
    console.log('relation tab:', await relationTab.count())
    await relationTab.click()
    await page.waitForTimeout(5000)
    // 分域边框块开关
    const frameToggle = page.locator('button[aria-label*="分域的边框块"]').first()
    console.log('frame toggle:', await frameToggle.count())
    const beforeLabel = await frameToggle.getAttribute('aria-label').catch(() => '')
    console.log('toggle label before:', beforeLabel)
    await frameToggle.click()
    await page.waitForTimeout(3000)
    const afterLabel = await frameToggle.getAttribute('aria-label').catch(() => '')
    console.log('toggle label after:', afterLabel)
    // 再次点击恢复
    await frameToggle.click()
    await page.waitForTimeout(3000)
    console.log('toggle label restored:', await frameToggle.getAttribute('aria-label').catch(() => ''))
    console.log('graph stage present:', await page.locator('.graph-stage').count() > 0)
  } finally {
    await browser.close()
  }
})().catch(error => { console.error('SCRIPT ERROR:', String(error).split('\n')[0]); process.exit(1) })
