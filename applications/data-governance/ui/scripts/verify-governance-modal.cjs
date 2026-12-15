/* eslint-disable no-console */
// 验证本体治理弹框：
// 1) 「建模决策留痕」TAB 已隐藏（只剩 草稿/待提交版本/已固化版本）；
// 2) 切 TAB 不再重复请求版本历史/候选/生命周期/变更接口（会话级缓存）。
const { chromium } = require('playwright')

const baseUrl = process.env.UI_BASE_URL || 'http://127.0.0.1:18182'
const projectId = process.env.PROJECT_ID || '6'

const GOVERNANCE_PATTERNS = [
  /\/ontology\/\d+\/versions/,
  /release-candidates/,
  /lifecycle-summary/,
  /\/v1\/data-access\/changes/,
]

;(async () => {
  const browser = await chromium.launch({ headless: true, args: ['--disable-gpu', '--no-sandbox'] })
  const page = await browser.newPage({ viewport: { width: 1720, height: 1000 } })
  const pageErrors = []
  const governanceRequests = []
  page.on('pageerror', err => pageErrors.push(err.message))
  page.on('response', response => {
    const url = response.url()
    if (GOVERNANCE_PATTERNS.some(pattern => pattern.test(url))) {
      governanceRequests.push(`${response.status()} ${url.split('?')[0]}`)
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

    // 打开治理弹框（画布底部「状态」按钮）
    const statusButton = page.locator('.ontology-quality-status__item--lifecycle').first()
    if (!(await statusButton.count())) {
      console.log('RESULT: NO_GOVERNANCE_BUTTON')
      await browser.close()
      return
    }
    await statusButton.click({ timeout: 5000 })
    await page.locator('.workbench-governance-modal .ant-tabs-tab').first().waitFor({ timeout: 15000 }).catch(() => null)
    await page.waitForTimeout(600)

    // TAB 清单：决策留痕已隐藏
    const tabLabels = await page.locator('.workbench-governance-modal .ant-tabs-tab').allTextContents()
    const normalizedTabs = tabLabels.map(text => text.replace(/\d+/g, '').trim()).filter(Boolean)
    console.log('governance tabs:', JSON.stringify(normalizedTabs))
    const traceHidden = !normalizedTabs.some(text => text.includes('建模决策留痕'))
    const coreTabsOk = ['草稿', '待提交版本', '已固化版本'].every(label => normalizedTabs.some(text => text.includes(label)))

    // 首次加载的请求数
    const baselineCount = governanceRequests.length
    console.log('requests after first open:', baselineCount, governanceRequests.slice(0, 6))

    // 依次切换 TAB（草稿 → 待提交版本 → 已固化版本 → 草稿 → 待提交版本），并确认激活 TAB 确实变化
    const switchedTabs = []
    const clickTab = async (label) => {
      const tab = page.locator('.workbench-governance-modal .ant-tabs-tab', { hasText: label }).first()
      if (await tab.count()) {
        await tab.click({ timeout: 4000 }).catch(() => null)
        await page.waitForTimeout(900)
        const active = await page.locator('.workbench-governance-modal .ant-tabs-tab-active').first().textContent().catch(() => '')
        switchedTabs.push(String(active || '').replace(/\d+/g, '').trim())
      }
    }
    await clickTab('待提交版本')
    await clickTab('已固化版本')
    await clickTab('草稿')
    await clickTab('待提交版本')
    await page.waitForTimeout(800)
    console.log('active tab sequence:', JSON.stringify(switchedTabs))
    const tabsReallySwitched = switchedTabs.every((text, index) => text.includes(['待提交版本', '已固化版本', '草稿', '待提交版本'][index]))

    const afterSwitchCount = governanceRequests.length
    const noExtraRequests = afterSwitchCount === baselineCount
    console.log(`requests after tab switches: ${afterSwitchCount} (baseline ${baselineCount}) | no extra requests: ${noExtraRequests}`)
    if (!noExtraRequests) console.log('extra requests:', governanceRequests.slice(baselineCount))

    // 弹框内容正常渲染
    const bodyText = await page.locator('.workbench-governance-modal .drawer-body').textContent().catch(() => '')
    const bodyRendered = bodyText.length > 0
    console.log('governance body rendered:', bodyRendered)

    // 草稿 TAB：来源结构变化区块已移除（变更统一走变更待办中心）
    await clickTab('草稿')
    const draftText = await page.locator('.workbench-governance-modal .drawer-body').textContent().catch(() => '')
    const changeSectionRemoved = !draftText.includes('来源结构变化')
    console.log('草稿 TAB 无「来源结构变化」区块:', changeSectionRemoved)

    // 已固化版本 TAB：技术术语已改写为用户可读说明
    await clickTab('已固化版本')
    const publishedText = await page.locator('.workbench-governance-modal .drawer-body').textContent().catch(() => '')
    const hasRow = await page.locator('.workbench-governance-modal .version-rail-item').count() > 0
    const noTechJargon = !publishedText.includes('当前目标资格') && !publishedText.includes('过期原因：target_context') && !publishedText.includes('过期原因：data_preview')
    console.log(`已固化版本: 有版本行=${hasRow} | 无技术术语直出=${noTechJargon}`)
    let friendlyLabelsOk = true
    if (hasRow) {
      friendlyLabelsOk = publishedText.includes('发布质量') && publishedText.includes('目标同步资格')
      console.log('已固化版本含可读标签:', friendlyLabelsOk)
    }

    // 待提交版本 TAB：左右分栏（左侧紧凑版本列表 + 右侧内容），点击左侧条目右侧内容跟随切换
    await clickTab('待提交版本')
    const railItems = page.locator('.workbench-governance-modal .version-rail-item')
    const railCount = await railItems.count()
    const detailPanel = page.locator('.workbench-governance-modal .version-detail')
    const splitOk = railCount > 0 && await detailPanel.count() > 0
    let railSwitchOk = false
    if (railCount > 1) {
      const firstTitle = await detailPanel.locator('.version-detail-title strong').first().textContent().catch(() => '')
      await railItems.nth(1).click({ timeout: 3000 }).catch(() => null)
      await page.waitForTimeout(600)
      const secondTitle = await detailPanel.locator('.version-detail-title strong').first().textContent().catch(() => '')
      railSwitchOk = Boolean(secondTitle) && secondTitle !== firstTitle
    } else {
      railSwitchOk = true
    }
    console.log(`待提交版本: 左栏 ${railCount} 项 | 分栏=${splitOk} | 点击左栏切换右栏=${railSwitchOk}`)

    const ok = traceHidden && coreTabsOk && tabsReallySwitched && noExtraRequests && bodyRendered
      && changeSectionRemoved && noTechJargon && friendlyLabelsOk && splitOk && railSwitchOk
    console.log(ok ? 'RESULT: GOVERNANCE_MODAL_OPTIMIZED_OK' : 'RESULT: GOVERNANCE_MODAL_CHECK_FAILED')
    console.log(pageErrors.length ? `pageErrors: ${pageErrors.join(' | ')}` : 'no page errors')
  } catch (err) {
    console.log(`RESULT: SCRIPT_ERROR ${err.message}`)
    console.log(pageErrors.length ? `pageErrors: ${pageErrors.join(' | ')}` : 'no page errors')
  } finally {
    await browser.close()
  }
})()
