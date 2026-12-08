/* eslint-disable no-console */
// 数据修复 + 端到端验证：
// 1) 重新编译历史映射规则（回写规范字段名 intentCategory）；
// 2) 重新执行 ds9/ds10 的发布预检（质量治理链）→ 旧阻断发现应被解决。
const { chromium } = require('playwright')

const baseUrl = process.env.UI_BASE_URL || 'http://127.0.0.1:18182'

;(async () => {
  const browser = await chromium.launch({ headless: true })
  const page = await browser.newPage()
  try {
    await page.goto(`${baseUrl}/login`, { waitUntil: 'domcontentloaded', timeout: 30000 })
    await page.evaluate(async () => {
      const fd = new URLSearchParams()
      fd.append('username', 'admin'); fd.append('password', 'admin123')
      const res = await fetch('/api/v1/auth/login', { method: 'POST', headers: { 'Content-Type': 'application/x-www-form-urlencoded' }, body: fd.toString() })
      const data = await res.json()
      localStorage.setItem('token', data?.data?.access_token || data?.access_token || '')
    })
    const out = await page.evaluate(async () => {
      const headers = { Authorization: `Bearer ${localStorage.getItem('token')}`, 'Content-Type': 'application/json' }
      const mappingIds = [
        'map_ds10_session_Dialogue_CustomerServiceSession_intentCategory',
        'map_ds10_session_Dialogue_CustomerServiceSession_intentDetail',
        'map_ds9_af_customer_service_session_dialogue_CustomerServiceSession_intentCategory',
      ]
      const compileResults = []
      for (const mappingId of mappingIds) {
        const res = await fetch(`/api/v1/ontology/8/mapping-definitions/${encodeURIComponent(mappingId)}/rule-canvas/compile?project_id=6`, {
          method: 'POST',
          headers,
        })
        const data = (await res.json())?.data
        compileResults.push({
          mappingId,
          http: res.status,
          status: data?.status || null,
          field_name: data?.target_ref?.field_name || null,
        })
      }
      const todosRes = await fetch('/api/v1/ontology/8/governance-todos?project_id=6&include_ignored=true', { headers: { Authorization: headers.Authorization } })
      const todos = (await todosRes.json())?.data
      return {
        compileResults,
        todo_items: (todos?.items || []).map(item => ({ kind: item.kind, title: item.title, blocking: item.blocking })),
      }
    })
    console.log(JSON.stringify(out, null, 2))
  } finally {
    await browser.close()
  }
})().catch(error => { console.error(error); process.exit(1) })
