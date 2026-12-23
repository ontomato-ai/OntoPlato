/* eslint-disable no-console */
// 验证项目变更监测策略弹框表单控件宽度：select/input-number/input 占满所在单元格，长文本字段跨整行。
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
    const dataRail = page.locator('[class*="workbench-rail"] button, [class*="navigation"] button, .workbench-left-nav button', { hasText: '数据来源' }).first()
    try { await dataRail.click({ timeout: 8000 }) } catch {}
    await page.waitForTimeout(2500)

    // 数据来源栏顶部「变更策略」入口（项目级策略）
    const policyEntry = page.locator('[aria-label="配置项目变更策略"]').first()
    if (!(await policyEntry.count())) {
      console.log('RESULT: NO_POLICY_ENTRY')
      await browser.close()
      return
    }
    await policyEntry.click({ timeout: 5000 })
    await page.locator('.ant-drawer-content .source-change-policy-tabs').waitFor({ timeout: 15000 }).catch(() => null)
    await page.waitForTimeout(1200)

    const drawer = page.locator('.ant-drawer-content .source-change-policy-tabs').first()
    if (!(await drawer.count())) {
      console.log('RESULT: POLICY_DRAWER_NOT_OPENED')
      await browser.close()
      return
    }

    // 1) 纳入表范围应跨整行（与表单容器同宽）
    const scopeItem = page.locator('.ant-drawer-content .ant-form-item', { hasText: '纳入表范围' }).first()
    const scopeInput = scopeItem.locator('input').first()
    const itemBox = await scopeItem.boundingBox()
    const inputBox = await scopeInput.boundingBox()
    const spanOk = Boolean(itemBox && inputBox) && (itemBox.width - inputBox.width) < 60
    console.log(`纳入表范围: item ${itemBox?.width}px vs input ${inputBox?.width}px | spans full row: ${spanOk}`)

    // 2) 监测模式 select 占满所在单元格（双列网格的一半）
    const modeItem = page.locator('.ant-drawer-content .ant-form-item', { hasText: '监测模式' }).first()
    const modeSelect = modeItem.locator('.ant-select').first()
    const modeItemBox = await modeItem.boundingBox()
    const modeSelectBox = await modeSelect.boundingBox()
    const modeFillOk = Boolean(modeItemBox && modeSelectBox) && (modeItemBox.width - modeSelectBox.width) < 40
    console.log(`监测模式: item ${modeItemBox?.width}px vs select ${modeSelectBox?.width}px | fills cell: ${modeFillOk}`)

    // 3) 下游同步策略 tab：同步触发方式 select 占满单元格
    const syncTab = page.locator('.ant-drawer-content .ant-tabs-tab', { hasText: '下游同步策略' }).first()
    let syncSelectFillOk = false
    if (await syncTab.count()) {
      await syncTab.click({ timeout: 4000 }).catch(() => null)
      await page.waitForTimeout(800)
      const triggerItem = page.locator('.ant-drawer-content .ant-form-item', { hasText: '同步触发方式' }).first()
      const triggerSelect = triggerItem.locator('.ant-select').first()
      const triggerItemBox = await triggerItem.boundingBox()
      const triggerSelectBox = await triggerSelect.boundingBox()
      syncSelectFillOk = Boolean(triggerItemBox && triggerSelectBox) && (triggerItemBox.width - triggerSelectBox.width) < 40
      console.log(`同步触发方式: item ${triggerItemBox?.width}px vs select ${triggerSelectBox?.width}px | fills cell: ${syncSelectFillOk}`)
    }

    const ok = spanOk && modeFillOk && syncSelectFillOk && !pageErrors.length
    console.log(ok ? 'RESULT: POLICY_FORM_WIDTH_OK' : 'RESULT: POLICY_FORM_WIDTH_CHECK_FAILED')
    console.log(pageErrors.length ? `pageErrors: ${pageErrors.join(' | ')}` : 'no page errors')
  } catch (err) {
    console.log(`RESULT: SCRIPT_ERROR ${err.message}`)
    console.log(pageErrors.length ? `pageErrors: ${pageErrors.join(' | ')}` : 'no page errors')
  } finally {
    await browser.close()
  }
})()
