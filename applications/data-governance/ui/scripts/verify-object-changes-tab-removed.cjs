/* eslint-disable no-console */
// 验证「变更」TAB 收敛：
// 1) 本体对象详情浮框不再有「变更」TAB（只保留 概览/业务能力，无「问题」）；
// 2) 项目级变更待办中心（?change_todos=1）提供「AI 融合结构变更」入口，
//    替代原对象变更 TAB 的 AI 融合动作；按钮可用状态与结构变更列表一致。
const { chromium } = require('playwright')

const baseUrl = process.env.UI_BASE_URL || 'http://127.0.0.1:18182'
const projectId = process.env.PROJECT_ID || '6'

;(async () => {
  const browser = await chromium.launch({ headless: true, args: ['--disable-gpu', '--no-sandbox'] })
  const page = await browser.newPage({ viewport: { width: 1720, height: 1000 } })
  const pageErrors = []
  page.on('pageerror', err => pageErrors.push(err.message))
  try {
    await page.goto(`${baseUrl}/`, { waitUntil: 'domcontentloaded', timeout: 30000 })
    await page.evaluate(async () => {
      const fd = new URLSearchParams()
      fd.append('username', 'admin'); fd.append('password', 'admin123')
      const res = await fetch('/api/v1/auth/login', { method: 'POST', headers: { 'Content-Type': 'application/x-www-form-urlencoded' }, body: fd.toString() })
      const data = await res.json()
      const user = data.user || {}
      localStorage.setItem('accessToken', data.access_token)
      localStorage.setItem('refreshToken', data.refresh_token || '')
      localStorage.setItem('userInfo', JSON.stringify({ id: user.id, username: user.username, name: user.full_name || user.username, full_name: user.full_name || user.username, email: user.email, status: user.status || 'active', must_change_password: user.must_change_password ?? false, token_version: user.token_version ?? 1, is_superuser: user.is_superuser ?? false }))
    })
    await page.goto(`${baseUrl}/project/${projectId}/workbench?view=ontology`, { waitUntil: 'domcontentloaded', timeout: 30000 })
    await page.waitForTimeout(6000)

    // 切到本体模型栏，确保本体对象树已渲染
    const rail = page.locator('[class*="workbench-rail"], [class*="navigation"] button, .workbench-left-nav button, button.navigation-item, button.activity-tab', { hasText: '本体模型' }).first()
    try { await rail.click({ timeout: 8000 }) } catch {}
    await page.waitForTimeout(2500)

    // 1) 树中点击本体对象 → 读取浮框 TAB
    const objectNode = page.locator('[data-node-type="ontology-object"]', { hasText: /操作日志|OperationLog/i }).first()
    let objectTabs = null
    if (await objectNode.count()) {
      await objectNode.click({ timeout: 8000 }).catch(() => null)
      await page.waitForTimeout(2500)
      const panel = page.locator('.resource-detail-panel')
      if (await panel.count()) {
        objectTabs = await page.locator('.resource-detail-panel .inspector-tab-button .inspector-tab-label')
          .allTextContents()
          .then(labels => labels.map(item => item.replace(/\d+/g, '').trim()).filter(Boolean))
        console.log('object panel tabs:', JSON.stringify(objectTabs))
      }
    }
    const objectTabsOk = Array.isArray(objectTabs)
      && objectTabs.includes('概览')
      && objectTabs.includes('业务能力')
      && !objectTabs.includes('变更')
      && !objectTabs.includes('问题')

    // 2) 变更待办中心：AI 融合入口（深链自动打开）
    await page.goto(`${baseUrl}/project/${projectId}/workbench?view=ontology&change_todos=1`, { waitUntil: 'domcontentloaded', timeout: 30000 })
    await page.waitForTimeout(4000)
    await page.locator('.workbench-change-todo-modal').waitFor({ timeout: 15000 }).catch(() => null)
    await page.waitForTimeout(2000)
    const aiBtn = page.locator('.workbench-change-todo-modal button', { hasText: 'AI 融合结构变更' }).first()
    const aiMergeButtonPresent = await aiBtn.count() > 0
    const aiMergeEnabled = aiMergeButtonPresent ? !(await aiBtn.isDisabled().catch(() => true)) : null
    const structureRowCount = await page.locator('.workbench-change-todo-modal .change-todo-row', { hasText: '结构变更' }).count()
    console.log(`AI merge button: present=${aiMergeButtonPresent} enabled=${aiMergeEnabled} | structure rows: ${structureRowCount}`)
    const centerOk = aiMergeButtonPresent && (structureRowCount > 0 ? aiMergeEnabled === true : aiMergeEnabled === false)

    if (pageErrors.length) console.log('page errors:', pageErrors.slice(0, 3))
    const pass = objectTabsOk && centerOk && !pageErrors.length
    console.log(pass ? 'OVERALL PASS' : 'OVERALL FAIL')
    process.exit(pass ? 0 : 1)
  } finally {
    await browser.close()
  }
})().catch(error => {
  console.error(error)
  process.exit(1)
})
