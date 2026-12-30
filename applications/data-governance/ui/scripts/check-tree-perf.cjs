/* eslint-disable no-console */
// 验证树渲染优化：数据来源树、本体对象树（虚拟滚动）、结构图与待办中心回归
const { chromium } = require('playwright')

const baseUrl = process.env.UI_BASE_URL || 'http://127.0.0.1:18182'

;(async () => {
  const browser = await chromium.launch({ headless: true })
  const page = await browser.newPage({ viewport: { width: 1680, height: 1000 } })
  const errors = []
  page.on('pageerror', err => errors.push(`pageerror: ${err.message}`))
  page.on('console', msg => {
    if (msg.type() === 'error') errors.push(`console.error: ${msg.text().slice(0, 200)}`)
  })
  try {
    await page.goto(`${baseUrl}/login`, { waitUntil: 'domcontentloaded', timeout: 30000 })
    await page.waitForSelector('input[placeholder*="账号"]', { timeout: 20000 })
    await page.fill('input[placeholder*="账号"]', 'admin')
    await page.fill('input[placeholder*="密码"]', 'admin123')
    await page.click('button:has-text("登 录"), button:has-text("登录")')
    await page.waitForTimeout(5000)
    await page.goto(`${baseUrl}/project/8/workbench`, { waitUntil: 'domcontentloaded', timeout: 30000 })
    await page.waitForTimeout(9000)

    // 1) 数据来源树
    const dataNav = page.locator('.navigation-item').filter({ hasText: '数据来源' }).first()
    if (await dataNav.count()) await dataNav.click()
    await page.waitForTimeout(2500)
    const dsGroups = await page.locator('.datasource-group').count().catch(() => 0)
    console.log('datasource groups:', dsGroups)
    // 展开第一个数据来源与第一张表（已展开则跳过，避免误折叠）
    const expandDs = page.locator('.datasource-expand-button').first()
    if (await expandDs.count()) {
      const expanded = await expandDs.getAttribute('aria-expanded').catch(() => 'false')
      if (expanded !== 'true') { await expandDs.click(); await page.waitForTimeout(800) }
    }
    const expandTable = page.locator('.datasource-table-expand-button').first()
    if (await expandTable.count()) {
      const expanded = await expandTable.getAttribute('aria-expanded').catch(() => 'false')
      if (expanded !== 'true') { await expandTable.click(); await page.waitForTimeout(800) }
    }
    console.log('field rows rendered:', await page.locator('.datasource-field-row').count().catch(() => 0))
    console.log('overflow toggle:', await page.locator('.datasource-field-overflow-toggle').count().catch(() => 0))

    // 2) 本体对象树（ant-tree 虚拟滚动）
    const objNav = page.locator('.navigation-item').filter({ hasText: '本体模型' }).first()
    if (await objNav.count()) await objNav.click()
    await page.waitForTimeout(3000)
    const treeHost = page.locator('.resource-tree')
    const hostBox = await treeHost.boundingBox().catch(() => null)
    console.log('objects tree host box:', hostBox ? `${Math.round(hostBox.width)}x${Math.round(hostBox.height)}` : 'n/a')
    const virtualHolder = await page.locator('.resource-tree .ant-tree-list-holder').count().catch(() => 0)
    const virtualScrollbar = await page.locator('.resource-tree .ant-tree-list-scrollbar').count().catch(() => 0)
    console.log('virtual list active:', virtualHolder > 0 && virtualScrollbar > 0)
    const treeNodes = await page.locator('.resource-tree .ant-tree-treenode').count().catch(() => 0)
    console.log('rendered treenodes:', treeNodes)
    const domainSwitchers = await page.locator('.resource-tree .ant-tree-switcher').count().catch(() => 0)
    console.log('switchers:', domainSwitchers)
    // 展开第一个业务域
    const firstSwitcher = page.locator('.resource-tree .ant-tree-switcher').first()
    if (await firstSwitcher.count()) { await firstSwitcher.click(); await page.waitForTimeout(1000) }
    console.log('treenodes after expand:', await page.locator('.resource-tree .ant-tree-treenode').count().catch(() => 0))

    // 3) 结构图（X6）回归
    const graphNode = await page.locator('.structure-node-card').count().catch(() => 0)
    console.log('structure-node-card count (graph):', graphNode)

    // 4) 待办中心回归
    await page.goto(`${baseUrl}/project/8/workbench?governance_todos=1`, { waitUntil: 'domcontentloaded', timeout: 30000 })
    try {
      await page.waitForSelector('.governance-todo-row', { timeout: 45000 })
      console.log('todo center rows:', await page.locator('.governance-todo-row').count())
    } catch {
      console.log('todo center rows: timeout')
    }

    console.log('JS errors:', errors.length ? errors.slice(0, 8) : 'none')
  } finally {
    await browser.close()
  }
})().catch(error => { console.error(error); process.exit(1) })
