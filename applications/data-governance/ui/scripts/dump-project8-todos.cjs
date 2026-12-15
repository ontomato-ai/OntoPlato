/* eslint-disable no-console */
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
      const ontList = await fetch('/api/v1/ontology/?project_id=8', { headers }).then(r => r.json()).catch(err => ({ error: String(err) }))
      if (ontList.error) return { ontListError: ontList.error }
      const onts = ontList?.data?.items || ontList?.data || []
      const ont = onts.find(item => String(item.id || '')) || onts[0]
      if (!ont) return { noOntology: true, payload: ontList }
      const todos = await fetch(`/api/v1/ontology/${ont.id}/governance-todos?project_id=8&include_ignored=true`, { headers }).then(r => r.json()).catch(err => ({ error: String(err) }))
      if (todos.error) return { todosError: todos.error }
      return {
        ontology: { id: ont.id, name: ont.name },
        items: (todos?.data?.items || []).map(item => ({
          kind: item.kind,
          issue_kind: item.issue_kind,
          group: item.group,
          blocking: item.blocking,
          title: item.title,
          detail: item.detail,
          suggestion: item.suggestion,
          target_text: item.target_text,
          table_label: item.table_label,
          field_label: item.field_label,
          locator: item.locator,
        })),
      }
    })
    console.log(JSON.stringify(out, null, 2))
  } finally {
    await browser.close()
  }
})().catch(error => { console.error(error); process.exit(1) })
