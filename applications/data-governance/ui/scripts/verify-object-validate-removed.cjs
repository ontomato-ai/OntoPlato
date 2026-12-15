/* eslint-disable no-console */
// 验证创建对象弹框：身份样本校验按钮已移除（非保存门禁），身份状态标签正常展示。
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

    // 进入新建对象模式并点击画布空白处
    const addNodeBtn = page.locator('.relation-canvas-corner-tools [aria-label="新建本体对象"]').first()
    if (!(await addNodeBtn.count())) {
      console.log('RESULT: NO_ADD_OBJECT_BUTTON')
      await browser.close()
      return
    }
    await addNodeBtn.click({ timeout: 4000 })
    await page.waitForTimeout(500)
    const wrapBox = await page.locator('.workbench-relation-graph-wrap').first().boundingBox()
    if (!wrapBox) {
      console.log('RESULT: NO_GRAPH_WRAP')
      await browser.close()
      return
    }
    await page.mouse.click(wrapBox.x + wrapBox.width * 0.28, wrapBox.y + wrapBox.height * 0.5)
    await page.waitForTimeout(1500)

    const modal = page.locator('.ant-modal-wrap:visible .object-form').first()
    if (!(await modal.count())) {
      console.log('RESULT: OBJECT_MODAL_NOT_OPENED')
      await browser.close()
      return
    }
    const modalText = await modal.textContent().catch(() => '')
    const hasIdentitySection = modalText.includes('对象身份与来源')
    const hasValidateButton = modalText.includes('验证来源样本')
    const hasStatusTag = modalText.includes('未配置') || modalText.includes('已配置') || modalText.includes('样本通过')
    console.log(`object modal: 身份区块=${hasIdentitySection} | 验证来源样本按钮 present=${hasValidateButton} | 状态标签=${hasStatusTag}`)
    console.log('identity section text:', modalText.slice(modalText.indexOf('对象身份与来源'), modalText.indexOf('对象身份与来源') + 160).replace(/\s+/g, ' '))

    const ok = hasIdentitySection && !hasValidateButton && hasStatusTag && !pageErrors.length
    console.log(ok ? 'RESULT: OBJECT_VALIDATE_BUTTON_REMOVED_OK' : 'RESULT: OBJECT_VALIDATE_BUTTON_CHECK_FAILED')
    console.log(pageErrors.length ? `pageErrors: ${pageErrors.join(' | ')}` : 'no page errors')
  } catch (err) {
    console.log(`RESULT: SCRIPT_ERROR ${err.message}`)
    console.log(pageErrors.length ? `pageErrors: ${pageErrors.join(' | ')}` : 'no page errors')
  } finally {
    await browser.close()
  }
})()
