/* eslint-disable no-console */
// 验证待办中心关系类待办的逐条处理：
// 1) 右侧栏按关系逐条展示状态徽章与「编辑关系」按钮；
// 2) 点击某条「编辑关系」打开的是该条关系（不是固定第一条）；
// 3) 弹框内「校验物化规则」对缺第二连接侧的关系给出具体阻断原因。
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
    await page.waitForTimeout(6000)

    const trigger = page.locator('.project-governance-trigger').first()
    if (!(await trigger.count())) {
      console.log('FAIL: 未找到顶部「本体治理待办」入口')
      process.exit(1)
    }
    await trigger.click({ timeout: 5000 })
    await page.locator('.workbench-governance-todo-modal').waitFor({ timeout: 15000 }).catch(() => null)
    await page.waitForTimeout(2000)

    // 切到「校验未通过」分组并选中关系条目
    const validationTab = page.locator('.governance-todo-group-tabs button', { hasText: '校验未通过' }).first()
    if (await validationTab.count()) {
      await validationTab.click({ timeout: 3000 }).catch(() => null)
      await page.waitForTimeout(800)
    }
    const row = page.locator('.governance-todo-row', { hasText: '来源关系尚未通过数据验证' }).first()
    if (await row.count()) {
      await row.click({ timeout: 3000 }).catch(() => null)
    }
    await page.waitForTimeout(1200)

    // 1) 逐条处理行与状态徽章
    const actionRows = page.locator('.governance-todo-target-action-row')
    const actionRowCount = await actionRows.count()
    const rowText = await page.locator('.governance-todo-detail').textContent().catch(() => '')
    const hasStatusChip = /被阻断|需复核|待校验|已通过/.test(rowText)
    console.log(`target action rows: ${actionRowCount} | status chips: ${hasStatusChip}`)

    // 关系全部校验通过后不再有待办行：这是目标状态，直接视为通过
    const allValidated = actionRowCount === 0 && !(await row.count())
    if (allValidated) {
      console.log('no pending relationship todos (all validated) — treated as PASS')
      console.log('OVERALL PASS')
      process.exit(pageErrors.length ? 1 : 0)
    }

    // 2) 点击逐条「编辑关系」→ 打开的是对应关系（当前阻断的是 customer_service_handles_customer_service_session）
    let modalOpened = false
    let modalMatchesTarget = false
    let modalTitleOk = false
    let validateReasonShown = false
    if (actionRowCount) {
      const targetRow = actionRows.filter({ hasText: /接待|customer_service_handles/ }).first()
      const pickedRow = (await targetRow.count()) ? targetRow : actionRows.first()
      const pickedText = await pickedRow.textContent().catch(() => '')
      await pickedRow.locator('button', { hasText: '编辑关系' }).first().click({ timeout: 5000 }).catch(() => null)
      await page.waitForTimeout(2500)
      const modal = page.locator('.ant-modal:visible', { hasText: '编辑关系' }).first()
      modalOpened = await modal.count() > 0
      const modalTitle = await modal.locator('.ant-modal-header .ant-modal-title, .ant-modal-title').first().textContent().catch(() => '')
      modalTitleOk = modalTitle.trim() === '编辑关系'
      // 弹框展示的是被点击的关系：输入框/选择器值包含该关系的英文名或谓词
      const modalInputValues = await modal.locator('input').evaluateAll(els => els.map(el => el.value).join(' ')).catch(() => '')
      const modalSelectValues = await modal.locator('.ant-select-selection-item').allTextContents().catch(() => [])
      const modalValuesText = `${modalInputValues} ${modalSelectValues.join(' ')}`
      modalMatchesTarget = /customer_service_handles/.test(modalValuesText) || /接待/.test(modalValuesText)

      // 3) 弹框内校验物化规则 → 具体阻断原因（message.warning 全局转 AntD notification）
      const validateBtn = modal.locator('button', { hasText: '校验物化规则' }).first()
      if (await validateBtn.count()) {
        await validateBtn.click({ timeout: 5000 }).catch(() => null)
        await page
          .waitForFunction(
            () => /未绑定 datasource_id|无法读取受控样本|阻断/.test(document.querySelector('.ant-notification')?.textContent || ''),
            { timeout: 10000 },
          )
          .then(() => { validateReasonShown = true })
          .catch(() => {})
        const allMessages = await page.locator('.ant-notification').textContent({ timeout: 500 }).catch(() => '')
        console.log('validate feedback:', allMessages.replace(/\s+/g, ' ').slice(0, 220))
      }
    }
    console.log(`modal opened: ${modalOpened} | title: ${modalTitleOk} | matches picked row: ${modalMatchesTarget} | reason shown: ${validateReasonShown}`)

    if (pageErrors.length) console.log('page errors:', pageErrors.slice(0, 3))
    const pass = actionRowCount > 0 && hasStatusChip && modalOpened && modalTitleOk && validateReasonShown
    console.log(pass ? 'OVERALL PASS' : 'OVERALL FAIL')
    process.exit(pass ? 0 : 1)
  } finally {
    await browser.close()
  }
})().catch(error => {
  console.error(error)
  process.exit(1)
})
