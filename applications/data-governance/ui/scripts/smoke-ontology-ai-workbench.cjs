const { chromium } = require('playwright')

const baseUrl = process.env.UI_BASE_URL || 'http://127.0.0.1:3002'
const username = process.env.UI_USERNAME || 'admin'
const password = process.env.UI_PASSWORD || 'admin123'
const projectName = process.env.UI_PROJECT_NAME || 'A'
const timeoutMs = Number(process.env.SMOKE_TIMEOUT_MS || 180000)
const screenshotDir = process.env.UI_SCREENSHOT_DIR || '/tmp'
const chromiumExecutablePath = process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE || ''

function buildBrowserLaunchOptions() {
  const options = {
    headless: true,
    args: [
      // Codex macOS seatbelt can deny Chromium's multi-process Mach service
      // registration. Single-process mode keeps smoke tests usable in that
      // sandbox while preserving normal Playwright page automation.
      '--single-process',
      '--in-process-gpu',
      '--disable-gpu',
      '--disable-software-rasterizer',
      '--disable-crash-reporter',
      '--disable-crashpad',
      '--disable-breakpad',
      '--no-sandbox',
    ],
  }
  if (chromiumExecutablePath) {
    options.executablePath = chromiumExecutablePath
  }
  return options
}

const actions = [
  { key: 'one_click_modeling', button: '一键建模', modalOk: '开始建模', modal: true },
  { key: 'identify_entities', button: 'AI识别本体', modalOk: '开始识别', modal: true },
  { key: 'suggest_domains', button: 'AI分域' },
  { key: 'infer_relations', button: '重建关系' },
  { key: 'validate_questions', button: '问题验证', expectValidationView: true },
]

async function login(page) {
  await page.goto(`${baseUrl}/`, { waitUntil: 'networkidle', timeout: 30000 })
  const data = await page.evaluate(async ({ username, password }) => {
    const formData = new URLSearchParams()
    formData.append('username', username)
    formData.append('password', password)
    const response = await fetch('/api/v1/auth/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
      body: formData.toString(),
    })
    if (!response.ok) throw new Error(`登录失败：${response.status} ${await response.text()}`)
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
  }, data)
}

async function api(page, path, options = {}) {
  return page.evaluate(async ({ path, options }) => {
    const token = localStorage.getItem('accessToken')
    const response = await fetch(path, {
      ...options,
      headers: {
        ...(options.headers || {}),
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
    })
    const text = await response.text()
    let data = null
    try { data = text ? JSON.parse(text) : null } catch { data = text }
    if (!response.ok) throw new Error(`${response.status} ${path}: ${text.slice(0, 300)}`)
    return data?.data ?? data
  }, { path, options })
}

async function resolveProjectId(page) {
  const projects = await api(page, '/api/v1/projects')
  const list = Array.isArray(projects) ? projects : (projects.projects || projects.items || [])
  const project = list.find(item => item.name === projectName) || list[0]
  if (!project?.id) throw new Error(`未找到项目：${projectName}`)
  return Number(project.id)
}

async function latestConversation(page, projectId) {
  const payload = await api(page, `/api/v1/ai/conversations?status=active&project_id=${projectId}`)
  const list = Array.isArray(payload) ? payload : (payload.items || payload.conversations || [])
  return list.find(item => item.module === 'ontology_modeling') || list[0] || null
}

async function replayEvents(page, conversationId) {
  const payload = await api(page, `/api/v1/ai/conversations/${conversationId}/events?after_sequence=0&limit=500`)
  return Array.isArray(payload?.events) ? payload.events : []
}

async function waitForCompletion(page, conversationId, actionKey) {
  const deadline = Date.now() + timeoutMs
  let lastEvents = []
  while (Date.now() < deadline) {
    lastEvents = await replayEvents(page, conversationId).catch(() => lastEvents)
    const error = lastEvents.find(evt => ['error', 'execution_failed', 'tool_call_failed'].includes(evt.event_type || evt.type))
    const completed = lastEvents.find(evt => {
      const eventType = evt.event_type || evt.type
      const evtAction = evt.action || evt.execution_context?.action || evt.context?.action
      return eventType === 'execution_completed' && (!evtAction || evtAction === actionKey)
    })
    if (error) return { ok: false, status: 'error', event: error, events: lastEvents }
    if (completed) return { ok: true, status: 'completed', event: completed, events: lastEvents }
    await page.waitForTimeout(2500)
  }
  return { ok: false, status: 'timeout', events: lastEvents }
}

async function chooseFirstDatasourceTable(page) {
  await page.waitForSelector('.ds-block', { timeout: 30000 })
  const firstBlock = page.locator('.ds-block').first()
  const expand = firstBlock.locator('.ds-row')
  await expand.click()
  await page.waitForSelector('.ds-table-row', { timeout: 30000 })
  await page.locator('.ds-table-row .ant-checkbox-input').first().check({ force: true })
}

async function triggerAction(page, action) {
  await page.getByText(action.button, { exact: true }).first().click()
  if (action.modal) {
    await chooseFirstDatasourceTable(page)
    await page.getByRole('button', { name: action.modalOk }).click()
  }
}

async function main() {
  const browser = await chromium.launch(buildBrowserLaunchOptions())
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } })
  const results = []

  page.on('console', msg => {
    if (msg.type() === 'error') console.log('browser-console-error', msg.text())
  })
  page.on('response', async response => {
    if (response.url().includes('/api/') && response.status() >= 500) {
      console.log('api-5xx', response.status(), response.url(), (await response.text().catch(() => '')).slice(0, 200))
    }
  })

  try {
    await login(page)
    const projectId = await resolveProjectId(page)
    await page.evaluate(id => localStorage.setItem('currentProjectId', String(id)), projectId)
    await page.goto(`${baseUrl}/ontology-modeling?project_id=${projectId}`, { waitUntil: 'networkidle', timeout: 30000 })
    await page.waitForTimeout(2500)

    for (const action of actions) {
      const before = await latestConversation(page, projectId).catch(() => null)
      await triggerAction(page, action)
      await page.waitForTimeout(2500)
      const after = await latestConversation(page, projectId)
      const conversationId = after?.conversation_id
      const conversationChanged = before?.conversation_id !== conversationId
      const result = conversationId
        ? await waitForCompletion(page, conversationId, action.key)
        : { ok: false, status: 'missing_conversation', events: [] }
      const bodyText = await page.locator('body').innerText({ timeout: 5000 }).catch(() => '')
      const screenshotPath = `${screenshotDir}/smoke-${action.key}.png`
      await page.screenshot({ path: screenshotPath, fullPage: true }).catch(() => null)
      results.push({
        action: action.key,
        button: action.button,
        conversationId,
        conversationChanged,
        status: result.status,
        ok: result.ok,
        eventCount: result.events?.length || 0,
        finalSummary: result.event?.summary || result.event?.payload?.summary || '',
        hasWorkbenchText: /AI助手|全局AI工作台|执行完成|开始执行|工具/.test(bodyText),
        validationViewVisible: action.expectValidationView ? bodyText.includes('问题验证') : undefined,
        screenshotPath,
      })
    }

    console.log(JSON.stringify({ projectName, projectId, results }, null, 2))
    if (results.some(item => !item.ok)) process.exitCode = 1
  } finally {
    await browser.close()
  }
}

if (require.main === module) {
  main().catch(error => {
    console.error(error)
    process.exit(1)
  })
}

module.exports = { main }
