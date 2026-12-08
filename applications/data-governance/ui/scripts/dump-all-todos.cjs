/* eslint-disable no-console */
// 批量导出多个项目的本体治理待办，用于检查问题清单、文案可读性与处理动作可用性。
const { chromium } = require('playwright')

const baseUrl = process.env.UI_BASE_URL || 'http://127.0.0.1:18182'
const projectIds = (process.env.PROJECT_IDS || '8,9,10,11,12,13,14').split(',').map(s => Number(s.trim())).filter(Boolean)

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
    const out = await page.evaluate(async (ids) => {
      const headers = { Authorization: `Bearer ${localStorage.getItem('token')}` }
      const results = []
      for (const pid of ids) {
        const ontList = await fetch(`/api/v1/ontology/?project_id=${pid}`, { headers }).then(r => r.json()).catch(err => ({ error: String(err) }))
        const onts = ontList?.data?.items || ontList?.data || []
        const ont = onts.find(item => String(item.id || '')) || onts[0]
        if (!ont) {
          results.push({ project_id: pid, error: 'no-ontology', payload: ontList?.error || ontList })
          continue
        }
        const todos = await fetch(`/api/v1/ontology/${ont.id}/governance-todos?project_id=${pid}&include_ignored=true`, { headers }).then(r => r.json()).catch(err => ({ error: String(err) }))
        results.push({
          project_id: pid,
          ontology: { id: ont.id, name: ont.name },
          counts: todos?.data?.counts,
          blocking_count: todos?.data?.blocking_count,
          ignored_count: todos?.data?.ignored_count,
          items: (todos?.data?.items || []).map(item => ({
            kind: item.kind,
            group: item.group,
            category: item.category,
            blocking: item.blocking,
            ignored: item.ignored,
            severity: item.severity,
            issue_kind: item.issue_kind,
            source: item.source,
            title: item.title,
            detail: item.detail,
            suggestion: item.suggestion,
            target_text: item.target_text,
            targets: item.targets,
            actions: item.actions,
            locator: item.locator,
          })),
          error: todos?.error,
        })
      }
      return results
    }, projectIds)
    console.log(JSON.stringify(out, null, 2))
  } finally {
    await browser.close()
  }
})().catch(error => { console.error(error); process.exit(1) })
