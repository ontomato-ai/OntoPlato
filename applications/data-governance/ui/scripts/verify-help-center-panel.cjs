// 验收：帮助中心标签在「冷启动 + URL 带 tab=data」下不会被自动关掉（2026-11-26 的回归用例）
// 复现条件：新 context（冷缓存）→ 立刻点开用户菜单里的帮助中心 → 观察 3 秒内 active panel 是否被切回数据来源。
// 用法：node scripts/verify-help-center-panel.cjs（默认打 18182，可用 UI_BASE_URL 覆盖）
const { chromium } = require('playwright')
const baseUrl = process.env.UI_BASE_URL || 'http://127.0.0.1:18182'

async function snap(page, label) {
  const s = await page.evaluate(() => {
    const host = document.querySelector('[data-ai-guide="workbench-host"]')
    return {
      url: decodeURIComponent(location.href),
      tabs: [...document.querySelectorAll('.window-tab')].map(el => el.textContent.replace(/\s+/g, ' ').trim()),
      active: host?.getAttribute('data-active-panel') || '',
      panels: JSON.parse(localStorage.getItem('project_shell_layout_1') || 'null')?.openPanels,
      help: !!document.querySelector('.help-docs-viewer'),
    }
  })
  console.log(`[${label}] active=${s.active} help=${s.help} tabs=${JSON.stringify(s.tabs)}`)
  console.log('    url:', s.url)
  return s
}

;(async () => {
  const fd = new URLSearchParams(); fd.append('username', 'admin'); fd.append('password', 'admin123')
  const loginRes = await fetch(`${baseUrl}/api/v1/auth/login`, { method: 'POST', headers: { 'Content-Type': 'application/x-www-form-urlencoded' }, body: fd.toString() })
  const loginData = await loginRes.json()
  const token = loginData?.access_token || loginData?.data?.access_token || ''

  const browser = await chromium.launch({ headless: true })
  try {
    for (let round = 1; round <= 3; round += 1) {
      // 每轮全新 context = 冷缓存（模拟"第一次"）
      const ctx = await browser.newContext({ viewport: { width: 1680, height: 950 } })
      const page = await ctx.newPage()
      await page.addInitScript((t) => {
        localStorage.setItem('accessToken', t)
        localStorage.setItem('userInfo', JSON.stringify({ id: 1, name: 'admin', username: 'admin' }))
        localStorage.setItem('datagov_onboarding_projects', JSON.stringify({ '92': { status: 'completed', chapter: 'overview', section: 5 } }))
        localStorage.setItem('datagov_onboarding_all_skipped', '1')
        localStorage.setItem('project_shell_layout_1', JSON.stringify({
          version: 3, leftVisible: true, leftWidth: 236, centerWidth: 820, rightVisible: true,
          rightWidth: 900, activeMenuKey: '', openPanels: ['ontology.data'], activePanel: 'ontology.data',
        }))
      }, token)
      console.log(`\n===== 第 ${round} 轮（冷启动，URL 带 tab=data）=====`)
      await page.goto(`${baseUrl}/project/92/workbench?view=ontology&tab=data&panel=ontology.data&open=ontology.data`, { waitUntil: 'domcontentloaded', timeout: 90000 })
      // 只等到用户菜单出现就点，尽量贴近"进页面就点帮助中心"
      await page.waitForSelector('[data-onboarding="shell-user-menu"] .user-menu-btn', { timeout: 60000 })
      await page.waitForTimeout(round === 1 ? 300 : 900)
      await snap(page, '点击前')
      await page.click('[data-onboarding="shell-user-menu"] .user-menu-btn')
      await page.waitForTimeout(250)
      await page.click('.menu-item:has-text("帮助中心")')
      await snap(page, '点击后立即')
      for (const ms of [300, 700, 1500, 3000]) {
        await page.waitForTimeout(ms)
        await snap(page, `+${ms}ms`)
      }
      await page.screenshot({ path: `output/probe-help-cold-${round}.png` })
      await ctx.close()
    }
  } finally {
    await browser.close()
  }
})().catch(e => { console.error(e); process.exit(1) })
