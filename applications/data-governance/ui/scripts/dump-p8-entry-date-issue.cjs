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
      const res = await fetch('/api/v1/ontology/9/workbench-quality?project_id=8', { headers }).then(r => r.json()).catch(err => ({ error: String(err) }))
      const issues = res?.data?.quality_issues || []
      const entry = issues.filter(i => i.table_name === 'purchase_task' && i.field_name === 'entry_date')
      return entry.map(i => ({
        category: i.category, severity: i.severity, blocking: i.blocking, issue_kind: i.issue_kind,
        title: i.title, detail: i.detail, suggestion: i.suggestion,
      }))
    })
    console.log(JSON.stringify(out, null, 2))
  } finally {
    await browser.close()
  }
})().catch(error => { console.error(error); process.exit(1) })
