/* eslint-disable no-console */
// 验证编辑关系弹框「业务依据」不再暴露技术 JSON：
// 1) 文本框只显示可读的业务依据文本，不含 JSON 花括号/引号串；
// 2) 结构化证据（来源字段/校验证据）以可读标签展示，不进入文本框；
// 3) 编辑文本框不会误删结构化证据（保存前校验展示标签仍保留）。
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

    // 从待办中心逐条打开「接待」关系的编辑弹框（其证据含来源字段与校验证据对象）
    const trigger = page.locator('.project-governance-trigger').first()
    await trigger.click({ timeout: 5000 })
    await page.waitForTimeout(2000)
    const row = page.locator('.governance-todo-row', { hasText: '来源关系尚未通过数据验证' }).first()
    if (await row.count()) await row.click({ timeout: 3000 }).catch(() => null)
    await page.waitForTimeout(1200)
    const actionRow = page.locator('.governance-todo-target-action-row', { hasText: /接待|customer_service_handles/ }).first()
    const picked = (await actionRow.count()) ? actionRow : page.locator('.governance-todo-target-action-row').first()
    await picked.locator('button', { hasText: '编辑关系' }).first().click({ timeout: 5000 }).catch(() => null)
    await page.waitForTimeout(2500)

    const modal = page.locator('.ant-modal:visible', { hasText: '编辑关系' }).first()
    const formItem = modal.locator('.ant-form-item', { hasText: '业务依据' }).first()
    const textarea = formItem.locator('textarea').first()

    const textValue = await textarea.inputValue().catch(() => '')
    const hasJsonArtifacts = /[{}\[\]"]/.test(textValue) || /"datasource_id"|"evidence_type"/.test(textValue)
    const chips = await formItem.locator('.evidence-structured-chips .ant-tag').allTextContents().catch(() => [])
    const hasSourceFieldChip = chips.some(text => /来源字段/.test(text))
    const hasValidationChip = chips.some(text => /来源数据校验/.test(text))
    console.log('业务依据 textarea:', JSON.stringify(textValue.slice(0, 160)))
    console.log('structured chips:', JSON.stringify(chips.map(text => text.trim())))

    // 编辑文本框后再确认结构化标签仍在（setter 保留结构化证据）
    await textarea.fill('订单表 order_id 外键指向订单快照\n人工复核确认该关系成立').catch(() => null)
    await page.waitForTimeout(600)
    const chipsAfterEdit = await formItem.locator('.evidence-structured-chips .ant-tag').allTextContents().catch(() => [])
    const structuredPreserved = chipsAfterEdit.length >= chips.length
    console.log('chips after text edit:', JSON.stringify(chipsAfterEdit.map(text => text.trim())), '| preserved:', structuredPreserved)

    if (pageErrors.length) console.log('page errors:', pageErrors.slice(0, 3))
    const pass = !hasJsonArtifacts && hasSourceFieldChip && hasValidationChip && structuredPreserved && !pageErrors.length
    console.log(pass ? 'OVERALL PASS' : 'OVERALL FAIL')
    process.exit(pass ? 0 : 1)
  } finally {
    await browser.close()
  }
})().catch(error => {
  console.error(error)
  process.exit(1)
})
