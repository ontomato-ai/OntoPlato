import { test, expect } from '@playwright/test'
import { readFile } from 'node:fs/promises'

// 需先启动 scripts/e2e/execution_test_server.py 和本插件 Vite。
// 仅向独立验收端口注入测试令牌，不修改生产权限检查。
test('可选脚本插件发布 Python 版本并执行 DAG', async ({ page }) => {
  // 验收环境也必须走上传门禁，不能再依赖已移除的项目内安装按钮。
  // 先运行 scripts/release/build-dag-plugin.py，或显式提供测试插件包路径。
  const pluginPackage = process.env.EXECUTION_TEST_PLUGIN_PACKAGE
  if (!pluginPackage) throw new Error('请提供 EXECUTION_TEST_PLUGIN_PACKAGE')
  const upload = await page.request.post('http://127.0.0.1:29481/api/v1/application/execution/package/upload', {
    headers: { 'X-Data-Sync-Token': process.env.EXECUTION_TEST_TOKEN },
    multipart: { file: { name: 'script-dag.zip', mimeType: 'application/zip', buffer: await readFile(pluginPackage) } },
  })
  expect(upload.ok()).toBeTruthy()
  const errors = []
  page.on('pageerror', error => errors.push(error.message))
  await page.route('**/api/v1/application/execution/**', async route => {
    await route.continue({ headers: { ...route.request().headers(), 'X-Data-Sync-Token': process.env.EXECUTION_TEST_TOKEN } })
  })
  await page.goto('http://127.0.0.1:29482/execution?project_id=919')
  await Promise.all([
    page.waitForResponse(response => response.url().includes('/execution/overview') && response.ok()),
    page.getByRole('button', { name: '脚本与执行器', exact: true }).click(),
  ])
  await expect(page.getByText('插件已启用', { exact: true })).toBeVisible()
  const suffix = String(Date.now())
  await page.getByPlaceholder('脚本名称', { exact: true }).fill('浏览器脚本-' + suffix)
  await page.getByPlaceholder('粘贴所选语言脚本。Java 入口为 Main；版本发布后不可修改，变更需发布新版本。').fill('print("browser-dag-ok")')
  await page.getByRole('button', { name: '验证并发布新版本', exact: true }).click()
  const row = page.getByRole('row').filter({ hasText: '浏览器脚本-' + suffix })
  await expect(row).toContainText('ready', { timeout: 30000 })
  await page.getByRole('button', { name: '填入已发布脚本节点' }).click()
  await page.getByPlaceholder('流程名称', { exact: true }).fill('浏览器流程-' + suffix)
  await page.getByRole('button', { name: '发布流程版本', exact: true }).click()
  const dag = page.getByRole('row').filter({ hasText: '浏览器流程-' + suffix })
  await dag.getByRole('button', { name: '执行', exact: true }).click()
  await page.waitForTimeout(6000)
  await page.getByRole('button', { name: '刷新状态', exact: true }).click()
  await page.getByRole('button', { name: '过程与日志' }).first().click()
  await expect(page.locator('.execution-log')).toContainText('browser-dag-ok', { timeout: 15000 })
  await page.screenshot({ path: 'output/playwright/script-execution.png', fullPage: true })
  expect(errors).toEqual([])
})
