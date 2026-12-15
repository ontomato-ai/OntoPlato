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
    await page.waitForTimeout(4000)
    await page.locator('.ontology-quality-status__item--mapping').first().click()
    await page.waitForSelector('.workbench-mapping-coverage-modal .mapping-coverage-tabs', { timeout: 30000 })
    const tabs = await page.locator('.workbench-mapping-coverage-modal .ant-tabs-tab').allInnerTexts()
    console.log('tabs:', tabs.map(t => t.replace(/\s+/g, ' ').trim()))
    console.log('overview visible:', await page.locator('.workbench-mapping-coverage-modal .mapping-coverage-summary').isVisible())
    console.log('verdict text:', (await page.locator('.workbench-mapping-coverage-modal .mapping-coverage-verdict-copy strong').innerText().catch(() => '')))
    // 切到「生成与编译」
    await page.locator('.workbench-mapping-coverage-modal .ant-tabs-tab').filter({ hasText: '生成与编译' }).first().click()
    await page.waitForTimeout(1200)
    console.log('plan stats:', (await page.locator('.workbench-mapping-coverage-modal .mapping-coverage-plan-stats').innerText().catch(() => '(none)')).replace(/\s+/g, ' ').trim())
    const complexGroup = page.locator('.workbench-mapping-coverage-modal .mapping-coverage-plan-group').filter({ hasText: '需要语义决策' })
    console.log('complex group visible:', await complexGroup.count() > 0)
    console.log('complex AI button:', await complexGroup.locator('button').filter({ hasText: 'AI 批量生成' }).count())
    const complexRows = await complexGroup.locator('.mapping-coverage-plan-row').count()
    console.log('complex rows rendered (cap 5):', complexRows)
    // 点击「AI 批量生成这些复杂规则」→ 关闭弹框并预填 AI 草稿（不自动发送）
    const aiComplexBtn = complexGroup.locator('button').filter({ hasText: 'AI 批量生成' }).first()
    if (await aiComplexBtn.count()) {
      await aiComplexBtn.click()
      await page.waitForTimeout(3000)
      console.log('modal closed after AI complex click:', !(await page.locator('.workbench-mapping-coverage-modal').isVisible().catch(() => false)))
      const composer = page.locator('textarea.c-input').first()
      const draft = await composer.inputValue().catch(() => '')
      console.log('composer draft head:', draft.replace(/\s+/g, ' ').trim().slice(0, 140))
      console.log('draft mentions complex:', draft.includes('复杂映射规则批量生成'), '| no per-item confirm:', draft.includes('不要逐项向用户确认'))
    }
    // 重新打开弹框切到「对象明细」验证搜索与分块
    await page.locator('.ontology-quality-status__item--mapping').first().click()
    await page.waitForTimeout(2500)
    // 切到「对象明细」
    await page.locator('.workbench-mapping-coverage-modal .ant-tabs-tab').filter({ hasText: '对象明细' }).first().click()
    await page.waitForTimeout(800)
    console.log('object search visible:', await page.locator('.workbench-mapping-coverage-modal .mapping-coverage-object-search').isVisible())
    console.log('object heads:', await page.locator('.workbench-mapping-coverage-modal .mapping-coverage-object-head').count())
    const head = page.locator('.workbench-mapping-coverage-modal .mapping-coverage-object-head').first()
    await head.click()
    await page.waitForTimeout(800)
    const attrRows = await page.locator('.workbench-mapping-coverage-modal .mapping-coverage-attribute').count()
    console.log('attribute rows after expand (cap 40):', attrRows)
    // 搜索过滤
    await page.locator('.workbench-mapping-coverage-modal .mapping-coverage-object-search input').fill('客服会话')
    await page.waitForTimeout(800)
    console.log('object heads after search:', await page.locator('.workbench-mapping-coverage-modal .mapping-coverage-object-head').count())
  } finally {
    await browser.close()
  }
})().catch(error => { console.error('SCRIPT ERROR:', String(error).split('\n')[0]); process.exit(1) })
