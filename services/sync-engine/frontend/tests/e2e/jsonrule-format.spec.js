import { test, expect } from '@playwright/test'
import { readFile } from 'node:fs/promises'

const baseURL = process.env.JSONRULE_UI_URL || 'http://127.0.0.1:18083'
const uiPrefix = '/api/v1/plugins/remote-ui/remote.data_sync_service/ui/'

test.use({
  viewport: { width: 1440, height: 1100 },
  launchOptions: {
    ...(process.env.CHROMIUM_PATH ? { executablePath: process.env.CHROMIUM_PATH } : {}),
    args: ['--no-sandbox'],
  },
})

test('selected JSONRule format controls preview, download and push, including late preview responses', async ({ page }, testInfo) => {
  const pushes = []
  const pageErrors = []
  let delayStandard = false
  let releaseStandard
  let standardRequested
  page.on('pageerror', error => pageErrors.push(error.message))
  const payload = format => {
    const name = format === 'standard' ? '/demo/customer' : 'customer'
    const jsonrule = {
      datasetDesc: '客户数据', classList: [name],
      classDefs: [{ name, showName: '客户', attrs: [] }], relationshipDefs: {},
    }
    return {
      jsonrule_format: format, namespace: 'demo', jsonrule,
      text_content: JSON.stringify(jsonrule, null, 2),
      summary: { class_count: 1 }, target: { name: '测试问数' },
    }
  }
  await page.route('**/api/**', async route => {
    const url = new URL(route.request().url())
    if (url.pathname.startsWith(uiPrefix)) return route.continue()
    let data = { items: [], total: 0 }
    if (url.pathname.endsWith('/namespaces')) {
      data = { items: [{ id: 5, name: 'demo', is_default: true }] }
    } else if (url.pathname.endsWith('/jsonrule/preview')) {
      const format = url.searchParams.get('jsonrule_format')
      if (delayStandard && format === 'standard') {
        standardRequested()
        await new Promise(resolve => { releaseStandard = resolve })
      }
      data = payload(format)
    } else if (url.pathname.endsWith('/jsonrule/run')) {
      pushes.push(Object.fromEntries(url.searchParams))
      data = { status: 'completed', data_permission_report: { counts: {} } }
    }
    return route.fulfill({ json: { code: 200, data } })
  })

  await page.goto(`${baseURL}${uiPrefix}jsonrule?projectId=42`)
  const code = page.locator('.smartqa-jsonrule-code')
  const standard = page.getByText('标准模式', { exact: true })
  const passthrough = page.getByText('数据库直连', { exact: true })
  const push = page.getByRole('button', { name: '推送 OntologyGraph', exact: true })
  await expect(code).toContainText('"name": "/demo/customer"')
  await expect(push).toBeEnabled()
  await expect(page.locator('.smartqa-jsonrule-namespace-card')).toBeVisible()
  await page.screenshot({ path: testInfo.outputPath('standard.png'), fullPage: true })

  await passthrough.click()
  await expect(code).toContainText('"name": "customer"')
  await expect(page.locator('.smartqa-jsonrule-namespace-card')).toHaveCount(0)
  await expect(push).toBeEnabled()
  const downloadPromise = page.waitForEvent('download')
  await page.getByRole('button', { name: /下载 OntologyGraph/ }).click()
  const download = await downloadPromise
  const downloadPath = testInfo.outputPath('passthrough.json')
  await download.saveAs(downloadPath)
  expect(JSON.parse(await readFile(downloadPath, 'utf8')).classList).toEqual(['customer'])
  await push.click()
  await expect.poll(() => pushes.length).toBe(1)
  expect(pushes[0].jsonrule_format).toBe('passthrough')
  expect(pushes[0].namespace_id).toBeUndefined()
  await expect(code).toContainText('"name": "customer"')
  await page.screenshot({ path: testInfo.outputPath('passthrough.png'), fullPage: true })

  delayStandard = true
  const pendingStandard = new Promise(resolve => { standardRequested = resolve })
  await standard.click()
  await pendingStandard
  await expect(push).toBeDisabled()
  await passthrough.click()
  await expect(code).toContainText('"name": "customer"')
  const oldResponse = page.waitForResponse(response => response.url().includes('jsonrule/preview') && response.url().includes('jsonrule_format=standard'))
  releaseStandard()
  await oldResponse
  await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))))
  await expect(code).toContainText('"name": "customer"')

  delayStandard = false
  await standard.click()
  await expect(code).toContainText('"name": "/demo/customer"')
  await push.click()
  await expect.poll(() => pushes.length).toBe(2)
  expect(pushes[1].jsonrule_format).toBe('standard')
  expect(pushes[1].namespace_id).toBe('5')
  expect(pageErrors).toEqual([])
})
