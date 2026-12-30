/* eslint-disable no-console */
// 验证创建对象弹框“主来源表”显示中文注释。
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
    // 先切数据来源让树完成加载，再回本体模型创建对象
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

    // 主来源表下拉：打开并读取选项（弹框内第 2 个 select）
    const tableSelect = modal.locator('.ant-select').nth(1)
    await tableSelect.click({ timeout: 5000 })
    await page.waitForTimeout(800)
    const options = await page.locator('.ant-select-dropdown:visible .ant-select-item-option-content').allTextContents()
    const sample = options.slice(0, 6).map(item => item.trim().slice(0, 70))
    console.log('table options sample:', JSON.stringify(sample, null, 1))

    const hasChineseComment = options.some(item => /订单快照信息|客服会话记录|服务工单表|客户（customer）|客户（customer）/.test(item))
    const hasEnglishName = options.some(item => /af_order_snapshot|（customer）/.test(item))
    console.log('RESULT:', hasChineseComment && hasEnglishName ? 'TABLE_COMMENT_OK' : 'TABLE_COMMENT_BROKEN')
    console.log(pageErrors.length ? `pageErrors: ${pageErrors.join(' | ')}` : 'no page errors')
  } catch (err) {
    console.log(`RESULT: SCRIPT_ERROR ${err.message}`)
  } finally {
    await browser.close()
  }
})()
