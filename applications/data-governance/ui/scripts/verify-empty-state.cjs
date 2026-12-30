// 验证工作台空状态文案与按钮：新项目（无数据来源/知识/本体）下检查各视图占位。
const { chromium } = require('playwright')

const baseUrl = process.env.UI_BASE_URL || 'http://127.0.0.1:18182'

;(async () => {
  const fd = new URLSearchParams(); fd.append('username', 'admin'); fd.append('password', 'admin123')
  const loginRes = await fetch(`${baseUrl}/api/v1/auth/login`, { method: 'POST', headers: { 'Content-Type': 'application/x-www-form-urlencoded' }, body: fd.toString() })
  const loginData = await loginRes.json()
  const token = loginData?.access_token || loginData?.data?.access_token || ''

  // 创建一个空白项目
  const createRes = await fetch(`${baseUrl}/api/v1/projects`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
    body: JSON.stringify({ name: `空状态验证_${Date.now()}`, description: '', work_dir: `./projects/empty_${Date.now()}` }),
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
      localStorage.setItem('datagov_onboarding_all_skipped', '1')
      localStorage.setItem('datagov_onboarding_projects', JSON.stringify({}))
    }, token)

    await page.goto(`${baseUrl}/project/${projectId}/workbench?view=ontology`, { waitUntil: 'networkidle', timeout: 60000 })
    await page.waitForTimeout(3000)

    const grab = async () => page.evaluate(() => {
      const card = document.querySelector('.empty-guide-card')
      if (!card) return null
      return {
        kicker: card.querySelector('.empty-guide-kicker')?.textContent?.trim(),
        title: card.querySelector('h3')?.textContent?.trim(),
        desc: card.querySelector('p')?.textContent?.trim(),
        actions: [...card.querySelectorAll('.empty-guide-flow + * button, .workbench-empty-actions button, [class*="action"] button')].map(b => b.textContent.trim()).filter(Boolean),
        stepButtons: [...card.querySelectorAll('.empty-guide-step strong')].map(s => s.textContent.trim()),
      }
    })

    // 默认视图（知识素材）
    console.log('① 知识素材空状态:', JSON.stringify(await grab(), null, 2))

    // 切到数据来源视图：点击左侧导航「数据来源」
    await page.click('[data-onboarding="rail-data"]')
    await page.waitForTimeout(1500)
    console.log('② 数据来源空状态:', JSON.stringify(await grab(), null, 2))

    // 切到本体模型视图
    await page.click('[data-onboarding="rail-ontology"]')
    await page.waitForTimeout(1500)
    console.log('③ 本体模型空状态:', JSON.stringify(await grab(), null, 2))
  } finally {
    await browser.close()
  }
})().catch(e => { console.error(e); process.exit(1) })
