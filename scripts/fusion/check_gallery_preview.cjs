#!/usr/bin/env node
/* Browser smoke check for the 175 isolated DataGov preview. */
const fs = require('node:fs')
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || 'playwright')
const assert = require('node:assert/strict')

const [platformUrl, previewUrl, sessionsPath, screenshot] = process.argv.slice(2)
const appId = 'app-datagov-workbench'
const modules = ['本体模型', '资料库', '知识资产', '数据源', '问数语义', '数据同步']

async function main() {
  if (!platformUrl || !previewUrl || !sessionsPath) {
    throw new Error('Usage: check_gallery_preview.cjs <platform-origin> <preview-origin> <isolated-sessions.json> [screenshot]')
  }
  const platform = new URL(platformUrl)
  const preview = new URL(previewUrl)
  assert.notEqual(platform.origin, preview.origin, 'Preview requires a separate origin')
  const [admitted, denied] = JSON.parse(fs.readFileSync(sessionsPath, 'utf8'))
  assert.ok(admitted?.tk && denied?.tk && admitted.domainId !== denied.domainId, 'Need two isolated domain sessions')
  const authenticated = await fetch(`${platform.origin}/api/auth/verify`, { method: 'POST', headers: { tk: admitted.tk } })
  const identity = (await authenticated.json()).data
  assert.ok(authenticated.ok && identity?.id, 'Test domain session is invalid')
  const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_PATH || '/usr/bin/chromium', args: ['--no-sandbox', '--disable-dev-shm-usage', '--disable-gpu', '--single-process'] })
  try {
    const page = await browser.newPage({ viewport: { width: 1800, height: 980 }, locale: 'zh-CN' })
    const assetFailures = []
    page.on('response', response => {
      const url = new URL(response.url())
      if (url.origin !== preview.origin || response.status() < 400) return
      if (!url.pathname.startsWith('/api/v1/') || url.pathname.startsWith('/api/v1/plugins/remote-ui/')) {
        assetFailures.push(`${response.status()} ${url.pathname}`)
      }
    })
    await page.addInitScript(({ origin, token, user }) => {
      if (location.origin !== origin) return
      localStorage.setItem('data_agent_token', token)
      localStorage.setItem('data_agent_user', JSON.stringify(user))
      localStorage.setItem('app-locale', 'zh-CN')
    }, { origin: platform.origin, token: admitted.tk, user: { ...identity, userId: identity.id } })
    await page.goto(`${platform.origin}/#/applications`, { timeout: 30000 })
    await page.getByRole('heading', { name: '应用广场', exact: true }).waitFor()
    await page.getByText('数据治理', { exact: true }).filter({ visible: true }).last().click()
    const frame = page.frameLocator('iframe[title="数据治理工作台"]')
    await frame.locator('.project-shell').waitFor({ timeout: 45000 })
    const dimensions = await frame.locator('.project-shell').evaluate(el => ({
      left: el.querySelector('.shell-left')?.clientWidth,
      right: el.querySelector('.shell-right')?.clientWidth,
      total: el.clientWidth,
      color: getComputedStyle(document.documentElement).getPropertyValue('--color-accent').trim(),
    }))
    assert.ok(dimensions.left > 0 && dimensions.right > 0 && dimensions.total > dimensions.left + dimensions.right, 'Expected three panes')
    assert.equal(dimensions.color, '#315fdb')
    const skip = frame.getByText('本次跳过', { exact: true })
    if (await skip.isVisible()) await skip.click()
    await frame.locator('.gc-root').waitFor({ state: 'hidden', timeout: 8000 })
    const menu = frame.locator('.shell-menu-label')
    for (const name of modules) await menu.getByText(name, { exact: true }).waitFor()
    await frame.getByRole('button', { name: '收起工作台', exact: true }).click()
    await frame.locator('.shell-right').waitFor({ state: 'hidden' })
    await frame.getByRole('button', { name: '展开工作台', exact: true }).click()
    await frame.locator('.shell-right').waitFor({ state: 'visible' })
    await menu.getByText('数据同步', { exact: true }).click()
    const sync = frame.frameLocator('iframe[title="数据同步"]')
    await sync.locator('.sync-v2-nav').locator('button').filter({ hasText: '同步任务' }).click({ timeout: 25000 })
    await sync.locator('.sync-v2-nav-item.active').filter({ hasText: '同步任务' }).waitFor()
    const crossDomain = await fetch(`${platform.origin}/api/data-query/platform/applications/${appId}/panel-uses`, { headers: { tk: denied.tk } })
    assert.equal(crossDomain.status, 403, 'Other domain must not enter')
    const write = await fetch(`${preview.origin}/api/v1/application/release-batches`, { method: 'POST', body: '{}' })
    assert.equal(write.status, 403, 'Isolated UI must not allow writes')
    assert.deepEqual(assetFailures, [], 'Preview static assets must load')
    if (screenshot) await page.screenshot({ path: screenshot })
    console.log('PASS: application gallery, three blue panes, six entries, pane toggle, sync tasks, no static HTTP errors, both permission checks')
  } finally { await browser.close() }
}

main().catch(error => { console.error(error.message); process.exitCode = 1 })
