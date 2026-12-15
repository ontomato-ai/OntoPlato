/* eslint-disable no-console */
// 验证本体属性三件事：
// 1) 对象树中主键（身份规则）属性排在第一位；
// 2) 属性详情浮框展示：字段映射明细（来源字段/直接·合并·拆分/规则）、约束与生成、身份规则信息；
// 3) 左侧树「编辑」与右侧对象浮框属性行「编辑」打开同一个编辑抽屉。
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

    // 读取结构图谱：选一个带身份属性的对象
    const graphInfo = await page.evaluate(async ({ projectId, token }) => {
      const auth = { Authorization: `Bearer ${token}` }
      const modelsPayload = await (await fetch(`/api/v1/ontology/?project_id=${projectId}`, { headers: auth })).json()
      const models = modelsPayload.data || []
      const list = Array.isArray(models) ? models : []
      const latest = [...list].filter(Boolean).sort((a, b) => {
        const ta = Date.parse(a.updated_at || a.created_at || '') || 0
        const tb = Date.parse(b.updated_at || b.created_at || '') || 0
        return tb - ta
      })[0]
      if (!latest) return { ok: false }
      const modelId = latest.id || latest.ontology_id
      const graphPayload = await (await fetch(`/api/v1/ontology/${modelId}/structured/graph?project_id=${projectId}`, { headers: auth })).json()
      const graph = graphPayload.data || graphPayload || {}
      const classes = Array.isArray(graph.classes) ? graph.classes : []
      const pick = classes.find(cls => (cls.attributes || []).some(attr => attr.is_primary_key || attr.primary_key))
        || classes.find(cls => (cls.attributes || []).length)
      if (!pick) return { ok: false }
      const attrs = pick.attributes || []
      const identity = attrs.find(attr => attr.is_primary_key || attr.primary_key) || attrs[0]
      return {
        ok: true,
        className: pick.class_name,
        classAlias: pick.class_alias || pick.name_zh || pick.class_name,
        attrCount: attrs.length,
        firstIsIdentity: Boolean((attrs[0] || {}).is_primary_key || (attrs[0] || {}).primary_key),
        identityAlias: identity.alias || identity.name_zh || identity.name,
        identityName: identity.name || identity.attr_key,
      }
    }, { projectId, token })
    console.log('graph info:', JSON.stringify(graphInfo))
    if (!graphInfo.ok || !graphInfo.identityAlias) {
      console.log('RESULT: NO_ATTRIBUTES_TO_VERIFY')
      await browser.close()
      return
    }

    // 切到本体模型栏
    const rail = page.locator('[class*="workbench-rail"], [class*="navigation"] button, .workbench-left-nav button', { hasText: '本体模型' }).first()
    try { await rail.click({ timeout: 8000 }) } catch {}
    await page.locator('.relation-connection-handle').first().waitFor({ timeout: 25000 }).catch(() => null)
    await page.waitForTimeout(1200)

    // ---- 1) 树中主键排第一（只展开，不切换视图）----
    const attributeRowLocator = page.locator('.tree-node-title--ontology-attribute').first()
    for (let attempt = 0; attempt < 8 && !(await attributeRowLocator.count()); attempt += 1) {
      const switchers = page.locator('.resource-tree .ant-tree-switcher:not(.ant-tree-switcher-noop)')
      const count = await switchers.count()
      if (!count) break
      for (let i = 0; i < Math.min(count, 10); i += 1) {
        if (await attributeRowLocator.count()) break
        await switchers.nth(i).click({ timeout: 2000 }).catch(() => null)
        await page.waitForTimeout(500)
      }
    }
    const firstAttributeName = await attributeRowLocator.count()
      ? ((await attributeRowLocator.locator('.tree-node-name').first().textContent().catch(() => '')) || '').trim()
      : ''
    const treeFirstIsIdentity = firstAttributeName === graphInfo.identityAlias
    console.log('tree first attribute:', JSON.stringify(firstAttributeName), '| expected identity:', JSON.stringify(graphInfo.identityAlias), '| match:', treeFirstIsIdentity)
    console.log('api first attribute is identity:', graphInfo.firstIsIdentity)

    // ---- 2) 属性详情浮框内容（点属性标题打开详情，规则节点面板遮挡时先关闭）----
    let panelOk = false
    if (await attributeRowLocator.count()) {
      await attributeRowLocator.locator('.tree-node-name').first().click({ timeout: 6000 }).catch(() => null)
      await page.waitForTimeout(2200)
      const closeRuleNode = page.locator('[aria-label="关闭规则节点配置"]').first()
      if (await closeRuleNode.count()) {
        await closeRuleNode.click({ timeout: 3000 }).catch(() => null)
        await page.waitForTimeout(1500)
      }
      const panel = page.locator('.resource-detail-panel').first()
      const panelText = await panel.textContent().catch(() => '')
      const hasDefinition = panelText.includes('属性定义')
      const hasConstraints = panelText.includes('约束与生成')
      const hasMappingDetail = panelText.includes('字段映射明细')
      const hasGeneration = panelText.includes('样例生成')
      const hasIdentity = panelText.includes('身份规则')
      console.log(`attribute panel: 属性定义=${hasDefinition} 约束与生成=${hasConstraints} 字段映射明细=${hasMappingDetail} 样例生成=${hasGeneration} 身份规则=${hasIdentity}`)
      console.log('panel text head:', (panelText || '').replace(/\s+/g, ' ').slice(0, 220))
      panelOk = hasDefinition && hasConstraints && hasMappingDetail && hasGeneration && hasIdentity
    }

    // ---- 3a) 画布点对象 → 对象浮框属性行「编辑」→ 编辑抽屉 ----
    // 属性详情检查会把画布切到规则视图，先重载回到关系画布
    await page.reload({ waitUntil: 'domcontentloaded' })
    await page.waitForTimeout(5000)
    const rail2 = page.locator('[class*="workbench-rail"], [class*="navigation"] button, .workbench-left-nav button', { hasText: '本体模型' }).first()
    try { await rail2.click({ timeout: 8000 }) } catch {}
    await page.locator('.relation-connection-handle').first().waitFor({ timeout: 25000 }).catch(() => null)
    for (let attempt = 0; attempt < 6 && !(await page.locator('.tree-node-title--ontology-attribute').count()); attempt += 1) {
      const switchers = page.locator('.resource-tree .ant-tree-switcher:not(.ant-tree-switcher-noop)')
      const count = await switchers.count()
      if (!count) break
      for (let i = 0; i < Math.min(count, 10); i += 1) {
        if (await page.locator('.tree-node-title--ontology-attribute').count()) break
        await switchers.nth(i).click({ timeout: 2000 }).catch(() => null)
        await page.waitForTimeout(500)
      }
    }
    let objectRowEditOpensDrawer = false
    const canvasWrap = page.locator('.workbench-relation-graph-wrap').first()
    const wrapBox = await canvasWrap.boundingBox().catch(() => null)
    const handles = await page.locator('.relation-connection-handle').evaluateAll(els => els.map(el => ({
      x: parseFloat(el.style.left) || 0,
      y: parseFloat(el.style.top) || 0,
    })))
    if (wrapBox && handles.length) {
      let objectOpened = false
      for (const handle of handles.slice(0, 4)) {
        if (objectOpened) break
        for (const offsetX of [38, 32, 42]) {
          if (objectOpened) break
          await page.mouse.click(wrapBox.x + handle.x - offsetX, wrapBox.y + handle.y)
          await page.waitForTimeout(700)
          const panel = page.locator('.resource-detail-panel')
          if (await panel.count()) {
            const text = await panel.textContent().catch(() => '')
            if (text.includes('对象定义')) {
              objectOpened = true
              break
            }
          }
        }
      }
      if (objectOpened) {
        const rowEdit = page.locator('.resource-detail-panel .attribute-list-row .attribute-list-actions button').nth(1)
        if (await rowEdit.count()) {
          await rowEdit.click({ timeout: 3000 }).catch(() => null)
          await page.waitForTimeout(1000)
          const editor = page.locator('.workbench-attribute-edit-modal .ant-modal').first()
          objectRowEditOpensDrawer = await editor.count() > 0
          console.log('object panel attribute 编辑 -> centered attribute edit modal:', objectRowEditOpensDrawer)
          const closeBtn = page.locator('.workbench-attribute-edit-modal .ant-modal button', { hasText: '取消' }).first()
          try { await closeBtn.click({ timeout: 2000 }) } catch {}
          await page.locator('.workbench-attribute-edit-modal').waitFor({ state: 'hidden', timeout: 6000 }).catch(() => null)
          await page.waitForTimeout(500)
        } else {
          console.log('object panel has no attribute row 编辑 button (skipped)')
        }
      } else {
        console.log('object panel not opened via canvas click')
      }
    }

    // ---- 3b) 树属性行「编辑」→ 同一个居中编辑弹框 ----
    let treeEditOpensDrawer = false
    const attributeRows = page.locator('.tree-node-title--ontology-attribute')
    if (await attributeRows.count()) {
      const row = attributeRows.first()
      await row.hover({ timeout: 3000 }).catch(() => null)
      const editBtn = row.locator('button[aria-label="编辑"]').first()
      if (await editBtn.count()) {
        await editBtn.click({ timeout: 3000 }).catch(() => null)
        await page.waitForTimeout(1000)
        const editor = page.locator('.workbench-attribute-edit-modal .ant-modal').first()
        treeEditOpensDrawer = await editor.count() > 0
        console.log('tree attribute 编辑 -> centered attribute edit modal:', treeEditOpensDrawer)
        const modalTitle = await page.locator('.workbench-attribute-edit-modal .ant-modal-title').textContent().catch(() => '')
        console.log('modal title:', (modalTitle || '').replace(/\s+/g, ' ').trim().slice(0, 60))
        const hasContractTab = await page.locator('.workbench-attribute-edit-modal .ant-tabs-tab', { hasText: '约束与生成' }).count() > 0
        console.log('约束与生成 tab present:', hasContractTab)
      }
    }

    const ok = graphInfo.firstIsIdentity && treeFirstIsIdentity && panelOk && treeEditOpensDrawer && objectRowEditOpensDrawer
    console.log(ok ? 'RESULT: ATTRIBUTE_DETAIL_OK' : 'RESULT: ATTRIBUTE_DETAIL_CHECK_FAILED')
    console.log(pageErrors.length ? `pageErrors: ${pageErrors.join(' | ')}` : 'no page errors')
  } catch (err) {
    console.log(`RESULT: SCRIPT_ERROR ${err.message}`)
    console.log(pageErrors.length ? `pageErrors: ${pageErrors.join(' | ')}` : 'no page errors')
  } finally {
    await browser.close()
  }
})()
