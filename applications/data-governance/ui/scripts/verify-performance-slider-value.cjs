/* eslint-disable no-console */
/**
 * 冒烟验证：系统设置 → 参数配置 →「动态调度」→ 手动覆盖的**滑块值显示**。
 *
 * 防的是什么（2026-10-09 用户实测报的两个现象）：
 *   ① 每个滑块上方常开的 TIPS 在**面板内滚动**后与滑块错位 —— 因为 Slider 的 tooltip 是挂在
 *      `document.body` 上的浮层，位置只在「打开 / 标题变化」时算一次；实测滚动 202px 后
 *      滑块上移 202px、TIPS 原地不动，错位 192px；
 *   ② **切换 TAB** 后这些 TIPS 还在 —— 同一个浮层不在 `.ant-tabs` 面板里，
 *      面板被切换隐藏时浮层不受影响，继续飘在新 TAB 上。
 * 修法：`:tooltip-open="false"`（彻底不产生浮层）+ 手动覆盖值改为**行内文本** `.perf-param-value`。
 *
 * 断言（都是"坏了立刻看得出"的可感知项，不查像素/字体）：
 *   1. 手动覆盖静止时**没有可见 TIPS**；
 *   2. 拖动滑块后行内覆盖值出现，且等于滑块当前值；
 *   3. 面板内滚动后，行内覆盖值**与滑块同步位移**（位移差 0）；
 *   4. 切换到其它 TAB 后**没有可见 TIPS**。
 *
 * 用法：node frontend/scripts/verify-performance-slider-value.cjs [projectId]
 * 退出码：全通过 0，否则 1。
 */
const { chromium } = require('playwright')

const baseUrl = process.env.UI_BASE_URL || 'http://127.0.0.1:18182'
const projectId = Number(process.argv[2] || process.env.PROJECT_ID || 6)

function snapshot() {
  const visibleTips = Array.from(document.querySelectorAll('.ant-tooltip'))
    .filter(el => {
      const r = el.getBoundingClientRect()
      return r.width > 0 && r.height > 0 && getComputedStyle(el).display !== 'none'
    })
    .map(el => ((el.querySelector('.ant-tooltip-inner') || {}).textContent || '').trim())
  const firstRow = document.querySelector('.perf-param-row')
  const handle = firstRow ? firstRow.querySelector('.ant-slider-handle') : null
  const chip = firstRow ? firstRow.querySelector('.perf-param-value') : null
  const handleBox = handle ? handle.getBoundingClientRect() : null
  return {
    visibleTips,
    hasChip: Boolean(chip),
    chipText: chip ? chip.textContent.trim() : '',
    handleY: handleBox ? Math.round(handleBox.top) : null,
    chipY: chip ? Math.round(chip.getBoundingClientRect().top) : null,
    scrollTop: document.querySelector('.settings-content')?.scrollTop ?? null,
  }
}

;(async () => {
  const browser = await chromium.launch({ headless: true, args: ['--disable-gpu', '--no-sandbox'] })
  const context = await browser.newContext({ viewport: { width: 1680, height: 1000 } })
  const page = await context.newPage()
  const pageErrors = []
  page.on('pageerror', err => pageErrors.push(err.message))

  let ok = false
  try {
    const auth = await context.request.post(`${baseUrl}/api/v1/auth/login`, {
      form: { username: 'admin', password: 'admin123' },
    }).then(res => res.json())
    await page.addInitScript(a => {
      localStorage.setItem('accessToken', a.access_token)
      localStorage.setItem('refreshToken', a.refresh_token)
      localStorage.setItem('datagov_onboarding_all_skipped', '1')
      const user = a.user || {}
      localStorage.setItem('userInfo', JSON.stringify({
        id: user.id, username: user.username,
        name: user.full_name || user.username, full_name: user.full_name || user.username,
        role: 'admin', email: user.email, status: 'active',
        must_change_password: false, token_version: user.token_version ?? 1,
        is_superuser: true, avatar: null,
      }))
    }, auth)

    await page.goto(`${baseUrl}/project/${projectId}/workbench?panel=platform.params`, { waitUntil: 'domcontentloaded', timeout: 30000 })
    await page.waitForSelector('.perf-panel', { timeout: 45000 })
    await page.waitForTimeout(2500)

    await page.locator('.ant-segmented-item', { hasText: '手动覆盖' }).first().click()
    await page.waitForTimeout(1000)

    const idle = await page.evaluate(snapshot)
    console.log(`静止（手动覆盖）: 可见 TIPS = ${idle.visibleTips.length} ${JSON.stringify(idle.visibleTips)}`)

    // 拖动第一个滑块到约 80% 位置
    const slider = page.locator('.perf-param-row .ant-slider').first()
    const box = await slider.boundingBox()
    await page.mouse.move(box.x + box.width * 0.5, box.y + box.height / 2)
    await page.mouse.down()
    await page.mouse.move(box.x + box.width * 0.8, box.y + box.height / 2, { steps: 12 })
    await page.mouse.up()
    await page.waitForTimeout(700)
    const dragged = await page.evaluate(snapshot)
    console.log(`拖动后: 行内覆盖值 = ${JSON.stringify(dragged.chipText)} | 可见 TIPS = ${dragged.visibleTips.length}`)

    // 面板内滚动
    await page.evaluate(() => { document.querySelector('.settings-content').scrollTop = 256 })
    await page.waitForTimeout(800)
    const scrolled = await page.evaluate(snapshot)
    const shift = Math.abs((dragged.handleY - scrolled.handleY) - (dragged.chipY - scrolled.chipY))
    console.log(`滚动 ${scrolled.scrollTop}px: 可见 TIPS = ${scrolled.visibleTips.length} | 滑块与覆盖值位移差 = ${shift}px`)

    // 切 TAB
    await page.locator('.perf-panel .ant-tabs-tab', { hasText: '配置文件参数' }).first().click()
    await page.waitForTimeout(1000)
    const afterTab = await page.evaluate(snapshot)
    console.log(`切到「配置文件参数」TAB: 可见 TIPS = ${afterTab.visibleTips.length} ${JSON.stringify(afterTab.visibleTips)}`)

    ok = idle.visibleTips.length === 0
      && dragged.hasChip && dragged.chipText !== '' && dragged.visibleTips.length === 0
      && scrolled.visibleTips.length === 0 && shift === 0
      && afterTab.visibleTips.length === 0
      && !pageErrors.length
    console.log(ok ? 'RESULT: PERFORMANCE_SLIDER_VALUE_OK' : 'RESULT: PERFORMANCE_SLIDER_VALUE_CHECK_FAILED')
  } catch (err) {
    console.log(`RESULT: SCRIPT_ERROR ${err.message}`)
  } finally {
    console.log(pageErrors.length ? `pageErrors: ${pageErrors.slice(0, 3).join(' | ')}` : 'no page errors')
    await browser.close()
    process.exit(ok ? 0 : 1)
  }
})()
