// 验证：用户菜单 →「新手引导」→ 章节选择器（重开路径）
//
// 2026-10 口径变更：帮助中心已改为**右栏标签**（`user.help`），原先的
// 「帮助中心下拉 → 打开引导」入口已不存在；重开引导的入口是左下角用户菜单里的「新手引导」
// （`data-onboarding="user-menu-guide"`）。本脚本按新入口重写。
const { chromium } = require('playwright')
const baseUrl = process.env.UI_BASE_URL || 'http://127.0.0.1:18182'

;(async () => {
  const fd = new URLSearchParams(); fd.append('username', 'admin'); fd.append('password', 'admin123')
  const loginRes = await fetch(`${baseUrl}/api/v1/auth/login`, { method: 'POST', headers: { 'Content-Type': 'application/x-www-form-urlencoded' }, body: fd.toString() })
  const loginData = await loginRes.json()
  const token = loginData?.access_token || loginData?.data?.access_token || ''

  const browser = await chromium.launch({ headless: true })
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } })
  try {
    await page.addInitScript((t) => {
      localStorage.setItem('accessToken', t)
      localStorage.setItem('userInfo', JSON.stringify({ id: 1, name: 'admin', username: 'admin' }))
      // 已完成引导（不再自动弹出）
      localStorage.setItem('datagov_onboarding_projects', JSON.stringify({ '92': { status: 'completed', chapter: 'overview', section: 5 } }))
    }, token)

    await page.goto(`${baseUrl}/project/92/workbench`, { waitUntil: 'networkidle', timeout: 60000 })
    await page.waitForTimeout(2500)
    console.log('① 已完成的项目不再自动弹出:', !(await page.isVisible('.gc-root')))

    // 用户菜单 →「新手引导」
    await page.click('[data-onboarding="shell-user-menu"] .user-menu-btn')
    await page.waitForTimeout(700)
    console.log('② 用户菜单里有「新手引导」:', (await page.locator('[data-onboarding="user-menu-guide"]').count()) > 0)
    await page.click('[data-onboarding="user-menu-guide"]')
    await page.waitForTimeout(1000)
    console.log('③ 章节选择器打开:', await page.isVisible('.gc-picker'))
    console.log('③ 章节列表:', (await page.$$eval('.gc-picker-item strong', els => els.map(e => e.textContent.trim()))).join('、'))

    // 点「本体建模」章节
    await page.click('.gc-picker-item:has-text("本体建模")')
    await page.waitForTimeout(1200)
    console.log('④ 本体建模第一节:', await page.textContent('.gc-card-title').catch(() => ''))

    // 关闭引导
    await page.click('.gc-chapter-bar'); await page.waitForTimeout(600)
    await page.click('.gc-btn--ghost:has-text("关闭")')
    await page.waitForTimeout(500)
    console.log('⑤ 关闭后引导消失:', !(await page.isVisible('.gc-root')))
  } finally {
    await browser.close()
  }
})().catch(e => { console.error(e); process.exit(1) })
