/* eslint-disable no-console */
// 验证画布点击本体关系后，右侧详情“关系说明”区块提供“编辑关系”入口：
// 1) 点击关系图谱中的边 → 打开资源详情面板；2) 面板“关系说明”区块出现“编辑关系”按钮；
// 3) 点击按钮 → 打开编辑关系弹框并回填该关系的英文名。
const { chromium } = require('playwright')

const baseUrl = process.env.UI_BASE_URL || 'http://127.0.0.1:18182'
const projectId = process.env.PROJECT_ID || '6'

;(async () => {
  const browser = await chromium.launch({ headless: true, args: ['--disable-gpu', '--no-sandbox'] })
  const page = await browser.newPage({ viewport: { width: 1720, height: 1000 } })
  const pageErrors = []
  page.on('pageerror', err => pageErrors.push(err.message))
  try {
    await page.goto(`${baseUrl}/`, { waitUntil: 'domcontentloaded', timeout: 30000 })
    const token = await page.evaluate(async () => {
      const fd = new URLSearchParams()
      fd.append('username', 'admin'); fd.append('password', 'admin123')
      const res = await fetch('/api/v1/auth/login', { method: 'POST', headers: { 'Content-Type': 'application/x-www-form-urlencoded' }, body: fd.toString() })
      const data = await res.json()
      const user = data.user || {}
      localStorage.setItem('accessToken', data.access_token)
      localStorage.setItem('refreshToken', data.refresh_token || '')
      localStorage.setItem('userInfo', JSON.stringify({ id: user.id, username: user.username, name: user.full_name || user.username, full_name: user.full_name || user.username, email: user.email, status: user.status || 'active', must_change_password: user.must_change_password ?? false, token_version: user.token_version ?? 1, is_superuser: user.is_superuser ?? false }))
      return data.access_token
    })
    await page.goto(`${baseUrl}/project/${projectId}/workbench?view=ontology`, { waitUntil: 'domcontentloaded', timeout: 30000 })
    await page.waitForTimeout(5000)

    // 从接口读取当前项目最新本体与结构图谱（类 + 关系）
    const graphInfo = await page.evaluate(async ({ projectId, token }) => {
      const auth = { Authorization: `Bearer ${token}` }
      const modelsPayload = await (await fetch(`/api/v1/ontology/?project_id=${projectId}`, { headers: auth })).json()
      const models = modelsPayload.data || modelsPayload.items || modelsPayload.models || modelsPayload || []
      const list = Array.isArray(models) ? models : []
      const latest = [...list].filter(Boolean).sort((a, b) => {
        const ta = Date.parse(a.updated_at || a.created_at || '') || 0
        const tb = Date.parse(b.updated_at || b.created_at || '') || 0
        return tb - ta
      })[0]
      if (!latest) return { ok: false, reason: 'no ontology models' }
      const modelId = latest.id || latest.ontology_id
      const graphPayload = await (await fetch(`/api/v1/ontology/${modelId}/structured/graph?project_id=${projectId}`, { headers: auth })).json()
      const graph = graphPayload.data || graphPayload || {}
      return {
        ok: true,
        modelId,
        classes: Array.isArray(graph.classes) ? graph.classes : [],
        relationships: Array.isArray(graph.relationships) ? graph.relationships : [],
      }
    }, { projectId, token })
    console.log('graph info:', JSON.stringify({ modelId: graphInfo.modelId, classes: graphInfo.classes?.length, relations: graphInfo.relationships?.length }))
    if (!graphInfo.ok || !graphInfo.relationships?.length) {
      console.log('RESULT: NO_RELATIONS_TO_VERIFY')
      await browser.close()
      return
    }

    // 等待关系画布加载出连接手柄
    const handleLocator = page.locator('.relation-connection-handle')
    await handleLocator.first().waitFor({ timeout: 20000 }).catch(() => null)
    if (!(await handleLocator.count())) {
      // 兜底：先切到“本体模型”栏再等一次
      const rail = page.locator('[class*="workbench-rail"], [class*="navigation"] button, .workbench-left-nav button', { hasText: '本体模型' }).first()
      try { await rail.click({ timeout: 8000 }) } catch {}
      await page.waitForTimeout(4000)
      await handleLocator.first().waitFor({ timeout: 20000 }).catch(() => null)
    }
    await page.waitForTimeout(1500)
    const handles = await handleLocator.evaluateAll(els => els.map(el => ({
      label: (el.getAttribute('aria-label') || '').replace(/^从 /, '').replace(/ 拖出关系线$/, ''),
      x: parseFloat(el.style.left) || 0,
      y: parseFloat(el.style.top) || 0,
    })))
    console.log('handles:', handles.length, handles.slice(0, 8).map(h => `${h.label}@${h.x},${h.y}`).join(' | '))
    if (handles.length < 2) {
      console.log('RESULT: NO_HANDLES_FOUND')
      await browser.close()
      return
    }

    // 类名 → 手柄定位（手柄标签为中文别名，必要时退回类名）
    const aliasMap = {}
    for (const cls of graphInfo.classes) {
      const key = cls.class_name || cls.name
      aliasMap[key] = cls.class_alias || cls.alias || cls.nickname || cls.label || key
    }
    const findHandle = (className) => {
      const alias = aliasMap[className] || className
      return handles.find(h => h.label === alias)
        || handles.find(h => h.label === className)
        || handles.find(h => h.label === alias || (alias && h.label === String(alias)))
        || null
    }

    const candidates = graphInfo.relationships
      .map(rel => ({ rel, from: findHandle(rel.from_class || rel.source_class), to: findHandle(rel.to_class || rel.target_class) }))
      .filter(item => item.from && item.to)
    console.log('clickable relation candidates:', candidates.length)
    if (!candidates.length) {
      console.log('RESULT: NO_HANDLE_MATCHED_RELATIONS')
      await browser.close()
      return
    }

    const wrap = page.locator('.workbench-relation-graph-wrap').first()
    const wrapBox = await wrap.boundingBox()
    if (!wrapBox) {
      console.log('RESULT: GRAPH_WRAP_NOT_FOUND')
      await browser.close()
      return
    }

    // 边起点 = 源节点右缘（手柄 x - 间隙4 - 手柄半宽6.5），终点 = 目标节点左缘。
    // 目标节点宽度未知（44~80px），对宽度与标签下偏做小范围扫描。
    let opened = false
    let openedRel = null
    for (const { rel, from, to } of candidates) {
      if (opened) break
      for (const yOffset of [0, -12]) {
        if (opened) break
        for (const targetWidth of [44, 56, 68, 80]) {
          if (opened) break
          const sx = from.x - 10.5
          const tx = to.x - 10.5 - targetWidth
          const mx = sx + (tx - sx) * 0.5
          const my = from.y + (to.y - from.y) * 0.5 + yOffset
          const pageX = wrapBox.x + mx
          const pageY = wrapBox.y + my
          if (pageX < wrapBox.x || pageY < wrapBox.y || pageX > wrapBox.x + wrapBox.width || pageY > wrapBox.y + wrapBox.height) continue
          await page.mouse.click(pageX, pageY)
          await page.waitForTimeout(700)
          const panel = page.locator('.resource-detail-panel')
          if (await panel.count()) {
            const text = await panel.textContent().catch(() => '')
            if (text.includes('关系说明')) {
              opened = true
              openedRel = rel
              console.log(`edge clicked: ${rel.from_class} -> ${rel.to_class} at (${Math.round(pageX)}, ${Math.round(pageY)})`)
              break
            }
          }
        }
      }
    }

    if (!opened) {
      console.log('RESULT: RELATION_DRAWER_NOT_OPENED')
      console.log('pageErrors:', pageErrors.slice(0, 3))
      await browser.close()
      return
    }

    // 检查“关系说明”区块内的“编辑关系”按钮
    const section = page.locator('.inspector-section', { hasText: '关系说明' }).first()
    const editButton = section.locator('button.inspector-action-btn', { hasText: '编辑关系' }).first()
    const buttonCount = await editButton.count()
    console.log('edit relation button in 关系说明 section:', buttonCount > 0)
    if (!buttonCount) {
      console.log('RESULT: EDIT_BUTTON_MISSING')
      await browser.close()
      return
    }

    await editButton.click({ timeout: 5000 })
    await page.waitForTimeout(1200)
    const modal = page.locator('.ant-modal-wrap:visible .relation-form').first()
    const modalCount = await modal.count()
    console.log('relation modal opened in edit mode:', modalCount > 0)
    if (!modalCount) {
      console.log('RESULT: EDIT_MODAL_NOT_OPENED')
      await browser.close()
      return
    }
    const edgeName = await page.locator('.relation-form input[placeholder="如: belongsTo"]').first().inputValue().catch(() => '')
    const edgeAlias = await page.locator('.relation-form input[placeholder="如: 归属于、拥有、命中"]').first().inputValue().catch(() => '')
    const expectedName = openedRel?.edge_name || openedRel?.name || ''
    console.log('modal edge_name:', JSON.stringify(edgeName), '| expected:', JSON.stringify(expectedName), '| edge_alias:', JSON.stringify(edgeAlias))

    const ok = buttonCount > 0 && modalCount > 0 && Boolean(edgeName)
    console.log(ok ? 'RESULT: RELATION_EDIT_ENTRY_OK' : 'RESULT: RELATION_EDIT_ENTRY_BROKEN')
    console.log(pageErrors.length ? `pageErrors: ${pageErrors.join(' | ')}` : 'no page errors')
  } catch (err) {
    console.log(`RESULT: SCRIPT_ERROR ${err.message}`)
    console.log(pageErrors.length ? `pageErrors: ${pageErrors.join(' | ')}` : 'no page errors')
  } finally {
    await browser.close()
  }
})()
