/* eslint-disable no-console */
// 验证属性编辑抽屉「约束与生成」页的样例生成策略：每个选项都有含义说明，
// 且选中策略后下方提示同步解释当前策略。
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
    await page.waitForTimeout(5000)

    const rail = page.locator('[class*="workbench-rail"], [class*="navigation"] button, .workbench-left-nav button', { hasText: '本体模型' }).first()
    try { await rail.click({ timeout: 8000 }) } catch {}
    await page.locator('.relation-connection-handle').first().waitFor({ timeout: 25000 }).catch(() => null)

    // 展开树找到属性行
    const attributeRowLocator = page.locator('.tree-node-title--ontology-attribute').first()
    for (let attempt = 0; attempt < 8 && !(await attributeRowLocator.count()); attempt += 1) {
      const switchers = page.locator('.resource-tree .ant-tree-switcher:not(.ant-tree-switcher-noop)')
      const count = await switchers.count()
      if (!count) break
      for (let i = 0; i < Math.min(count, 10); i += 1) {
        if (await attributeRowLocator.count()) break
        await switchers.nth(i).click({ timeout: 2000 }).catch(() => null)
        await page.waitForTimeout(500)
      }
    }
    if (!(await attributeRowLocator.count())) {
      console.log('RESULT: NO_ATTRIBUTE_ROW')
      await browser.close()
      return
    }

    // 打开属性编辑抽屉 → 约束与生成 tab
    const row = attributeRowLocator.first()
    await row.hover({ timeout: 3000 }).catch(() => null)
    const editBtn = row.locator('button[aria-label="编辑"]').first()
    if (!(await editBtn.count())) {
      console.log('RESULT: NO_EDIT_BUTTON')
      await browser.close()
      return
    }
    await editBtn.click({ timeout: 4000 })
    await page.waitForTimeout(1000)
    const editor = page.locator('.workbench-attribute-edit-modal .ant-modal').first()
    console.log('attribute edit modal opened:', await editor.count() > 0)

    const contractTab = editor.locator('.ant-tabs-tab', { hasText: '约束与生成' }).first()
    await contractTab.click({ timeout: 4000 }).catch(() => null)
    await page.waitForTimeout(800)

    // 打开策略下拉，读取每个选项的说明
    const strategySelect = page.locator('.workbench-attribute-edit-modal .ant-tabs-tabpane-active .ant-select').first()
    await strategySelect.click({ timeout: 4000 }).catch(() => null)
    await page.waitForTimeout(800)
    const dropdown = page.locator('.ant-select-dropdown:visible').first()
    const optionTexts = await dropdown.locator('.ant-select-item-option').allTextContents()
    const normalized = optionTexts.map(text => text.replace(/\s+/g, ' ').trim())
    console.log('strategy options:', JSON.stringify(normalized))
    const hasAllOptions = ['枚举选择', '序列模板', '均匀分布', '布尔权重'].every(label => normalized.some(text => text.includes(label)))
    const hasExplanations = ['允许值', '递增生成唯一编号', '最小值与最大值之间', '真值占比'].every(phrase => normalized.some(text => text.includes(phrase)))
    console.log(`options present: ${hasAllOptions} | explanations present: ${hasExplanations}`)

    // 选中“序列模板”并检查下方提示同步解释
    let hintOk = false
    const templateOption = dropdown.locator('.ant-select-item-option', { hasText: '序列模板' }).first()
    if (await templateOption.count()) {
      await templateOption.click({ timeout: 3000 }).catch(() => null)
      await page.waitForTimeout(600)
      const hintText = await page.locator('.workbench-attribute-edit-modal .field-hint').first().textContent().catch(() => '')
      console.log('current strategy hint:', JSON.stringify((hintText || '').trim()))
      hintOk = (hintText || '').includes('递增生成唯一编号')
    }

    const ok = hasAllOptions && hasExplanations && hintOk
    console.log(ok ? 'RESULT: STRATEGY_EXPLANATIONS_OK' : 'RESULT: STRATEGY_EXPLANATIONS_FAILED')
    console.log(pageErrors.length ? `pageErrors: ${pageErrors.join(' | ')}` : 'no page errors')
  } catch (err) {
    console.log(`RESULT: SCRIPT_ERROR ${err.message}`)
    console.log(pageErrors.length ? `pageErrors: ${pageErrors.join(' | ')}` : 'no page errors')
  } finally {
    await browser.close()
  }
})()
