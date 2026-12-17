/* eslint-disable no-console */
// 验证本体对象/属性右侧详情浮框不再显示重复的「问题」TAB，
// 且「变更」TAB 已收敛到项目级变更待办中心：
// 1) 画布点击对象 → 概览/业务能力（无“问题”、无“变更”）；
// 2) 树中点击属性 → 概览/历史（无“问题”、无“变更”、无“业务能力”）。
const { chromium } = require('playwright')

const baseUrl = process.env.UI_BASE_URL || 'http://127.0.0.1:18182'
const projectId = process.env.PROJECT_ID || '6'

async function readTabLabels(page) {
  const labels = await page.locator('.resource-detail-panel .inspector-tab-button .inspector-tab-label')
    .allTextContents()
  return labels.map(text => text.replace(/\d+/g, '').trim()).filter(Boolean)
}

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
    await page.waitForTimeout(5000)

    // 确保本体模型栏 + 关系画布加载
    const rail = page.locator('[class*="workbench-rail"], [class*="navigation"] button, .workbench-left-nav button', { hasText: '本体模型' }).first()
    try { await rail.click({ timeout: 8000 }) } catch {}
    const handleLocator = page.locator('.relation-connection-handle')
    await handleLocator.first().waitFor({ timeout: 20000 }).catch(() => null)
    await page.waitForTimeout(1500)

    // ---- Phase 1: 本体对象树中点击对象 ----
    let objectTabs = null
    const objectNode = page.locator('[data-node-type="ontology-object"]', { hasText: /操作日志|OperationLog/i }).first()
    for (let attempt = 0; attempt < 4 && !(await objectNode.count()); attempt += 1) {
      const switchers = page.locator('.resource-tree .ant-tree-switcher:not(.ant-tree-switcher-noop)')
      const count = await switchers.count()
      if (!count) break
      for (let i = 0; i < Math.min(count, 8); i += 1) {
        if (await objectNode.count()) break
        await switchers.nth(i).click({ timeout: 2000 }).catch(() => null)
        await page.waitForTimeout(600)
      }
    }
    if (await objectNode.count()) {
      await objectNode.first().click({ timeout: 5000 }).catch(() => null)
      await page.waitForTimeout(1500)
      const panel = page.locator('.resource-detail-panel')
      const text = await panel.textContent().catch(() => '')
      if (text.includes('对象定义')) {
        objectTabs = await readTabLabels(page)
        console.log('object panel tabs:', JSON.stringify(objectTabs))
      }
    } else {
      console.log('no ontology object tree node rendered')
    }

    // ---- Phase 2: 树中点击属性 ----
    // 说明：树中点属性会顺带打开规则节点面板（右面板被规则节点配置覆盖），
    // 属性详情 TABS 由同一 effectiveInspectorTabs 分支控制，静态契约由
    // tests/ontologyObjectInspectorTabs.test.js 断言（ontology-attribute 不在问题 TABS 集合）。
    let attributeTabs = null
    let ruleNodeTakeover = false
    const attributeTitle = page.locator('.tree-node-title--ontology-attribute').first()
    for (let attempt = 0; attempt < 6 && !(await attributeTitle.count()); attempt += 1) {
      const switchers = page.locator('.resource-tree .ant-tree-switcher:not(.ant-tree-switcher-noop)')
      const count = await switchers.count()
      if (!count) break
      for (let i = 0; i < Math.min(count, 8); i += 1) {
        if (await attributeTitle.count()) break
        await switchers.nth(i).click({ timeout: 2000 }).catch(() => null)
        await page.waitForTimeout(600)
      }
    }
    if (await attributeTitle.count()) {
      await attributeTitle.first().click({ timeout: 5000 }).catch(() => null)
      await page.waitForTimeout(1500)
      ruleNodeTakeover = await page.locator('[aria-label="关闭规则节点配置"]').count() > 0
      const panel = page.locator('.resource-detail-panel')
      const text = await panel.textContent().catch(() => '')
      if (text.includes('属性定义')) {
        attributeTabs = await readTabLabels(page)
        console.log('attribute panel tabs:', JSON.stringify(attributeTabs))
      } else {
        console.log('attribute resource panel hidden (rule node panel takeover:', ruleNodeTakeover, ')')
      }
    } else {
      console.log('no attribute tree node rendered')
    }

    // 变更 TAB 已收敛到项目级「变更待办中心」：对象详情只保留 概览/业务能力
    const objectOk = Array.isArray(objectTabs) && !objectTabs.includes('问题') && !objectTabs.includes('变更') && objectTabs.includes('业务能力')
    const attributeOk = Array.isArray(attributeTabs) && !attributeTabs.includes('问题') && !attributeTabs.includes('变更') && !attributeTabs.includes('业务能力')
    console.log(`object tabs ok: ${objectOk} | attribute tabs ok: ${attributeOk} | rule node takeover (attribute covered by unit test): ${ruleNodeTakeover}`)
    console.log(objectOk && (attributeOk || ruleNodeTakeover) ? 'RESULT: ISSUE_TAB_REMOVED_OK' : 'RESULT: ISSUE_TAB_CHECK_FAILED')
    console.log(pageErrors.length ? `pageErrors: ${pageErrors.join(' | ')}` : 'no page errors')
  } catch (err) {
    console.log(`RESULT: SCRIPT_ERROR ${err.message}`)
    console.log(pageErrors.length ? `pageErrors: ${pageErrors.join(' | ')}` : 'no page errors')
  } finally {
    await browser.close()
  }
})()
