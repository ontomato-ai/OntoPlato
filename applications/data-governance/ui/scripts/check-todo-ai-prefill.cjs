/* eslint-disable no-console */
const { chromium } = require('playwright')
;(async () => {
  const browser = await chromium.launch({ headless: true })
  const page = await browser.newPage({ viewport: { width: 1680, height: 1000 } })
  page.on('pageerror', err => console.log('PAGE EXCEPTION:', String(err).slice(0, 200)))
  try {
    await page.goto('http://127.0.0.1:18182/login', { waitUntil: 'domcontentloaded' })
    await page.waitForSelector('input[placeholder*="账号"]')
    await page.fill('input[placeholder*="账号"]', 'admin')
    await page.fill('input[placeholder*="密码"]', 'admin123')
    await page.click('button:has-text("登 录"), button:has-text("登录")')
    await page.waitForTimeout(5000)
    await page.goto('http://127.0.0.1:18182/project/20/workbench', { waitUntil: 'domcontentloaded' })
    await page.waitForTimeout(14000)
    // 页头打开治理待办
    await page.locator('.project-governance-trigger').first().click()
    await page.waitForSelector('.governance-todo-row', { timeout: 30000 })
    // 选中「2 条关系仅表达本体语义」这条
    const row = page.locator('.governance-todo-row').filter({ hasText: '仅表达本体语义' }).first()
    await row.click()
    await page.waitForTimeout(800)
    const detail = page.locator('.governance-todo-detail')
    console.log('buttons:', (await detail.locator('.governance-todo-detail-actions button').allInnerTexts()).map(t => t.replace(/\s+/g, '')))
    await detail.locator('button').filter({ hasText: 'AI 处理' }).first().click()
    await page.waitForTimeout(3000)
    console.log('todo modal visible after AI 处理:', await page.locator('.workbench-governance-todo-modal').isVisible().catch(() => false))
    // AI 面板输入框应预填草稿且未自动发送
    const composer = page.locator('textarea.c-input').first()
    console.log('composer visible:', await composer.isVisible().catch(() => false))
    const draft = await composer.inputValue().catch(() => '')
    console.log('draft head:', draft.replace(/\s+/g, ' ').trim().slice(0, 160))
    console.log('draft contains targets:', draft.includes('仅表达本体语义'))
    console.log('draft contains action guidance:', draft.includes('平台建议') || draft.includes('处理时请遵守'))
    // 未自动发送：会话里不应出现刚发出的用户消息，且无正在执行状态
    const sendingHint = await page.locator('text=AI 正在处理').count()
    console.log('sending hint count:', sendingHint)
    const autoTip = await page.locator('text=已填入操作建议，确认后发送').count()
    console.log('auto-prefill tip count:', autoTip)
    // 用户消息气泡：预填不发送时聊天区仍为空/无新 user 消息
    const chatText = await page.locator('.ai-chat-panel').innerText().catch(() => '')
    console.log('chat panel contains sent issue?', chatText.includes('本体工作台质量检查发现以下问题'))
  } finally {
    await browser.close()
  }
})().catch(error => { console.error('SCRIPT ERROR:', String(error).split('\n')[0]); process.exit(1) })
