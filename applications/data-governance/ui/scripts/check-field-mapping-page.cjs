const { chromium } = require('playwright')

const baseUrl = process.env.UI_BASE_URL || 'http://127.0.0.1:3002'
const username = process.env.UI_USERNAME || 'admin'
const password = process.env.UI_PASSWORD || 'admin123'
const projectName = process.env.UI_PROJECT_NAME || 'A'
const screenshotPath = process.env.UI_SCREENSHOT || '/tmp/field-mapping-a-after.png'
const chromiumExecutablePath = process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE || ''

function buildBrowserLaunchOptions() {
  const options = {
    headless: true,
    args: [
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

if (process.env.SMOKE_ONTOLOGY_AI === '1') {
  require('./smoke-ontology-ai-workbench.cjs').main()
    .catch(error => {
      console.error(error)
      process.exit(1)
    })
  return
}

async function login(page) {
  await page.goto(`${baseUrl}/login`, { waitUntil: 'networkidle', timeout: 30000 })
  const data = await page.evaluate(async ({ username, password }) => {
    const formData = new URLSearchParams()
    formData.append('username', username)
    formData.append('password', password)
    const response = await fetch('/api/v1/auth/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
      body: formData.toString(),
    })
    if (!response.ok) {
      throw new Error(`登录失败：${response.status} ${await response.text()}`)
    }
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

async function resolveProjectId(page) {
  const projects = await page.evaluate(async () => {
    const token = localStorage.getItem('accessToken')
    const res = await fetch('/api/v1/projects', {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    })
    if (!res.ok) return []
    const data = await res.json()
    if (Array.isArray(data)) return data
    return data.projects || data.data || data.items || []
  })
  const project = projects.find(item => item.name === projectName) || projects[0]
  if (!project?.id) {
    throw new Error(`未找到项目：${projectName}`)
  }
  return project.id
}

async function selectMappingTab(page) {
  await page.goto(`${baseUrl}/ontology-modeling?project_id=${process.env.UI_PROJECT_ID || ''}`, {
    waitUntil: 'networkidle',
    timeout: 30000,
  })
  await page.waitForTimeout(1200)
  await page.getByText('字段映射').first().click()
  await page.waitForTimeout(2500)
}

async function main() {
  const browser = await chromium.launch(buildBrowserLaunchOptions())
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } })

  page.on('response', async response => {
    if (response.url().includes('/api/') && response.status() >= 400) {
      const body = await response.text().catch(() => '')
      console.log('api-error', response.status(), response.url(), body.slice(0, 160))
    }
  })

  try {
    await login(page)
    const projectId = process.env.UI_PROJECT_ID || await resolveProjectId(page)
    await page.evaluate((id) => {
      localStorage.setItem('currentProjectId', String(id))
    }, projectId)
    await selectMappingTab(page)
    await page.screenshot({ path: screenshotPath, fullPage: true })

    const frame = await page.locator('.fm-list-frame').boundingBox().catch(() => null)
    const firstRow = await page.locator('.fm-list-item').first().boundingBox().catch(() => null)
    const bodyText = await page.locator('body').innerText({ timeout: 10000 }).catch(() => '')
    console.log(JSON.stringify({
      url: page.url(),
      projectId,
      screenshotPath,
      hasFieldMappingFrame: !!frame,
      frame,
      firstRow,
      bodyPreview: bodyText.slice(0, 1200),
    }, null, 2))
  } finally {
    await browser.close()
  }
}

main().catch(error => {
  console.error(error)
  process.exit(1)
})
