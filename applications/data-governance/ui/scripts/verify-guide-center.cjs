// 验证引导中心：章节选择器、讲解节、内联术语、高亮节、完成提示
const { chromium } = require('playwright')

const baseUrl = process.env.UI_BASE_URL || 'http://127.0.0.1:18182'

async function clickNext(page) {
  // 讲解卡和高亮浮框的「下一步」都在 .gc-btn--primary 上，选可见的那个
  const btn = await page.locator('.gc-btn--primary:visible').first()
  if (await btn.count()) await btn.click()
}

;(async () => {
  const fd = new URLSearchParams(); fd.append('username', 'admin'); fd.append('password', 'admin123')
  const loginRes = await fetch(`${baseUrl}/api/v1/auth/login`, { method: 'POST', headers: { 'Content-Type': 'application/x-www-form-urlencoded' }, body: fd.toString() })
  const loginData = await loginRes.json()
  const token = loginData?.access_token || loginData?.data?.access_token || ''

  const createRes = await fetch(`${baseUrl}/api/v1/projects`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
    body: JSON.stringify({ name: `引导中心验证_${Date.now()}`, description: '', work_dir: `./projects/guide_${Date.now()}` }),
  })
  const createData = await createRes.json()
  const projectId = createData?.data?.id || createData?.id
  console.log('新项目 id:', projectId)

  const browser = await chromium.launch({ headless: true })
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } })
  try {
    await page.addInitScript((t) => {
      localStorage.setItem('accessToken', t)
      localStorage.setItem('userInfo', JSON.stringify({ id: 1, name: 'admin', username: 'admin' }))
      localStorage.removeItem('datagov_onboarding_projects')
      localStorage.removeItem('datagov_onboarding_state')
      localStorage.removeItem('datagov_onboarding_all_skipped')
      localStorage.removeItem('datagov_onboarding_tip_seen')
    }, token)

    await page.goto(`${baseUrl}/project/${projectId}/workbench?view=ontology`, { waitUntil: 'networkidle', timeout: 60000 })
    await page.waitForTimeout(2500)

    console.log('① 讲解卡:', await page.textContent('.gc-card-title').catch(() => ''), '| 术语:', (await page.$$eval('.gc-glossary-term', els => els.map(e => e.textContent.trim()))).join('/'))
    // 「总体流程」开头是两张讲解卡，再往下才是高亮节；高亮节会先点左栏菜单切模块（openMenu）
    // 再定位锚点，耗时不定 → 一直点到聚光灯出现为止（最多 6 步）。
    let spotHit = false
    for (let i = 0; i < 6 && !spotHit; i += 1) {
      await clickNext(page)
      await page.waitForTimeout(2600)
      spotHit = await page.isVisible('.gc-spotlight')
    }
    console.log('② 高亮节:', await page.textContent('.gc-tip-title').catch(() => ''), '| 术语:', (await page.$$eval('.gc-tip .gc-glossary-term', els => els.map(e => e.textContent.trim()))).join('/'), '| 聚光灯:', spotHit)

    await page.click('.gc-chapter-bar'); await page.waitForTimeout(700)
    console.log('③ 章节数:', await page.$$eval('.gc-picker-item', els => els.length), '|', (await page.$$eval('.gc-picker-item strong', els => els.map(e => e.textContent.trim()))).join('、'))

    await page.click('.gc-picker-item:has-text("本体建模")'); await page.waitForTimeout(900)
    console.log('④ 本体建模第一节:', await page.textContent('.gc-card-title').catch(() => ''))
    // 一路点到「什么情况下可以发布」
    let publishTitle = ''
    for (let i = 0; i < 14; i++) {
      const t = await page.textContent('.gc-card-title').catch(() => '') || await page.textContent('.gc-tip-title').catch(() => '')
      if (t && t.includes('发布')) { publishTitle = t; break }
      await clickNext(page); await page.waitForTimeout(600)
    }
    console.log('⑤ 发布条件节:', publishTitle)

    // 回到总体流程走完，验证完成提示
    await page.click('.gc-chapter-bar'); await page.waitForTimeout(600)
    await page.click('.gc-picker-item:has-text("总体流程")'); await page.waitForTimeout(800)
    for (let i = 0; i < 12; i++) {
      const done = await page.locator('.gc-btn--primary:has-text("完成本章"):visible').count()
      if (done) { await page.locator('.gc-btn--primary:has-text("完成本章"):visible').first().click(); break }
      await clickNext(page); await page.waitForTimeout(600)
    }
    await page.waitForTimeout(1000)
    console.log('⑥ 完成提示:', await page.isVisible('.guide-completion-tip'), '|', ((await page.textContent('.guide-completion-tip').catch(() => '')) || '').replace(/\s+/g, ' ').trim())
    await page.screenshot({ path: 'shots/guide-center-tip.png' })
  } finally {
    await browser.close()
  }
})().catch(e => { console.error(e); process.exit(1) })
