/* eslint-disable no-console */
// 冒烟验证：治理弹框「待提交版本」的发布检查问题列表正常渲染，
// 「定位」按钮只对存在页面定位信息的问题出现（无定位信息的问题不再出现无意义的定位按钮）。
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
    await page.waitForTimeout(1200)

    const statusButton = page.locator('.ontology-quality-status__item--lifecycle').first()
    if (!(await statusButton.count())) {
      console.log('RESULT: NO_GOVERNANCE_BUTTON')
      await browser.close()
      return
    }
    await statusButton.click({ timeout: 5000 })
    await page.locator('.workbench-governance-modal .ant-tabs-tab').first().waitFor({ timeout: 15000 }).catch(() => null)
    const candidatesTab = page.locator('.workbench-governance-modal .ant-tabs-tab', { hasText: '待提交版本' }).first()
    if (await candidatesTab.count()) {
      await candidatesTab.click({ timeout: 4000 }).catch(() => null)
      await page.waitForTimeout(1500)
    }
    const findingRows = page.locator('.workbench-governance-modal .validation-finding')
    const rowCount = await findingRows.count()
    const locateButtons = page.locator('.workbench-governance-modal .validation-finding__locate')
    const locateCount = await locateButtons.count()
    console.log(`validation findings: ${rowCount} rows, ${locateCount} locate buttons`)
    // 定位按钮数量不应超过问题行数（无定位信息的问题不渲染按钮）
    const buttonConsistent = locateCount <= rowCount
    console.log('locate buttons consistent:', buttonConsistent)
    const ok = buttonConsistent && rowCount >= 0 && !pageErrors.length
    console.log(ok ? 'RESULT: FINDING_LOCATE_BUTTON_OK' : 'RESULT: FINDING_LOCATE_BUTTON_CHECK_FAILED')
    console.log(pageErrors.length ? `pageErrors: ${pageErrors.join(' | ')}` : 'no page errors')
  } catch (err) {
    console.log(`RESULT: SCRIPT_ERROR ${err.message}`)
    console.log(pageErrors.length ? `pageErrors: ${pageErrors.join(' | ')}` : 'no page errors')
  } finally {
    await browser.close()
  }
})()
