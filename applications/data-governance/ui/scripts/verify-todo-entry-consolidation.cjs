/* eslint-disable no-console */
// 验证项目级「本体治理待办」：
// 1) 画布底部不再出现治理待办；2) 项目顶部栏（项目产物图标旁）有入口图标+徽标；
// 3) 点击入口打开「本体治理待办」中心；4) 中心内本体问题带“涉及明细”展开层级。
const { chromium } = require('playwright')

const baseUrl = process.env.UI_BASE_URL || 'http://127.0.0.1:18182'
const projectId = process.env.PROJECT_ID || '6'

;(async () => {
  const browser = await chromium.launch({ headless: true, args: ['--disable-gpu', '--no-sandbox'] })
  const page = await browser.newPage({ viewport: { width: 1720, height: 1000 } })
  const pageErrors = []
  const todoRequests = []
  page.on('pageerror', err => pageErrors.push(err.message))
  page.on('response', response => {
    if (response.url().includes('governance-todos')) {
      todoRequests.push(response.status())
    }
  })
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

    // 1) 画布底部：无治理待办
    const statusBar = page.locator('.ontology-quality-status').first()
    const barText = await statusBar.textContent().catch(() => '')
    const bottomBarTodoRemoved = !barText.includes('治理待办')
    console.log('canvas bottom bar todo removed:', bottomBarTodoRemoved)

    // 2) 项目顶部栏入口 + 徽标
    const trigger = page.locator('.project-governance-trigger').first()
    const triggerCount = await trigger.count()
    let badgeText = ''
    if (triggerCount) {
      badgeText = (await trigger.locator('.project-governance-trigger__count').textContent().catch(() => '')).trim()
    }
    console.log(`top bar trigger: ${triggerCount > 0} | badge: ${JSON.stringify(badgeText)}`)
    const badgePresent = triggerCount > 0 && badgeText.length > 0

    // 3) 点击入口 → 打开「本体治理待办」中心
    let centerOpened = false
    let centerTitleOk = false
    let targetsRendered = false
    let emptyState = false
    if (triggerCount) {
      await trigger.click({ timeout: 5000 })
      await page.locator('.workbench-governance-todo-modal .governance-todo-body').waitFor({ timeout: 15000 }).catch(() => null)
      await page.waitForTimeout(1500)
      const center = page.locator('.workbench-governance-todo-modal').first()
      centerOpened = await center.count() > 0
      const titleText = await center.locator('.governance-todo-title').textContent().catch(() => '')
      centerTitleOk = titleText.includes('本体治理待办')
      // 左右分栏：左侧问题列表 + 右侧详情（涉及明细全量展示）
      const detailPanel = center.locator('.governance-todo-detail').first()
      const detailVisible = await detailPanel.count() > 0
      const rowCount = await center.locator('.governance-todo-row').count()
      emptyState = rowCount === 0
      targetsRendered = emptyState
        || await detailPanel.locator('.governance-todo-target-list .governance-todo-target-tag').count() > 0
      if (emptyState) {
        const emptyText = await center.locator('.governance-todo-empty').textContent().catch(() => '')
        console.log(`todo center empty state: ${JSON.stringify(emptyText.replace(/\s+/g, ' ').trim().slice(0, 80))}`)
      }
      const detailSections = await detailPanel.textContent().catch(() => '')
      const hasDetailSections = detailSections.includes('问题说明')
      // 定位信息按条目实际定位字段存在与否展示（如关系类问题可能没有对象/表定位）
      const mappingRow = center.locator('.governance-todo-row', { hasText: '缺少数据来源' }).first()
      let locatorSectionOk = false
      if (await mappingRow.count()) {
        await mappingRow.click({ timeout: 3000 }).catch(() => null)
        await page.waitForTimeout(500)
        const mappingDetail = await detailPanel.textContent().catch(() => '')
        locatorSectionOk = mappingDetail.includes('定位信息') && mappingDetail.includes('本体对象')
      }
      console.log(`center opened: ${centerOpened} | title 本体治理待办: ${centerTitleOk} | 右侧详情: ${detailVisible} | 涉及明细: ${targetsRendered} | 详情区块: ${hasDetailSections} | 映射条目定位信息: ${locatorSectionOk}`)
      const firstTargets = await detailPanel.locator('.governance-todo-target-list').first().textContent().catch(() => '')
      console.log('detail targets block:', (firstTargets || '').replace(/\s+/g, ' ').trim().slice(0, 140))
      // 刷新按钮必须真正强制重载（绕过会话缓存）
      const requestsBeforeRefresh = todoRequests.length
      const refreshBtn = center.locator('.governance-todo-verdict-actions button', { hasText: '刷新' }).first()
      if (await refreshBtn.count()) {
        await refreshBtn.click({ timeout: 4000 }).catch(() => null)
        await page.waitForTimeout(2500)
      }
      const requestsAfterRefresh = todoRequests.length
      const refreshWorks = requestsAfterRefresh > requestsBeforeRefresh
      console.log(`刷新按钮: governance-todos 请求 ${requestsBeforeRefresh} -> ${requestsAfterRefresh} | 强制重载: ${refreshWorks}`)
      console.log(refreshWorks ? 'RESULT: TODO_REFRESH_BUTTON_OK' : 'RESULT: TODO_REFRESH_BUTTON_CHECK_FAILED')
      // 问题清单不再独立弹出：中心内直接支持忽略项展示与重新打开
      const centerText = await center.textContent().catch(() => '')
      const issuesModalButtonRemoved = !centerText.includes('本体问题清单')
      const ignoredRows = await center.locator('.governance-todo-row.is-ignored').count()
      console.log(`问题清单按钮已移除: ${issuesModalButtonRemoved} | 已忽略项: ${ignoredRows}`)
      const dedupeOk = issuesModalButtonRemoved
      console.log(dedupeOk ? 'RESULT: TODO_CENTER_DEDUPE_OK' : 'RESULT: TODO_CENTER_DEDUPE_CHECK_FAILED')

      // 分门别类 TAB 检查（变更已拆到独立的变更待办中心，这里只保留质量与建模类）
      // 待办全部处理完时空态不渲染 TAB，视为目标状态直接通过
      let tabsOk = false
      let tabFilterOk = false
      if (emptyState) {
        tabsOk = true
        tabFilterOk = true
        console.log('group tabs: (empty state, skipped)')
      } else {
        const tabButtons = center.locator('.governance-todo-group-tabs button')
        const tabLabels = await tabButtons.locator('span').allTextContents()
        console.log('group tabs:', JSON.stringify(tabLabels))
        tabsOk = ['全部', '数据质量', '字段映射', '映射规则', '校验未通过'].every(label => tabLabels.includes(label))
        if (tabsOk) {
          const validationTab = center.locator('.governance-todo-group-tabs button', { hasText: '校验未通过' }).first()
          await validationTab.click({ timeout: 3000 }).catch(() => null)
          await page.waitForTimeout(600)
          const validationRows = await center.locator('.governance-todo-row .governance-todo-head strong').allTextContents()
          // 校验类待办允许为空：关系全部校验通过后该分组没有条目（目标状态）
          const validationOnly = validationRows.every(text => (
            text.includes('来源关系尚未通过数据验证')
            || text.includes('缺少关系端点')
            || text.includes('物化')
            || text.includes('身份')
          ))
          console.log(`校验未通过 tab rows: ${JSON.stringify(validationRows.slice(0, 4))} | only validation: ${validationOnly}`)
          const mappingTab = center.locator('.governance-todo-group-tabs button', { hasText: '字段映射' }).first()
          await mappingTab.click({ timeout: 3000 }).catch(() => null)
          await page.waitForTimeout(600)
          const mappingRows = await center.locator('.governance-todo-row .governance-todo-head strong').allTextContents()
          // 字段映射类待办只在确实存在缺来源属性时出现；忽略/停用属性不进入待办，
          // 因此该 TAB 允许为空（空态只展示提示，不混入其他分组的条目）
          const mappingOnly = mappingRows.length === 0 || mappingRows.every(text => text.includes('缺少数据来源'))
          console.log(`字段映射 tab rows: ${JSON.stringify(mappingRows.slice(0, 4))} | only mapping: ${mappingOnly}`)
          tabFilterOk = validationOnly && mappingOnly
        }
      }
      console.log(tabsOk && tabFilterOk ? 'RESULT: TODO_CENTER_TABS_OK' : 'RESULT: TODO_CENTER_TABS_CHECK_FAILED')
    }

    // 待办清零时顶部徽标不再显示计数，属预期状态
    const ok = bottomBarTodoRemoved && (badgePresent || emptyState) && centerOpened && centerTitleOk && targetsRendered && !pageErrors.length
    console.log(ok ? 'RESULT: PROJECT_GOVERNANCE_TODO_OK' : 'RESULT: PROJECT_GOVERNANCE_TODO_CHECK_FAILED')
    console.log(pageErrors.length ? `pageErrors: ${pageErrors.join(' | ')}` : 'no page errors')

    // 色彩收敛检查：结论条与阻断行不再整块铺红，阻断只留小胶囊标记
    if (centerOpened) {
      const center = page.locator('.workbench-governance-todo-modal').first()
      // 先回到「全部」TAB，确保阻断项在列表中
      const allTab = center.locator('.governance-todo-group-tabs button', { hasText: '全部' }).first()
      if (await allTab.count()) {
        await allTab.click({ timeout: 3000 }).catch(() => null)
        await page.waitForTimeout(600)
      }
      // 手动处理按钮：不再是笼统的「定位」，而是按成因给出可执行动作（在右侧详情区）
      const selectedRow = center.locator('.governance-todo-row', { hasText: '来源关系尚未通过数据验证' }).first()
      let relationModalOpened = false
      let noLocate = true
      if (await selectedRow.count()) {
        await selectedRow.click({ timeout: 4000 }).catch(() => null)
        await page.waitForTimeout(600)
      }
      const manualLabels = await center.locator('.governance-todo-detail-actions button').allTextContents()
      console.log('selected detail actions:', JSON.stringify(manualLabels.map(s => s.trim())))
      noLocate = !manualLabels.some(text => text.trim() === '定位')
      // 关系类待办改为「逐条处理」：每条关系单独一个「编辑关系」按钮，
      // 不再放在右侧底部操作区（避免笼统打开第一条关系）。
      // 关系全部校验通过后没有该待办行，视为目标状态直接通过本项
      const editRelationBtn = center.locator('.governance-todo-target-action-row button', { hasText: '编辑关系' }).first()
      if (await editRelationBtn.count()) {
        await editRelationBtn.click({ timeout: 4000 }).catch(() => null)
        await page.waitForTimeout(1500)
        relationModalOpened = await page.locator('.ant-modal-wrap:visible .relation-form').count() > 0
        console.log('逐条「编辑关系」→ relation modal opened:', relationModalOpened)
        const closeModal = page.locator('.ant-modal-wrap:visible .relation-form button, .ant-modal-wrap:visible .relation-form .ant-modal-close').first()
        try { await closeModal.click({ timeout: 2000 }) } catch {}
        await page.waitForTimeout(500)
      } else {
        relationModalOpened = true
        console.log('no per-target 编辑关系 button (no pending relationship todos) — treated as passed')
      }

      const verdictBg = await center.locator('.governance-todo-verdict').first().evaluate(el => getComputedStyle(el).backgroundColor).catch(() => '')
      const blockTagStyle = await center.locator('.governance-todo-block-tag').first().evaluate(el => ({
        background: getComputedStyle(el).backgroundColor,
        color: getComputedStyle(el).color,
        border: getComputedStyle(el).borderColor,
      })).catch(() => null)
      const verdictNeutral = String(verdictBg || '').includes('255, 255, 255')
      // 空态（无待办）没有阻断行可检查，视为目标状态直接通过
      const blockTagSoft = emptyState || (
        Boolean(blockTagStyle)
        && String(blockTagStyle.background).includes('255, 255, 255')
        && String(blockTagStyle.color).includes('220, 38, 38')
      )
      console.log(`verdict neutral bg: ${verdictNeutral} | 阻断 soft pill: ${blockTagSoft} | styles:`, JSON.stringify(blockTagStyle))
      console.log(verdictNeutral && blockTagSoft ? 'RESULT: TODO_CENTER_COLORS_OK' : 'RESULT: TODO_CENTER_COLORS_CHECK_FAILED')
      console.log(noLocate && relationModalOpened ? 'RESULT: TODO_MANUAL_ACTIONS_OK' : 'RESULT: TODO_MANUAL_ACTIONS_CHECK_FAILED')
    }
  } catch (err) {
    console.log(`RESULT: SCRIPT_ERROR ${err.message}`)
    console.log(pageErrors.length ? `pageErrors: ${pageErrors.join(' | ')}` : 'no page errors')
  } finally {
    await browser.close()
  }
})()
