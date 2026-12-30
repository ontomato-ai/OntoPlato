/* eslint-disable no-console */
// 临时验证脚本：编辑关系 / 编辑对象弹框的左右分栏行为。
// 关系：打开待办中心 → 逐条「编辑关系」→ 切到「来源数据支撑」→ 校验第二栏出现。
// 对象：结构树节点「编辑对象」→ 选主来源表 → 校验第二栏出现。
const { chromium } = require('playwright')

const baseUrl = process.env.UI_BASE_URL || 'http://127.0.0.1:18182'

;(async () => {
  const browser = await chromium.launch({ headless: true })
  const page = await browser.newPage({ viewport: { width: 1680, height: 1000 } })
  try {
    await page.goto(`${baseUrl}/login`, { waitUntil: 'domcontentloaded', timeout: 30000 })
    await page.waitForSelector('input[placeholder*="账号"]', { timeout: 20000 })
    await page.fill('input[placeholder*="账号"]', 'admin')
    await page.fill('input[placeholder*="密码"]', 'admin123')
    await page.click('button:has-text("登 录"), button:has-text("登录")')
    await page.waitForTimeout(5000)
    await page.goto(`${baseUrl}/project/8/workbench?governance_todos=1`, { waitUntil: 'domcontentloaded', timeout: 30000 })
    try {
      await page.waitForSelector('.governance-todo-body', { timeout: 60000 })
      await page.waitForSelector('.governance-todo-row', { timeout: 30000 })
    } catch {
      console.log('todo center failed to open:', page.url())
      return
    }
    await page.waitForTimeout(2000)
    // 1) 关系弹框：选中“关系仅表达本体语义”条目，点逐条「编辑关系」
    const relationRow = page.locator('.governance-todo-row').filter({ hasText: '关系仅表达本体语义' }).first()
    if (await relationRow.count()) {
      await relationRow.click()
      await page.waitForTimeout(600)
      const editBtn = page.locator('.governance-todo-target-action-row button').filter({ hasText: '编辑关系' }).first()
      if (await editBtn.count()) {
        await editBtn.click()
        await page.waitForSelector('.relation-form', { timeout: 15000 })
        await page.waitForTimeout(600)
        const modalBefore = await page.locator('.ant-modal').filter({ hasText: '编辑关系' }).first()
        console.log('RELATION modal open:', await modalBefore.count())
        console.log('RELATION split before:', await page.locator('.relation-form-columns.is-split').count())
        const modeRadio = page.locator('label.ant-radio-wrapper').filter({ hasText: '来源数据支撑' }).first()
        if (await modeRadio.count()) {
          await modeRadio.click()
          await page.waitForTimeout(600)
          console.log('RELATION split after:', await page.locator('.relation-form-columns.is-split').count())
          console.log('RELATION materialization visible:', await page.locator('.materialization-section').isVisible().catch(() => false))
          const box = await page.locator('.relation-form-columns').boundingBox().catch(() => null)
          console.log('RELATION columns box:', box ? `${Math.round(box.width)}x${Math.round(box.height)}` : 'n/a')
          const modalBox = await page.locator('.ant-modal').filter({ hasText: '编辑关系' }).boundingBox().catch(() => null)
          console.log('RELATION modal width:', modalBox ? Math.round(modalBox.width) : 'n/a')
        }
        await page.keyboard.press('Escape')
        await page.waitForTimeout(500)
      } else {
        console.log('no 编辑关系 button found')
      }
    } else {
      console.log('no relationship row found')
    }

    // 2) 对象弹框：切到对象树，点「编辑对象」
    await page.keyboard.press('Escape')
    await page.waitForTimeout(400)
    await page.goto(`${baseUrl}/project/8/workbench`, { waitUntil: 'domcontentloaded', timeout: 30000 })
    try {
      await page.waitForSelector('.navigation-item', { timeout: 45000 })
    } catch {
      console.log('navigation items not found:', page.url())
      return
    }
    await page.waitForTimeout(1500)
    // 先加载数据来源 TAB，确保来源 Schema 表已加载，再回到本体模型打开对象弹框
    const dataNav = page.locator('.navigation-item').filter({ hasText: '数据来源' }).first()
    if (await dataNav.count()) {
      await dataNav.click()
      await page.waitForTimeout(4000)
    }
    const navItem = page.locator('.navigation-item').filter({ hasText: '本体模型' }).first()
    if (await navItem.count()) {
      await navItem.click()
      await page.waitForTimeout(1500)
    }
    try {
      await page.waitForSelector('button[aria-label="新建本体对象"]', { timeout: 30000 })
    } catch {
      console.log('create-object button not found:', page.url())
      return
    }
    await page.locator('button[aria-label="新建本体对象"]').first().click()
    await page.waitForSelector('.object-form', { timeout: 15000 })
    await page.waitForTimeout(600)
    console.log('OBJECT modal open:', await page.locator('.ant-modal').filter({ hasText: '创建对象' }).count())
    console.log('OBJECT split before table select:', await page.locator('.object-form-columns.is-split').count())
    const tableSelect = page.locator('.source-table-block .ant-select').first()
    if (await tableSelect.count()) {
      await tableSelect.click()
      await page.waitForTimeout(800)
      const option = page.locator('.ant-select-dropdown .ant-select-item-option').first()
      if (await option.count()) {
        await option.click()
        await page.waitForTimeout(700)
        console.log('OBJECT split after table select:', await page.locator('.object-form-columns.is-split').count())
        console.log('OBJECT identity visible:', await page.locator('.identity-section').isVisible().catch(() => false))
        const modalBox = await page.locator('.ant-modal').filter({ hasText: '创建对象' }).boundingBox().catch(() => null)
        console.log('OBJECT modal width:', modalBox ? Math.round(modalBox.width) : 'n/a')
      } else {
        console.log('no source table option in dropdown')
      }
    } else {
      console.log('no source-table select found')
    }
  } finally {
    await browser.close()
  }
})().catch(error => { console.error(error); process.exit(1) })
