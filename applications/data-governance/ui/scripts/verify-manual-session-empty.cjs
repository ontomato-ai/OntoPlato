/* eslint-disable no-console */
// 验证手动新建会话的空态：简洁文案 + 快捷方式，点击后回填输入框。
const { chromium } = require('playwright')

const baseUrl = process.env.UI_BASE_URL || 'http://datagov.localhost:18182'
const projectId = process.env.PROJECT_ID || '6'
const username = process.env.UI_USERNAME || 'admin'
const password = process.env.UI_PASSWORD || 'admin123'

;(async () => {
  const browser = await chromium.launch({
    headless: true,
    args: ['--disable-gpu', '--no-sandbox'],
  })
  const page = await browser.newPage({ viewport: { width: 1680, height: 1000 } })
  const pageErrors = []
  page.on('pageerror', err => pageErrors.push(err.message))
  try {
    await page.goto(`${baseUrl}/`, { waitUntil: 'domcontentloaded', timeout: 30000 })
    const auth = await page.evaluate(async ({ username, password }) => {
      const formData = new URLSearchParams()
      formData.append('username', username)
      formData.append('password', password)
      const response = await fetch('/api/v1/auth/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
        body: formData.toString(),
      })
      if (!response.ok) throw new Error(`登录失败：${response.status}`)
      return response.json()
    }, { username, password })
    await page.evaluate((payload) => {
      const user = payload.user || {}
      localStorage.setItem('accessToken', payload.access_token)
      localStorage.setItem('refreshToken', payload.refresh_token || '')
      localStorage.setItem('userInfo', JSON.stringify({
        id: user.id,
        username: user.username,
        name: user.full_name || user.username,
        full_name: user.full_name || user.username,
        email: user.email,
        status: user.status || 'active',
        must_change_password: user.must_change_password ?? false,
        token_version: user.token_version ?? 1,
        is_superuser: user.is_superuser ?? false,
      }))
    }, auth)

    await page.goto(`${baseUrl}/project/${projectId}/workbench?view=ontology`, { waitUntil: 'domcontentloaded', timeout: 30000 })
    await page.waitForTimeout(4000)

    // 新手引导遮罩（.gc-root/.gc-backdrop）会拦截所有点击：先关掉再操作
    const guide = page.locator('.gc-root')
    if (await guide.count()) {
      await page.locator('.gc-btn--ghost', { hasText: '关闭' }).first().click({ force: true }).catch(() => null)
      await page.waitForTimeout(500)
      if (await guide.count()) await page.evaluate(() => document.querySelector('.gc-root')?.remove())
    }

    // 点击“新会话”，进入手动新建的会话
    const newButton = page.locator('.right-panel-action-btn', { hasText: '新会话' }).first()
    await newButton.waitFor({ timeout: 30000 }).catch(() => null)
    try {
      await newButton.click({ timeout: 8000 })
    } catch (err) {
      console.log('WARN: 新会话 button click failed:', err.message)
    }
    await page.waitForTimeout(2000)

    const empty = page.locator('.ai-workspace-empty')
    await empty.waitFor({ timeout: 30000 }).catch(() => null)
    if (!(await empty.count())) {
      console.log('RESULT: EMPTY_STATE_NOT_VISIBLE')
      console.log('pageErrors:', pageErrors.slice(0, 3))
      await browser.close()
      return
    }

    const title = await empty.locator('h3').textContent().catch(() => '')
    const description = await empty.locator('.empty-hero p').textContent().catch(() => '')
    const chips = await empty.locator('.suggestion-bubble').count()
    const chipTitles = await empty.locator('.suggestion-content strong').allTextContents()
    const loadingPanel = await empty.locator('.empty-loading-panel').count()
    const statusBlock = await empty.locator('.empty-status-block').count()
    const adviceHead = await empty.locator('.empty-suggestion-head').count()
    console.log(`title: ${title?.trim()}`)
    console.log(`description: ${description?.trim()}`)
    console.log(`chips: ${chips}; titles: ${JSON.stringify(chipTitles)}`)
    console.log(`loading panel: ${loadingPanel}; status block: ${statusBlock}; advice head: ${adviceHead}`)

    // 点击“数据驱动建模”，应回填输入框
    const skeletonChip = empty.locator('.suggestion-bubble', { hasText: '数据驱动建模' }).first()
    await skeletonChip.click().catch(err => console.log('chip click failed:', err.message))
    await page.waitForTimeout(800)
    // 输入框现在是 contenteditable 的 .c-input（不再是 textarea），两种都兼容
    const composerValue = await page.evaluate(() => {
      const editor = document.querySelector('.c-input')
      if (editor) {
        return editor.isContentEditable ? (editor.textContent || '') : (editor.value || '')
      }
      const textarea = document.querySelector('.chat-composer textarea, textarea')
      return textarea ? textarea.value : ''
    })
    console.log(`composer prefilled: ${JSON.stringify(composerValue)}`)

    const ok = title.trim() === '可以这样开始'
      && chips === 4
      && chipTitles.includes('知识/问题驱动建模')
      && chipTitles.includes('数据驱动建模')
      && chipTitles.includes('手动建模')
      && chipTitles.includes('盘点项目现状')
      // 「补齐映射并验证」已从空态快捷按钮里去掉；「1:1 直映建模」改名为「手动建模」
      && !chipTitles.some(text => text.includes('补齐映射'))
      && !chipTitles.some(text => text.includes('1:1'))
      && loadingPanel === 0
      && statusBlock === 0
      && adviceHead === 0
      && composerValue.includes('请读取数据来源 Schema 与样本，识别对象、属性与关系。')
    console.log(ok ? 'RESULT: SIMPLE_EMPTY_STATE_OK' : 'RESULT: SIMPLE_EMPTY_STATE_BROKEN')
    console.log(pageErrors.length ? `pageErrors: ${pageErrors.join(' | ')}` : 'no page errors')
  } catch (err) {
    console.log(`RESULT: SCRIPT_ERROR ${err.message}`)
    console.log(pageErrors.length ? `pageErrors: ${pageErrors.join(' | ')}` : 'no page errors')
  } finally {
    await browser.close()
  }
})()
