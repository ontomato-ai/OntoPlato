/* eslint-disable no-console */
// 验证本体工作台“映射规则”视图左侧映射类型筛选：
// 1) 选项右侧有气泡计数；2) 选择后树真正按类型过滤。
const { chromium } = require('playwright')

const baseUrl = process.env.UI_BASE_URL || 'http://datagov.localhost:18182'
const projectId = process.env.PROJECT_ID || '6'
const username = process.env.UI_USERNAME || 'admin'
const password = process.env.UI_PASSWORD || 'admin123'

;(async () => {
  const browser = await chromium.launch({
    headless: true,
    args: ['--disable-gpu', '--no-sandbox'],
  })
  const page = await browser.newPage({ viewport: { width: 1680, height: 1000 } })
  const pageErrors = []
  page.on('pageerror', err => pageErrors.push(err.message))
  try {
    await page.goto(`${baseUrl}/`, { waitUntil: 'domcontentloaded', timeout: 30000 })
    const auth = await page.evaluate(async ({ username, password }) => {
      const formData = new URLSearchParams()
      formData.append('username', username)
      formData.append('password', password)
      const response = await fetch('/api/v1/auth/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
        body: formData.toString(),
      })
      if (!response.ok) throw new Error(`登录失败：${response.status} ${await response.text()}`)
      return response.json()
    }, { username, password })
    await page.evaluate((payload) => {
      const user = payload.user || {}
      localStorage.setItem('accessToken', payload.access_token)
      localStorage.setItem('refreshToken', payload.refresh_token || '')
      localStorage.setItem('userInfo', JSON.stringify({
        id: user.id,
        username: user.username,
        name: user.full_name || user.username,
        full_name: user.full_name || user.username,
        email: user.email,
        status: user.status || 'active',
        must_change_password: user.must_change_password ?? false,
        token_version: user.token_version ?? 1,
        is_superuser: user.is_superuser ?? false,
      }))
    }, auth)

    await page.goto(`${baseUrl}/project/${projectId}/workbench?view=ontology`, { waitUntil: 'domcontentloaded', timeout: 30000 })
    await page.waitForTimeout(4000)
    console.log('current url:', page.url())

    // 点击左侧导航“本体模型”，切到本体建模画布
    const railItem = page.locator('[class*="workbench-rail"], [class*="navigation"] button, .workbench-left-nav button', { hasText: '本体模型' }).first()
    const railCount = await railItem.count()
    console.log('rail item count:', railCount)
    if (railCount) {
      try { await railItem.click({ timeout: 8000 }) } catch (err) { console.log('rail click failed:', err.message) }
      await page.waitForTimeout(2500)
    }

    // 等待工具栏出现
    await page.waitForSelector('.tb-view-tab', { timeout: 60000 }).catch(() => null)
    await page.screenshot({ path: process.env.TEMP + '\\workbench-debug.png', fullPage: false }).catch(() => null)
    const tabCount = await page.locator('.tb-view-tab').count()
    console.log('tb-view-tab count:', tabCount)
    const tab = page.locator('.tb-view-tab', { hasText: '映射规则' }).first()
    try {
      await tab.click({ timeout: 10000 })
    } catch {
      console.log('WARN: 映射规则 tab click failed')
    }
    await page.waitForTimeout(2500)

    const select = page.locator('.mapping-type-filter')
    if (!(await select.count())) {
      console.log('RESULT: FILTER_NOT_VISIBLE')
      console.log('pageErrors:', pageErrors.slice(0, 3))
      await browser.close()
      return
    }

    // 树中节点数量（筛选前）
    const treeBefore = await page.locator('.resource-tree .ant-tree-treenode').count().catch(() => -1)
    console.log('tree nodes before:', treeBefore)

    await select.click()
    await page.waitForSelector('.ant-select-dropdown:visible .ant-select-item-option', { timeout: 10000 })
    const optionCount = await page.locator('.ant-select-dropdown:visible .ant-select-item-option').count()
    const badgeCount = await page.locator('.ant-select-dropdown:visible .mapping-type-filter-option__count').count()
    console.log(`dropdown options: ${optionCount}, count badges: ${badgeCount}`)

    const candidates = []
    for (let i = 0; i < optionCount; i += 1) {
      const option = page.locator('.ant-select-dropdown:visible .ant-select-item-option').nth(i)
      const labelText = await option.locator('.mapping-type-filter-option__label').textContent().catch(() => '')
      const countText = await option.locator('.mapping-type-filter-option__count').textContent().catch(() => '')
      if (labelText && labelText.trim() !== '全部类型') {
        candidates.push({ index: i, label: labelText.trim(), count: Number(countText.trim()) })
      }
    }
    console.log('candidate filters:', JSON.stringify(candidates.slice(0, 6)))

    if (!candidates.length) {
      console.log('RESULT: NO_FILTERABLE_OPTION')
      console.log('pageErrors:', pageErrors.slice(0, 3))
      await browser.close()
      return
    }

    // 选一个计数为 0 的类型：树应被过滤为空
    const emptyCandidate = candidates.find(item => item.count === 0) || candidates[0]
    await page.locator('.ant-select-dropdown:visible .ant-select-item-option').nth(emptyCandidate.index).click()
    await page.waitForTimeout(800)
    const selectedLabel = await select.locator('.ant-select-selection-item').textContent().catch(() => '')
    const treeAfter = await page.locator('.resource-tree .ant-tree-treenode').count().catch(() => -1)
    const emptyVisible = await page.locator('.resource-tree .tree-empty').count().catch(() => 0)
    console.log(`selected: ${selectedLabel?.trim()} (badge ${emptyCandidate.count}); tree nodes after: ${treeAfter}; empty state: ${emptyVisible > 0}`)

    // 回到全部类型：树应恢复
    await select.click()
    await page.waitForSelector('.ant-select-dropdown:visible .ant-select-item-option', { timeout: 10000 })
    await page.locator('.ant-select-dropdown:visible .ant-select-item-option').first().click()
    await page.waitForTimeout(800)
    const treeRestored = await page.locator('.resource-tree .ant-tree-treenode').count().catch(() => -1)
    console.log(`back to all; tree nodes restored: ${treeRestored}`)

    const filtered = treeAfter === 0 && treeRestored > 0 && treeRestored === treeBefore
    console.log(filtered ? 'RESULT: FILTER_WORKS' : 'RESULT: FILTER_STILL_BROKEN')
    console.log(pageErrors.length ? `pageErrors: ${pageErrors.join(' | ')}` : 'no page errors')
  } catch (err) {
    console.log(`RESULT: SCRIPT_ERROR ${err.message}`)
    console.log(pageErrors.length ? `pageErrors: ${pageErrors.join(' | ')}` : 'no page errors')
  } finally {
    await browser.close()
  }
})()
