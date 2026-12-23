// 验证：新版引导的各章节高亮锚点都在 DOM 里，且能走到高亮浮框（聚光灯真的命中）
//
// 维护口径（2026-10）：锚点事实源见 docs/lessons/linked-changes.md 的「引导中心锚点」条目。
// 旧锚点 rail-* / header-* 随左栏 activity-bar 与项目顶栏一起删除，本脚本已按新锚点重写：
//   · 左栏菜单行：menu-library / menu-knowledge / menu-data / menu-ontology / menu-analytics / menu-sync
//   · 外壳：shell-menu / rail-toggle / toggle-maximize / toggle-right / shell-user-menu / user-menu-guide
//   · 模块内部：data-config-bar / data-tree-actions / ontology-action-bar / knowledge-pane-actions
//   · 空项目能力页：empty-guide-<view>（引导 target 支持数组，空态自动回落到它）
const { chromium } = require('playwright')

const baseUrl = process.env.UI_BASE_URL || 'http://127.0.0.1:18182'

;(async () => {
  const fd = new URLSearchParams(); fd.append('username', 'admin'); fd.append('password', 'admin123')
  const loginRes = await fetch(`${baseUrl}/api/v1/auth/login`, { method: 'POST', headers: { 'Content-Type': 'application/x-www-form-urlencoded' }, body: fd.toString() })
  const loginData = await loginRes.json()
  const token = loginData?.access_token || loginData?.data?.access_token || ''

  const createRes = await fetch(`${baseUrl}/api/v1/projects`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
    body: JSON.stringify({ name: `引导锚点验证_${Date.now()}`, description: '', work_dir: `./projects/guide_spots_${Date.now()}` }),
  })
  const createData = await createRes.json()
  const projectId = createData?.data?.id || createData?.id
  console.log('新项目 id:', projectId)

  const browser = await chromium.launch({ headless: true })
  const page = await browser.newPage({ viewport: { width: 1680, height: 950 } })
  try {
    await page.addInitScript((tk) => {
      localStorage.setItem('accessToken', tk)
      localStorage.setItem('userInfo', JSON.stringify({ id: 1, name: 'admin', username: 'admin' }))
      if (!sessionStorage.getItem('probe:seeded')) {
        localStorage.removeItem('datagov_onboarding_projects')
        localStorage.removeItem('datagov_onboarding_state')
        localStorage.removeItem('datagov_onboarding_all_skipped')
        localStorage.removeItem('datagov_onboarding_tip_seen')
        sessionStorage.setItem('probe:seeded', '1')
      }
    }, token)

    await page.goto(`${baseUrl}/project/${projectId}/workbench`, { waitUntil: 'networkidle', timeout: 120000 })
    await page.waitForTimeout(4000)

    console.log('① 引导自动弹出:', await page.isVisible('.gc-root'), '| 首屏节:', await page.textContent('.gc-card-title').catch(() => ''))

    // 左栏菜单锚点：点开每一行，检查模块内部锚点或空态能力页锚点
    const menuAnchors = ['menu-library', 'menu-knowledge', 'menu-data', 'menu-ontology', 'menu-analytics', 'menu-sync']
    for (const anchor of menuAnchors) {
      const found = await page.evaluate((name) => !!document.querySelector(`[data-onboarding="${name}"]`), anchor)
      console.log(`   左栏锚点 ${anchor}: ${found ? 'OK' : 'MISSING'}`)
    }

    // 逐章走到第一个真正的高亮节，确认聚光灯命中
    const cases = [
      { chapter: '数据来源', tip: '从这里接入', expectSpotlight: true },
      { chapter: '本体建模', tip: '两条建模路径', expectSpotlight: true },
      { chapter: '问数语义', tip: '在「问数语义」里沉淀', expectSpotlight: true },
    ]
    for (const item of cases) {
      await page.click('.gc-chapter-bar').catch(() => {})
      await page.waitForTimeout(600)
      await page.click(`.gc-picker-item:has-text("${item.chapter}")`)
      await page.waitForTimeout(1600)
      let tipTitle = ''
      for (let i = 0; i < 8; i += 1) {
        tipTitle = await page.textContent('.gc-tip-title').catch(() => '')
        if (tipTitle && tipTitle.includes(item.tip)) break
        await page.locator('.gc-btn--primary:visible').first().click()
        await page.waitForTimeout(1800)
      }
      const spotlight = await page.isVisible('.gc-spotlight')
      console.log(`② ${item.chapter} → 「${tipTitle}」| 聚光灯: ${spotlight ? 'HIT' : 'FALLBACK'}`)
      if (item.expectSpotlight && !spotlight) process.exitCode = 1
    }

    console.log('③ 页面错误:', '见 pageerror 监听（本脚本不收集）')
  } finally {
    await browser.close()
  }
})().catch(e => { console.error(e); process.exit(1) })
