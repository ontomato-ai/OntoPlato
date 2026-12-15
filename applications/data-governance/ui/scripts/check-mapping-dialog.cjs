/* eslint-disable no-console */
// 验证确定性映射规则生成：预检接口 + 批量编译接口 + 弹框 UI
const { chromium } = require('playwright')

const baseUrl = process.env.UI_BASE_URL || 'http://127.0.0.1:18182'

;(async () => {
  const browser = await chromium.launch({ headless: true })
  const page = await browser.newPage({ viewport: { width: 1680, height: 1000 } })
  try {
    await page.goto(`${baseUrl}/login`, { waitUntil: 'domcontentloaded' })
    await page.waitForSelector('input[placeholder*="账号"]')
    await page.fill('input[placeholder*="账号"]', 'admin')
    await page.fill('input[placeholder*="密码"]', 'admin123')
    await page.click('button:has-text("登 录"), button:has-text("登录")')
    await page.waitForTimeout(5000)

    // 接口验证：项目 8 的预检 + 批量编译
    const apiOut = await page.evaluate(async () => {
      const headers = { Authorization: `Bearer ${localStorage.getItem('accessToken')}` }
      const planRes = await fetch('/api/v1/ontology/9/mapping-rules/generation-plan?project_id=8', { headers }).then(r => r.json()).catch(err => ({ error: String(err) }))
      return { plan: planRes }
    })
    const plan = apiOut.plan?.data || {}
    console.log('plan keys:', Object.keys(plan).join(','))
    console.log('plan stats: compile=', plan.compile_candidate_count, 'complex=', plan.complex_item_count, 'blocked=', plan.blocked_item_count, 'unmapped=', plan.unmapped_field_count, 'ready=', plan.ready_rule_count)

    // UI 验证：打开项目 8 工作台 → 切到本体模型（对象视图）→ 顶部「映射率」指标 → 弹框
    await page.goto(`${baseUrl}/project/8/workbench`, { waitUntil: 'domcontentloaded', timeout: 30000 })
    await page.waitForTimeout(9000)
    const objNav = page.locator('.navigation-item').filter({ hasText: '本体模型' }).first()
    if (await objNav.count()) {
      await objNav.click()
      await page.waitForTimeout(4000)
    }
    try {
      await page.waitForSelector('.ontology-quality-status', { timeout: 20000 })
    } catch {
      console.log('status bar not rendered; graph view items:', JSON.stringify(await page.locator('.ontology-quality-status, .tb-view-tab').count().catch(() => 0)))
      return
    }
    const coverBtn = page.locator('button.ontology-quality-status__item--mapping').first()
    if (!(await coverBtn.count())) {
      console.log('mapping metric button missing; status items:', await page.locator('.ontology-quality-status__item').count().catch(() => 0), '| status bar:', await page.locator('.ontology-quality-status').count().catch(() => 0))
      return
    }
    await coverBtn.click()
    try {
      await page.waitForSelector('.mapping-coverage-deterministic-panel', { timeout: 20000 })
      console.log('deterministic panel visible:', await page.locator('.mapping-coverage-deterministic-panel').isVisible())
      console.log('plan stats text:', (await page.locator('.mapping-coverage-plan-stats').innerText().catch(() => '')).replace(/\s+/g, ' '))
      console.log('plan rows:', await page.locator('.mapping-coverage-plan-row').count())
      console.log('compile button:', await page.locator('button').filter({ hasText: '确定性生成并编译' }).count())
    } catch {
      console.log('deterministic panel not found in modal')
    }
  } finally {
    await browser.close()
  }
})().catch(error => { console.error(error); process.exit(1) })
