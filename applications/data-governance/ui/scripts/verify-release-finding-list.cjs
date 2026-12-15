/* eslint-disable no-console */
/**
 * 冒烟验证：「版本与发布 → 待提交版本 → 待处理问题列表」（`WorkbenchValidationFindingList.vue`）。
 *
 * 怎么走到这个弹框（本文件把路径固化下来，省得下次再找）：
 *   工作台没有直达「版本与发布」的入口按钮；可达路径是
 *   `?governance_todos=1&change_todos=1` → 变更待办中心「去发布」→「版本与发布」弹框（candidates TAB）。
 *   其中 `governance_todos=1` 是必需的：只有它会 `loadGovernanceTodos({ force: true })` 拉全量待办；
 *   项目级徽标用的是 `fast: true`，而 fast 模式**不返回 `ontology_pending_publish`**，
 *   单个 `?change_todos=1` 时「去发布」按钮可能不出现（详见 docs/lessons/bugs.md 2026-10-09 条）。
 *
 * 断言的取向（按项目测试口径：UI 样式不写断言，只查"坏了立刻看得出"的可感知项）：
 *   1. 问题卡片渲染出来；
 *   2. 「发现的问题 / 建议怎么做 / AI 处理」三个元素都在；
 *   3. 「AI 处理」是**实心主按钮**（不是原来的整行 text 按钮）；
 *   4. 同根因的多条问题**能区分**（标题行有对象标识 chip）；
 *   5. 没有左侧竖条装饰（`border-left` 非 0）。
 *
 * 用法：
 *   node frontend/scripts/verify-release-finding-list.cjs [projectId] [ontologyId]
 *   默认已验证过的样本：项目 6 / 本体 8（候选 v1.3，4 条关系物化发现）。
 * 退出码：全通过 0，否则 1。
 */
const { chromium } = require('playwright')

const baseUrl = process.env.UI_BASE_URL || 'http://127.0.0.1:18182'
const projectId = Number(process.argv[2] || process.env.PROJECT_ID || 6)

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

    await page.goto(`${baseUrl}/project/${projectId}/workbench?governance_todos=1&change_todos=1`, { waitUntil: 'domcontentloaded', timeout: 30000 })
    await page.waitForSelector('.project-shell', { timeout: 60000 })
    await page.waitForTimeout(12000)

    const goPublish = page.locator('.ant-modal button', { hasText: '去发布' }).first()
    if (!(await goPublish.count())) {
      console.log('RESULT: NO_GO_PUBLISH_BUTTON（fast 全量覆盖竞态，或多会话重建窗口；先重跑一次）')
      return
    }
    await goPublish.evaluate(el => el.click())
    await page.waitForTimeout(9000)

    const modal = page.locator('.workbench-governance-modal')
    if (!(await modal.count())) {
      console.log('RESULT: NO_GOVERNANCE_MODAL')
      return
    }

    // 在版本列表里找第一个有待处理问题的候选
    const rail = modal.locator('.version-rail-item')
    const railCount = await rail.count()
    let cardCount = 0
    for (let index = 0; index < railCount; index += 1) {
      await rail.nth(index).evaluate(el => el.click())
      await page.waitForTimeout(4000)
      cardCount = await modal.locator('.validation-finding').count()
      if (cardCount > 0) break
    }
    console.log(`version rail: ${railCount} 项 | problem cards: ${cardCount}`)
    if (!cardCount) {
      console.log('RESULT: NO_PROBLEM_CARDS（该项目的候选当前没有待处理问题）')
      return
    }

    const labels = await modal.locator('.validation-finding .validation-finding__label').allInnerTexts()
    const hasProblemLabel = labels.some(text => text.includes('发现的问题'))
    const hasAdviceLabel = labels.some(text => text.includes('建议怎么做'))
    const aiButton = modal.locator('.validation-finding__ai').first()
    const aiIsPrimary = String(await aiButton.getAttribute('class') || '').includes('ant-btn-primary')
    const aiText = await aiButton.innerText()
    const subjects = await modal.locator('.validation-finding__target').allInnerTexts()
    const distinctSubjects = new Set(subjects.map(text => String(text).trim()).filter(Boolean)).size
    // 卡片本身有 1px 四边统一描边（这是边框，不是装饰）；左侧竖条的特征是"只有左边一条且更粗/更艳"
    const noLeftAccent = await page.evaluate(() => Array.from(document.querySelectorAll('.validation-finding'))
      .every((el) => {
        const cs = getComputedStyle(el)
        return cs.borderLeftWidth === cs.borderTopWidth && cs.borderLeftColor === cs.borderTopColor
      }))

    console.log(`发现的问题 标签: ${hasProblemLabel} | 建议怎么做 标签: ${hasAdviceLabel}`)
    console.log(`AI 处理 按钮: "${aiText.trim()}" 实心主按钮=${aiIsPrimary}`)
    console.log(`对象标识 chip: ${subjects.length} 个，去重后 ${distinctSubjects} 个（同根因多条要能区分）`)
    console.log(`无左侧竖条（四边描边一致）: ${noLeftAccent}`)

    ok = hasProblemLabel && hasAdviceLabel && aiIsPrimary && subjects.length > 0
      && distinctSubjects > 1 && noLeftAccent && !pageErrors.length
    console.log(ok ? 'RESULT: RELEASE_FINDING_LIST_OK' : 'RESULT: RELEASE_FINDING_LIST_CHECK_FAILED')
  } catch (err) {
    console.log(`RESULT: SCRIPT_ERROR ${err.message}`)
  } finally {
    console.log(pageErrors.length ? `pageErrors: ${pageErrors.slice(0, 3).join(' | ')}` : 'no page errors')
    await browser.close()
    process.exit(ok ? 0 : 1)
  }
})()
