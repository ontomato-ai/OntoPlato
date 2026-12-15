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
    const out = await page.evaluate(async () => {
      const headers = { Authorization: 'Bearer ' + localStorage.getItem('accessToken') }
      const onts = await fetch('/api/v1/ontology/?project_id=20', { headers }).then(r => r.json())
      const list = onts?.data?.items || onts?.data || []
      const ont = list[0]
      const todos = await fetch(`/api/v1/ontology/${ont.id}/governance-todos?project_id=20&include_ignored=true`, { headers }).then(r => r.json())
      const items = todos?.data?.items || []
      return {
        stale: items.filter(i => (i.title || '').includes('分析结论可能过期') || (i.title || '').includes('结构在最近一次来源关系语义分析')).length,
        total: items.length,
      }
    })
    console.log(JSON.stringify(out))
  } finally {
    await browser.close()
  }
})().catch(error => { console.error(error); process.exit(1) })
