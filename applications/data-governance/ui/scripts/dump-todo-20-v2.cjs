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
    const resp = await page.request.get(
      'http://127.0.0.1:18182/api/v1/ontology/21/governance-todos?project_id=20&include_ignored=false',
      { headers: { Authorization: `Bearer ${token}` } }
    )
    const body = await resp.json()
    for (const item of (body?.data?.items || [])) {
      if (item.issue_kind === 'source_field_semantic_exception' || item.issue_kind === 'semantic_only_relationship_not_materialized') {
        console.log('====', item.issue_kind)
        console.log('source:', item.source, '| title:', item.title)
        console.log('detail:', item.detail)
        console.log('actions:', JSON.stringify(item.actions))
        console.log('locator:', JSON.stringify(item.locator))
        console.log('target_text:', item.target_text)
      }
    }
  } finally {
    await browser.close()
  }
})().catch(error => { console.error(error); process.exit(1) })
