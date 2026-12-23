/* eslint-disable no-console */
// 验证创建对象/关系弹框：AI 取名、名称规则、ID 表达式组合式输入、友好反馈。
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
    const dataRail = page.locator('[class*="workbench-rail"], [class*="navigation"] button, .workbench-left-nav button', { hasText: '数据来源' }).first()
    try { await dataRail.click({ timeout: 8000 }) } catch {}
    await page.waitForTimeout(5000)
    const rail = page.locator('[class*="workbench-rail"], [class*="navigation"] button, .workbench-left-nav button', { hasText: '本体模型' }).first()
    try { await rail.click({ timeout: 8000 }) } catch {}
    await page.waitForTimeout(3000)

    await page.locator('button[aria-label="新建本体对象"]').first().click({ timeout: 6000 })
    await page.waitForTimeout(500)
    const canvas = page.locator('.workbench-relation-graph').first()
    const box = await canvas.boundingBox()
    await page.mouse.click(box.x + 30, box.y + 30)
    await page.waitForTimeout(1200)

    const modal = page.locator('.object-form')
    await modal.waitFor({ timeout: 10000 }).catch(() => null)
    if (!(await modal.count())) {
      console.log('RESULT: OBJECT_MODAL_NOT_OPENED')
      await browser.close()
      return
    }
    console.log('object modal opened')

    // 选择主来源表 + 身份字段，验证组合式 ID 表达式
    const tableSelect = modal.locator('.ant-select').nth(1)
    await tableSelect.click({ timeout: 5000 })
    await page.waitForTimeout(600)
    await page.locator('.ant-select-dropdown:visible .ant-select-item-option').first().click()
    await page.waitForTimeout(600)
    const fieldSelect = modal.locator('.ant-select').nth(2)
    await fieldSelect.click({ timeout: 5000 })
    await page.waitForTimeout(600)
    await page.locator('.ant-select-dropdown:visible .ant-select-item-option').first().click()
    await page.waitForTimeout(800)

    const prefixValue = await modal.locator('.identity-prefix-input input').inputValue().catch(() => '')
    const fieldsText = await modal.locator('.compose-fields').textContent().catch(() => '')
    const previewText = await modal.locator('.identity-expression-preview code').textContent().catch(() => '')
    console.log('prefix:', JSON.stringify(prefixValue), '| fields:', JSON.stringify(fieldsText.trim().slice(0, 60)), '| preview:', JSON.stringify(previewText.trim().slice(0, 80)))

    // AI 取名
    const aiBtn = modal.locator('button', { hasText: 'AI 取名' }).first()
    await aiBtn.click({ timeout: 5000 }).catch(err => console.log('AI 取名 click err:', err.message))
    await page.waitForTimeout(9000)
    const className = await modal.locator('input[placeholder="如: Customer"]').inputValue().catch(() => '')
    const classAlias = await modal.locator('input[placeholder="如: 客户"]').inputValue().catch(() => '')
    console.log('AI object names:', JSON.stringify(className), JSON.stringify(classAlias))

    // 非法英文名规则
    await modal.locator('input[placeholder="如: Customer"]').fill('订单表 Table')
    await modal.locator('input[placeholder="如: 客户"]').fill('客户')
    await page.waitForTimeout(400)
    const ruleError = await modal.locator('.ant-form-item-explain-error').first().textContent().catch(() => '')
    console.log('invalid name rule message:', JSON.stringify(ruleError.trim().slice(0, 60)))

    const ok = fieldsText.includes('.') && previewText.length > 0
      && (Boolean(className) || Boolean(classAlias) || ruleError.length > 0)
      && (ruleError.length > 0 || Boolean(className))
    console.log(ok ? 'RESULT: OBJECT_NAMING_UX_OK' : 'RESULT: OBJECT_NAMING_UX_BROKEN')
    console.log(pageErrors.length ? `pageErrors: ${pageErrors.join(' | ')}` : 'no page errors')
  } catch (err) {
    console.log(`RESULT: SCRIPT_ERROR ${err.message}`)
  } finally {
    await browser.close()
  }
})()
