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
    const token = await page.evaluate(() => localStorage.getItem('accessToken'))
    console.log('token ok:', !!token)
    const resp = await page.request.get(
      'http://127.0.0.1:18182/api/v1/ontology/21/governance-todos?project_id=20&include_ignored=false',
      { headers: { Authorization: `Bearer ${token}` } }
    )
    const body = await resp.json()
    const data = (body && body.data) || {}
    console.log('count:', data.count, 'blocking_count:', data.blocking_count)
    for (const item of data.items || []) {
      console.log('='.repeat(100))
      console.log('kind:', item.kind, '| group:', item.group, '| issue_kind:', item.issue_kind, '| severity:', item.severity, '| blocking:', item.blocking)
      console.log('title:', item.title)
      console.log('detail:', item.detail)
      console.log('suggestion:', item.suggestion)
      console.log('actions:', JSON.stringify(item.actions))
      console.log('locator:', JSON.stringify(item.locator))
      console.log('target_text:', item.target_text)
      console.log('targets:', JSON.stringify(item.targets))
    }
  } finally {
    await browser.close()
  }
})().catch(error => { console.error(error); process.exit(1) })
