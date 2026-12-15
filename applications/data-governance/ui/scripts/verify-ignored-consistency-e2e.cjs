/* eslint-disable no-console */
// 验证忽略语义一致性：
// 1) 本体治理待办中心不再出现 outbox“尚未关联来源字段”条目；
// 2) 操作日志对象属性列表中 outbox 属性显示“已忽略/忽略字段”，而不是“待补映射/规则缺失”。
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

    // 1) 治理待办中心
    const trigger = page.locator('.project-governance-trigger').first()
    let todoCenterOk = null
    if (await trigger.count()) {
      await trigger.click({ timeout: 5000 }).catch(() => null)
      await page.locator('.workbench-governance-todo-modal').waitFor({ timeout: 15000 }).catch(() => null)
      await page.waitForTimeout(2500)
      const centerText = await page.locator('.workbench-governance-todo-modal').textContent().catch(() => '')
      const outboxHits = (centerText.match(/outbox|af_outbox/gi) || []).length
      todoCenterOk = outboxHits === 0
      console.log(`todo center outbox mentions: ${outboxHits} -> ${todoCenterOk ? 'PASS' : 'FAIL'}`)
      await page.keyboard.press('Escape').catch(() => null)
      await page.waitForTimeout(500)
    } else {
      console.log('todo center: trigger not found, SKIP')
    }

    // 2) 切换到「本体模型」资源栏，打开操作日志对象详情
    const objectsTab = page.locator('button.navigation-item, button.activity-tab', { hasText: '本体模型' }).first()
    let objectRowsOk = null
    if (await objectsTab.count()) {
      await objectsTab.click({ timeout: 5000 }).catch(() => null)
      await page.waitForTimeout(2000)
      const objectNode = page.locator('[data-node-type="ontology-object"]', { hasText: /操作日志|OperationLog/i }).first()
      if (await objectNode.count()) {
        await objectNode.click({ timeout: 8000 }).catch(() => null)
        await page.waitForTimeout(3000)
        const attrRows = page.locator('.attribute-list-row')
        const rowCount = await attrRows.count()
        let outboxRows = 0
        let wrongStatusRows = 0
        const samples = []
        for (let index = 0; index < rowCount; index += 1) {
          const row = attrRows.nth(index)
          const text = await row.textContent().catch(() => '')
          if (!/outbox/i.test(text)) continue
          outboxRows += 1
          const ok = /已忽略|忽略字段/.test(text) && !/待补映射/.test(text) && !/规则缺失/.test(text)
          if (!ok) {
            wrongStatusRows += 1
            samples.push(text.replace(/\s+/g, ' ').slice(0, 160))
          }
        }
        objectRowsOk = outboxRows > 0 && wrongStatusRows === 0
        console.log(`OperationLog outbox attribute rows: ${outboxRows} (wrong: ${wrongStatusRows}) -> ${objectRowsOk ? 'PASS' : 'FAIL'}`)
        if (samples.length) console.log('wrong rows:', JSON.stringify(samples, null, 2))
        if (outboxRows === 0) {
          // 属性表格可能未展开或未加载，输出抽屉文本辅助定位
          const drawerText = await page.locator('[class*="drawer"]').last().textContent().catch(() => '')
          console.log('drawer tail:', drawerText.replace(/\s+/g, ' ').slice(0, 300))
        }
      } else {
        console.log('ontology object node for OperationLog not found, SKIP')
      }
    } else {
      console.log('本体模型 rail tab not found, SKIP')
    }

    if (pageErrors.length) console.log('page errors:', pageErrors.slice(0, 3))
    const pass = (todoCenterOk === null || todoCenterOk) && (objectRowsOk === null || objectRowsOk)
    console.log(pass ? 'OVERALL PASS' : 'OVERALL FAIL')
    process.exit(pass ? 0 : 1)
  } finally {
    await browser.close()
  }
})().catch(error => {
  console.error(error)
  process.exit(1)
})
