/* eslint-disable no-console */
// 验证 Ant Design 提示区块（ant-alert）全局收敛：
// 通过关系弹框里的 warning/info alert 检查紧凑间距、12px 字体、系统配色。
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

    // 拖拽连接手柄创建关系 → 打开关系弹框
    const handles = page.locator('.relation-connection-handle')
    const handleCount = await handles.count()
    if (handleCount < 2) {
      console.log('RESULT: NO_HANDLES')
      await browser.close()
      return
    }
    const boxA = await handles.nth(0).boundingBox()
    const boxB = await handles.nth(1).boundingBox()
    if (boxA && boxB) {
      await page.mouse.move(boxA.x + boxA.width / 2, boxA.y + boxA.height / 2)
      await page.mouse.down()
      await page.mouse.move(boxB.x - 42, boxB.y, { steps: 12 })
      await page.mouse.up()
    }
    await page.waitForTimeout(1500)

    const modal = page.locator('.ant-modal-wrap:visible .relation-form').first()
    if (!(await modal.count())) {
      console.log('RESULT: RELATION_MODAL_NOT_OPENED')
      await browser.close()
      return
    }

    async function readAlertStyle(alertLocator) {
      return alertLocator.evaluate(el => {
        const box = getComputedStyle(el)
        const message = el.querySelector('.ant-alert-message')
        const msgStyle = message ? getComputedStyle(message) : null
        const desc = el.querySelector('.ant-alert-description')
        const descStyle = desc ? getComputedStyle(desc) : null
        return {
          padding: box.padding,
          borderRadius: box.borderRadius,
          background: box.backgroundColor,
          borderColor: box.borderTopColor,
          fontSize: msgStyle ? msgStyle.fontSize : box.fontSize,
          descFontSize: descStyle ? descStyle.fontSize : '',
        }
      })
    }

    // 默认 semantic_only → warning alert
    const warningAlert = modal.locator('.ant-alert-warning').first()
    const warningOk = await warningAlert.count() > 0
    const warningStyle = warningOk ? await readAlertStyle(warningAlert) : null
    console.log('warning alert:', warningOk, JSON.stringify(warningStyle))

    // 切到来源数据支撑 → info alert
    const backedRadio = modal.locator('label', { hasText: '来源数据支撑' }).first()
    try { await backedRadio.click({ timeout: 5000 }) } catch {}
    await page.waitForTimeout(600)
    const infoAlert = modal.locator('.ant-alert-info').first()
    const infoOk = await infoAlert.count() > 0
    const infoStyle = infoOk ? await readAlertStyle(infoAlert) : null
    console.log('info alert:', infoOk, JSON.stringify(infoStyle))

    const compactOk = (style) => Boolean(style) && ['7px 12px', '8px 12px'].includes(style.padding)
      && parseFloat(style.fontSize) <= 12.5
    const warningCompact = compactOk(warningStyle)
    const infoCompact = compactOk(infoStyle)
    const warningTone = warningStyle?.background === 'rgb(255, 251, 235)' && warningStyle?.borderColor === 'rgb(253, 230, 138)'
    const infoTone = infoStyle?.background === 'rgb(239, 246, 255)' && infoStyle?.borderColor === 'rgb(191, 219, 254)'
    console.log(`warning compact: ${warningCompact} tone: ${warningTone} | info compact: ${infoCompact} tone: ${infoTone}`)
    const ok = warningOk && infoOk && warningCompact && infoCompact && warningTone && infoTone && !pageErrors.length
    console.log(ok ? 'RESULT: ANT_ALERT_GLOBAL_OK' : 'RESULT: ANT_ALERT_GLOBAL_CHECK_FAILED')
    console.log(pageErrors.length ? `pageErrors: ${pageErrors.join(' | ')}` : 'no page errors')
  } catch (err) {
    console.log(`RESULT: SCRIPT_ERROR ${err.message}`)
    console.log(pageErrors.length ? `pageErrors: ${pageErrors.join(' | ')}` : 'no page errors')
  } finally {
    await browser.close()
  }
})()
