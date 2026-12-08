import { test, expect } from '@playwright/test'

test.use({ viewport: { width: 1440, height: 1100 }, launchOptions: { channel: 'chrome' } })

test('本体结构显示实际远端数量，区分真实零条与未获取', async ({ page }) => {
  const errors = []
  page.on('pageerror', error => errors.push(error.message))
  const prefix = '/api/v1/plugins/remote-ui/remote.data_sync_service/ui/'
  await page.route('**/api/**', async route => {
    const path = new URL(route.request().url()).pathname
    if (path.startsWith(prefix)) return route.continue()
    let data = { items: [], total: 0 }
    if (path.endsWith('/namespaces')) data = { items: [{ id: 5, name: 'demo', is_default: true }] }
    if (path.endsWith('/ontology-sync/diff')) data = {
      classes: { added: [], modified: [], removed: [], unchanged: [
        { class_name: 'author', class_alias: '作者', attrCount: 1, rows: 19 },
        { class_name: 'empty', class_alias: '空表', attrCount: 1, rows: 0 },
        { class_name: 'unavailable', class_alias: '计数不可读', attrCount: 1, rows: null },
      ] },
      relations: {}, remote_summary: { class_count: 3, relation_type_count: 0 },
    }
    await route.fulfill({ json: { code: 200, success: true, data } })
  })
  const base = process.env.METADATA_UI_URL || 'http://127.0.0.1:18084'
  await page.goto(`${base}${prefix}legacy-app/ontology-sync?projectId=49`)
  await expect(page.getByRole('columnheader', { name: '远端数据量' })).toBeVisible()
  await expect(page.getByRole('row').filter({ hasText: '作者' }).getByRole('cell', { name: '19', exact: true })).toBeVisible()
  await expect(page.getByRole('row').filter({ hasText: '空表' }).getByRole('cell', { name: '0', exact: true })).toBeVisible()
  await expect(page.getByRole('row').filter({ hasText: '计数不可读' }).getByRole('cell', { name: '未获取', exact: true })).toBeVisible()
  await page.screenshot({ path: 'output/playwright/metadata-remote-counts.png', fullPage: true })
  expect(errors).toEqual([])
})
