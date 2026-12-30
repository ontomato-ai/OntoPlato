/* eslint-disable no-console */
/**
 * 冒烟验证：「空白占位页」与画布浮层互斥（用户 2026-10-09 要求）。
 *
 * 背景：`WorkbenchOntologyGraph.vue` 里这些浮层原来只按 `activeGraphView` 显示，
 * 于是数据为空时它们照样压在整幅能力页（`.workbench-empty-guide`）上：
 *   本体模型视图：
 *     ① `.ontology-canvas-top-status`  左上角「全部业务域 / 邻域」切换工具栏（没有域可切）
 *     ② `.ontology-mini-stats`         左下角上方「域 0 · 对象 0 · 属性 0 …」（全是 0，草稿文案还会被裁）
 *     ③ `.ontology-quality-status`     左下角「建模质量 -- / 字段覆盖 -- / 映射率 -- / 可回答率 --」（全是 --）
 *   数据来源视图：
 *     ④ `.source-quality-status`       「数据来源 / 表 -- · 字段映射率 -- · 字段覆盖 -- · 待处理字段 --」
 * 修法：都加 `&& !shouldShowWorkbenchEmptyGuide`。**保留**顶部建模工具栏
 * （关系图谱 / 对象视图 / 映射规则 / 预览 / 造样例 / 导出）——用户没有要求去掉它。
 *
 * 断言的是**互斥不变量**（对任一项目都成立，不写死某个项目必须是空态）：
 *   某个面板下：占位页可见 ⇒ 该面板的浮层都不存在；浮层可见 ⇒ 占位页不存在。
 *
 * 用法：node frontend/scripts/verify-ontology-empty-chrome.cjs [空项目id] [有数据项目id]
 *   默认 2（无本体 / 无数据来源）与 267（已发布本体 22 对象 / 22 张源表）。
 * 退出码：全通过 0，否则 1。
 */
const { chromium } = require('playwright')

const baseUrl = process.env.UI_BASE_URL || 'http://127.0.0.1:18182'
const emptyProjectId = Number(process.argv[2] || 2)
const modelProjectId = Number(process.argv[3] || 267)

/** panel key → [面板名, 该面板下必须与占位页互斥的浮层] */
const PANELS = [
  ['ontology.model', '本体模型', [
    ['.ontology-canvas-top-status', '左上角业务域切换工具栏'],
    ['.ontology-mini-stats', '域/对象/属性统计'],
    ['.ontology-quality-status', '左下角建模质量状态条'],
  ]],
  ['ontology.data', '数据来源', [
    ['.source-quality-status', '数据来源覆盖概览状态条'],
  ]],
]

function readState(selectors) {
  const visible = (sel) => {
    const el = document.querySelector(sel)
    if (!el) return false
    const cs = getComputedStyle(el)
    const r = el.getBoundingClientRect()
    return cs.display !== 'none' && r.width > 0 && r.height > 0
  }
  const state = { emptyGuide: visible('.workbench-empty-guide'), chrome: {} }
  for (const sel of selectors) state.chrome[sel] = visible(sel)
  return state
}

async function checkPanel(page, projectId, panelKey, panelName, chrome, expect) {
  await page.goto(`${baseUrl}/project/${projectId}/workbench?panel=${panelKey}`, { waitUntil: 'domcontentloaded', timeout: 45000 })
  await page.waitForSelector('.project-shell', { timeout: 60000 })
  await page.waitForTimeout(6000)
  const state = await page.evaluate(readState, chrome.map(([sel]) => sel))
  const chromeVisible = chrome.filter(([sel]) => state.chrome[sel]).map(([, label]) => label)
  console.log(`项目 ${projectId} · ${panelName}: 占位页=${state.emptyGuide ? '显示' : '不显示'} | 浮层=${chromeVisible.length ? chromeVisible.join('、') : '无'}`)
  const exclusive = state.emptyGuide ? chromeVisible.length === 0 : chromeVisible.length === chrome.length
  if (!exclusive) {
    console.log('  ✗ 互斥不变量被破坏（期望：占位页可见 ⇒ 无浮层；浮层可见 ⇒ 全部都在）')
    return false
  }
  if (expect && expect !== (state.emptyGuide ? 'empty' : 'data')) {
    console.log(`  ✗ 该项目不是预期的「${expect === 'empty' ? '空' : '有数据'}」状态（换一个项目 id 跑）`)
    return false
  }
  console.log('  ✓ 互斥不变量成立')
  return true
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

    const results = []
    for (const [panelKey, panelName, chrome] of PANELS) {
      results.push(await checkPanel(page, emptyProjectId, panelKey, panelName, chrome, 'empty'))
      results.push(await checkPanel(page, modelProjectId, panelKey, panelName, chrome, 'data'))
    }
    ok = results.every(Boolean) && !pageErrors.length
    console.log(ok ? 'RESULT: EMPTY_GUIDE_CHROME_EXCLUSION_OK' : 'RESULT: EMPTY_GUIDE_CHROME_EXCLUSION_CHECK_FAILED')
  } catch (err) {
    console.log(`RESULT: SCRIPT_ERROR ${err.message}`)
  } finally {
    console.log(pageErrors.length ? `pageErrors: ${pageErrors.slice(0, 3).join(' | ')}` : 'no page errors')
    await browser.close()
    process.exit(ok ? 0 : 1)
  }
})()
