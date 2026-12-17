/* eslint-disable no-console */
// 验证关系 68 自动绑定修复：重跑校验 → 通过并回填 datasource_id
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
      const headers = { Authorization: `Bearer ${localStorage.getItem('token')}` }
      const validateRes = await fetch('/api/v1/ontology/8/relations/customer_service_handles_customer_service_session/validate?project_id=6', {
        method: 'POST',
        headers: { ...headers, 'Content-Type': 'application/json' },
      })
      const validateData = (await validateRes.json())?.data
      const relRes = await fetch('/api/v1/ontology/8?project_id=6', { headers })
      const model = (await relRes.json())?.data
      const rel = (model?.model?.relationships || model?.relationships || []).find(item => item.relationship_key === 'customer_service_handles_customer_service_session')
      const todosRes = await fetch('/api/v1/ontology/8/governance-todos?project_id=6&include_ignored=true', { headers })
      const todos = (await todosRes.json())?.data
      const relTodos = (todos?.items || []).filter(item => String(item.issue_kind || '').includes('relationship'))
      return {
        validate: {
          passed: validateData?.passed,
          materialization_status: validateData?.materialization_status,
          issues: (validateData?.issues || []).map(item => `${item.code}:${item.table_name || ''}`),
        },
        persisted: {
          materialization_status: rel?.materialization_status,
          source_field_refs: rel?.source_field_refs,
        },
        todo_relationship_items: relTodos.map(item => ({ kind: item.issue_kind, title: item.title })),
      }
    })
    console.log(JSON.stringify(out, null, 2))
  } finally {
    await browser.close()
  }
})().catch(error => { console.error(error); process.exit(1) })
