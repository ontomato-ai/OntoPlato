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
    // 切到本体模型视图，出现质量状态栏
    await page.locator('.navigation-item').filter({ hasText: '本体模型' }).first().click()
    await page.waitForTimeout(4000)
    const mappingEntry = page.locator('.ontology-quality-status__item--mapping').first()
    console.log('mapping status entry:', await mappingEntry.count())
    await mappingEntry.click()
    await page.waitForSelector('.workbench-mapping-coverage-modal .mapping-coverage-modal-body', { timeout: 30000 })
    // 1) 统计栏单行紧凑（等渲染稳定后再测）
    await page.waitForTimeout(1500)
    const summary = page.locator('.workbench-mapping-coverage-modal .mapping-coverage-summary')
    const box = await summary.boundingBox()
    console.log('summary box height:', box ? Math.round(box.height) : null)
    const articles = page.locator('.workbench-mapping-coverage-modal .mapping-coverage-summary article')
    console.log('summary articles:', await articles.count())
    const tops = []
    for (let i = 0; i < Math.min(await articles.count(), 6); i++) {
      const b = await articles.nth(i).boundingBox()
      tops.push(Math.round(b?.y || 0))
    }
    console.log('article tops (should be same):', tops.join(','))
    // 2) 关闭按钮与标题按钮不重叠
    const closeBtn = page.locator('.workbench-mapping-coverage-modal .ant-modal-close').first()
    const aiBtn = page.locator('.workbench-mapping-coverage-modal .mapping-coverage-generate-action').first()
    const cb = await closeBtn.boundingBox()
    const ab = await aiBtn.boundingBox()
    console.log('close box:', JSON.stringify(cb), '| ai button box:', JSON.stringify(ab))
    const overlap = cb && ab && !(cb.x + cb.width <= ab.x || ab.x + ab.width <= cb.x)
    console.log('close vs AI button horizontal overlap:', overlap)
    // 3) 规则画布入口与弹框一致性：展开对象 → 打开规则画布 → 点“生成并编译映射规则”
    const objectHead = page.locator('.workbench-mapping-coverage-modal .mapping-coverage-object-head').first()
    console.log('object heads:', await objectHead.count())
    if (await objectHead.count()) {
      await objectHead.click()
      await page.waitForTimeout(600)
      const openRuleBtn = page.locator('.workbench-mapping-coverage-modal .mapping-coverage-open-rule').first()
      console.log('open-rule-canvas buttons:', await openRuleBtn.count())
      if (await openRuleBtn.count()) {
        await openRuleBtn.click()
        await page.waitForTimeout(4000)
        const canvasPresent = await page.locator('.mapping-rule-canvas').count()
        const canvasBtn = page.locator('.rule-canvas-generate-action').first()
        console.log('rule canvas present:', canvasPresent > 0, '| generate button:', await canvasBtn.count())
        // 若画布未在头less下渲染，改走 URL 深链激活规则视图再验证按钮→统一弹框
        if (!(await canvasBtn.count())) {
          await page.goto('http://127.0.0.1:18182/project/20/workbench?view=ontology&canvas=mapping', { waitUntil: 'domcontentloaded' })
          await page.waitForTimeout(10000)
          console.log('after deep link -> canvas present:', await page.locator('.mapping-rule-canvas').count() > 0,
            '| generate button:', await page.locator('.rule-canvas-generate-action').count())
        }
        if (await canvasBtn.count()) {
          const modalVisibleBefore = await page.locator('.workbench-mapping-coverage-modal').isVisible().catch(() => false)
          await canvasBtn.click()
          await page.waitForTimeout(3000)
          const modalVisibleAfter = await page.locator('.workbench-mapping-coverage-modal').isVisible().catch(() => false)
          console.log('mapping modal visible before canvas click:', modalVisibleBefore, '| after:', modalVisibleAfter)
        }
      }
    }
  } finally {
    await browser.close()
  }
})().catch(error => { console.error('SCRIPT ERROR:', String(error).split('\n')[0]); process.exit(1) })
