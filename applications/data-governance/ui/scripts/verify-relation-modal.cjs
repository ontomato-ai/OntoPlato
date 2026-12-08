/* eslint-disable no-console */
// 验证创建关系弹框的人性化改造：
// 1) ID 表达式自动取自对象身份规则；2) 驱动侧/表面向用户表述；
// 3) 表选项表名在前；4) AI 命名可回填；5) “让 AI 评估关系”关闭弹框并只回填提示词不发送。
const { chromium } = require('playwright')

const baseUrl = process.env.UI_BASE_URL || 'http://127.0.0.1:18182'
const projectId = process.env.PROJECT_ID || '6'

;(async () => {
  const browser = await chromium.launch({ headless: true, args: ['--disable-gpu', '--no-sandbox'] })
  const page = await browser.newPage({ viewport: { width: 1720, height: 1000 } })
  const pageErrors = []
  page.on('pageerror', err => pageErrors.push(err.message))
  page.on('response', async (response) => {
    if (response.url().includes('relationship-name')) {
      const status = response.status()
      const bodyText = await response.text().catch(() => '')
      console.log(`relationship-name response: ${status} ${bodyText.slice(0, 220)}`)
    }
  })
  page.on('console', (msg) => {
    if (msg.type() === 'error') console.log('console.error:', msg.text().slice(0, 200))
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
    await page.waitForTimeout(4000)
    const rail = page.locator('[class*="workbench-rail"], [class*="navigation"] button, .workbench-left-nav button', { hasText: '本体模型' }).first()
    try { await rail.click({ timeout: 8000 }) } catch {}
    await page.waitForTimeout(3500)

    // 连接手柄拖拽创建关系：handle A -> handle B
    const handles = page.locator('.relation-connection-handle')
    const handleCount = await handles.count()
    console.log('connection handles:', handleCount)
    if (handleCount >= 2) {
      const boxA = await handles.nth(0).boundingBox()
      const boxB = await handles.nth(1).boundingBox()
      if (boxA && boxB) {
        // 手柄位于节点右缘外侧，目标判定以节点中心为准：
        // 节点中心 ≈ 手柄位置 - (节点半径 32 + 间隙 4 + 手柄半径 6.5)
        await page.mouse.move(boxA.x + boxA.width / 2, boxA.y + boxA.height / 2)
        await page.mouse.down()
        await page.mouse.move(boxB.x - 42, boxB.y, { steps: 12 })
        await page.mouse.up()
      }
    }

    const modal = page.locator('.relation-form')
    await modal.waitFor({ timeout: 15000 }).catch(() => null)
    if (!(await modal.count())) {
      console.log('RESULT: RELATION_MODAL_NOT_OPENED')
      console.log('pageErrors:', pageErrors.slice(0, 3))
      await browser.close()
      return
    }
    console.log('relation modal opened')

    // 切到“根据来源数据生成”以显示物化规则区（选项文案曾叫「来源数据支撑」，已随 UI 改名）
    const backedRadio = page.locator('label', { hasText: '根据来源数据生成' }).first()
    try { await backedRadio.click({ timeout: 5000 }) } catch {}
    await page.waitForTimeout(600)

    const idExpressions = await page.locator('.identity-expression code').allTextContents()
    const idTags = await page.locator('.identity-expression').locator('text=自动取自对象身份规则').count()
    console.log('id expressions:', JSON.stringify(idExpressions), '| auto tags:', idTags)
    const driverSideLabel = await page.locator('.relation-form', { hasText: '关系记录所在侧' }).count()
    const driverTableLabel = await page.locator('.relation-form', { hasText: '关系记录所在表' }).count()
    console.log('driver labels visible:', driverSideLabel > 0, driverTableLabel > 0)

    // 表选项：表名在前
    const sourceTableSelect = page.locator('.join-row .ant-select').first()
    try {
      await sourceTableSelect.click({ timeout: 4000 })
      await page.waitForTimeout(500)
      const firstOption = await page.locator('.ant-select-dropdown:visible .ant-select-item-option-content').first().textContent().catch(() => '')
      console.log('first table option:', firstOption?.trim().slice(0, 80))
      await page.mouse.click(880, 600)
      await page.waitForTimeout(400)
    } catch { console.log('table option check skipped') }

    // AI 命名回填
    const aiButton = page.locator('.ai-name-btn').first()
    try { await aiButton.click({ timeout: 4000 }) } catch {}
    await page.waitForTimeout(9000)
    const edgeName = await page.locator('input[placeholder="如: belongsTo"]').inputValue().catch(() => '')
    const edgeAlias = await page.locator('input[placeholder="如: 归属于、拥有、命中"]').inputValue().catch(() => '')
    const loadingText = await page.locator('.ai-loading-text').count()
    console.log('AI name backfill: edge_name=', JSON.stringify(edgeName), 'edge_alias=', JSON.stringify(edgeAlias), '| loading text:', loadingText)
    const noticeText = await page.locator('.ant-message').textContent().catch(() => '')
    console.log('ant-message:', noticeText.trim().slice(0, 120))

    // 让 AI 评估关系：弹框关闭 + 回填提示词不发送
    const analyzeBtn = page.locator('.relation-form button', { hasText: '让 AI 评估关系' }).first()
    try { await analyzeBtn.click({ timeout: 6000 }) } catch (err) { console.log('analyze click failed:', err.message) }
    await page.waitForTimeout(1500)
    const modalVisible = await page.locator('.ant-modal-wrap:visible .relation-form').count()
    const aiPanelCount = await page.locator('.ai-chat-panel').count()
    const composerValue = await page.locator('.ai-chat-panel .c-input, .ai-chat-panel textarea').first().inputValue().catch(() => '')
    const sendingLine = await page.locator('.thinking-line, .model-request-inline').count()
    const aiFeedback = await page.locator('.ai-name-feedback').textContent().catch(() => '')
    const descriptionValue = await page.locator('.relation-form textarea').first().inputValue().catch(() => '')
    console.log('modal visible:', modalVisible > 0, '| ai panel:', aiPanelCount, '| composer:', JSON.stringify(composerValue.slice(0, 80)))
    console.log('ai feedback:', JSON.stringify(aiFeedback.trim().slice(0, 90)), '| description backfilled:', descriptionValue.length > 0)
    console.log('auto-send state (should be 0):', sendingLine)

    const nameBackfilled = Boolean(edgeName || edgeAlias)
    const feedbackShown = aiFeedback.includes('AI 暂时无法确定这两个对象之间的关系名称')
    const ok = idExpressions.length === 2 && idTags === 2
      && driverSideLabel > 0 && driverTableLabel > 0
      && modalVisible === 0
      && composerValue.includes('请评估这条本体关系')
      && sendingLine === 0
      && (nameBackfilled || feedbackShown)
    console.log(ok ? 'RESULT: RELATION_MODAL_UX_OK' : 'RESULT: RELATION_MODAL_UX_BROKEN')
    console.log(pageErrors.length ? `pageErrors: ${pageErrors.join(' | ')}` : 'no page errors')
  } catch (err) {
    console.log(`RESULT: SCRIPT_ERROR ${err.message}`)
    console.log(pageErrors.length ? `pageErrors: ${pageErrors.join(' | ')}` : 'no page errors')
  } finally {
    await browser.close()
  }
})()
