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
    for (const url of [
      'http://127.0.0.1:18182/api/v1/ontology/21/workbench-quality?project_id=20',
      'http://127.0.0.1:18182/api/v1/ontology/21/governance-todos?project_id=20&include_ignored=true',
    ]) {
      const resp = await page.request.get(url, { headers: { Authorization: `Bearer ${token}` } })
      const body = await resp.json()
      console.log('====', url.split('/api/v1')[1])
      const data = body?.data || {}
      const issues = data.quality_issues || data.items || []
      for (const item of issues) {
        if (String(item.issue_kind || '').includes('semantic_exception')) {
          console.log('kind:', item.issue_kind, '| status:', item.status, '| title:', item.title)
          console.log('detail:', item.detail)
        }
      }
      const kinds = {}
      for (const item of issues) kinds[item.issue_kind || item.kind] = (kinds[item.issue_kind || item.kind] || 0) + 1
      console.log('kinds:', JSON.stringify(kinds))
    }
  } finally {
    await browser.close()
  }
})().catch(error => { console.error(error); process.exit(1) })
