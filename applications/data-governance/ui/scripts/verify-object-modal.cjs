/* eslint-disable no-console */
// 验证“创建对象”弹框的排版与身份提示区域风格。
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
    await page.waitForTimeout(4000)
    const rail = page.locator('[class*="workbench-rail"], [class*="navigation"] button, .workbench-left-nav button', { hasText: '本体模型' }).first()
    try { await rail.click({ timeout: 8000 }) } catch {}
    await page.waitForTimeout(3500)

    // 画布工具：新建本体对象 → 点击画布空白处
    const addNodeBtn = page.locator('button[aria-label="新建本体对象"]').first()
    try { await addNodeBtn.click({ timeout: 6000 }) } catch {}
    await page.waitForTimeout(500)
    const canvas = page.locator('.workbench-relation-graph canvas, .workbench-relation-graph').first()
    const canvasBox = await canvas.boundingBox().catch(() => null)
    if (canvasBox) {
      // 画布左上角空白区域点击
      await page.mouse.click(canvasBox.x + 30, canvasBox.y + 30)
    }
    await page.waitForTimeout(1200)

    const modal = page.locator('.object-form')
    await modal.waitFor({ timeout: 10000 }).catch(() => null)
    if (!(await modal.count())) {
      console.log('RESULT: OBJECT_MODAL_NOT_OPENED')
      console.log('pageErrors:', pageErrors.slice(0, 3))
      await browser.close()
      return
    }
    console.log('object modal opened')

    const headings = await modal.locator('.section-heading h3').allTextContents()
    console.log('sections:', JSON.stringify(headings))

    // 提示区域样式检查
    const hint = modal.locator('.identity-hint')
    const hintStyles = await hint.evaluate(el => {
      const style = window.getComputedStyle(el)
      return {
        fontSize: style.fontSize,
        background: style.backgroundColor,
        border: style.border,
        padding: style.padding,
        lineHeight: style.lineHeight,
      }
    }).catch(() => null)
    console.log('identity hint styles:', JSON.stringify(hintStyles))
    const hintText = await hint.textContent().catch(() => '')
    console.log('identity hint text:', hintText.trim().slice(0, 60))

    // 双列布局：名称与别名是否同行
    const nameBox = await modal.locator('input[placeholder="如: Customer"]').boundingBox().catch(() => null)
    const aliasBox = await modal.locator('input[placeholder="如: 客户"]').boundingBox().catch(() => null)
    const sameRow = nameBox && aliasBox && Math.abs(nameBox.y - aliasBox.y) < 12
    console.log('name/alias same row:', sameRow)

    // 弹框整体高度（滚动区）
    const formBox = await modal.boundingBox().catch(() => null)
    console.log('form height:', formBox ? Math.round(formBox.height) : null)

    const ok = headings.includes('基础信息')
      && headings.includes('对象身份与来源')
      && hintText.includes('手动指定对象身份')
      && hintStyles && hintStyles.fontSize === '12px'
      && hintStyles.background === 'rgb(248, 250, 252)'
      && sameRow
      && formBox && formBox.height < 640
    console.log(ok ? 'RESULT: OBJECT_MODAL_UX_OK' : 'RESULT: OBJECT_MODAL_UX_BROKEN')
    console.log(pageErrors.length ? `pageErrors: ${pageErrors.join(' | ')}` : 'no page errors')
  } catch (err) {
    console.log(`RESULT: SCRIPT_ERROR ${err.message}`)
    console.log(pageErrors.length ? `pageErrors: ${pageErrors.join(' | ')}` : 'no page errors')
  } finally {
    await browser.close()
  }
})()
