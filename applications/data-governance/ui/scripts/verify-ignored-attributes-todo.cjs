/* 验证：明确标记忽略的 outbox 属性不再被报“尚未关联来源字段” */
const { chromium } = require('playwright')

const BASE_URL = process.env.UI_BASE_URL || 'http://127.0.0.1:18182'
const PROJECT_ID = Number(process.env.PROJECT_ID || 6)
const ONTOLOGY_ID = Number(process.env.ONTOLOGY_ID || 8)

async function main() {
  const browser = await chromium.launch({ headless: true })
  const page = await browser.newPage()
  try {
    await page.goto(`${BASE_URL}/login`, { waitUntil: 'domcontentloaded', timeout: 30000 })
    const auth = await page.evaluate(async () => {
      const fd = new URLSearchParams()
      fd.append('username', 'admin'); fd.append('password', 'admin123')
      const res = await fetch('/api/v1/auth/login', { method: 'POST', headers: { 'Content-Type': 'application/x-www-form-urlencoded' }, body: fd.toString() })
      const data = await res.json()
      const user = data?.data?.user || data?.user || data?.data || {}
      const token = data?.data?.access_token || data?.access_token || user.token || ''
      localStorage.setItem('token', token)
      localStorage.setItem('userInfo', JSON.stringify({ id: user.id, username: user.username, name: user.full_name || user.username, full_name: user.full_name || user.username, email: user.email, status: user.status || 'active', must_change_password: user.must_change_password ?? false, token_version: user.token_version ?? 1, is_superuser: user.is_superuser ?? false }))
      return token
    })
    if (!auth) throw new Error('登录失败：未取得 token')

    const payload = await page.evaluate(async ({ ontologyId, projectId }) => {
      const headers = { Authorization: `Bearer ${localStorage.getItem('token')}` }
      const res = await fetch(`/api/v1/ontology/${ontologyId}/workbench-quality?project_id=${projectId}`, { headers })
      return { status: res.status, body: await res.json() }
    }, { ontologyId: ONTOLOGY_ID, projectId: PROJECT_ID })

    if (payload.status !== 200) {
      console.log(`FAIL: API 状态 ${payload.status}`)
      process.exit(1)
    }
    const body = payload.body?.data || payload.body || {}
    const mappingQuality = body.mapping_quality || body.mappingQuality || {}
    const issues = body.quality_issues || body.qualityIssues || []
    const missingIssues = issues.filter(item => (
      item.issue_kind === 'attribute_mapping_missing'
      || /attribute_mapping_missing/.test(item.kind || item.issue_kind || '')
    ))
    const outboxHits = issues.filter(item => {
      const text = JSON.stringify(item)
      return /outbox|af_outbox/i.test(text) && /mapping|映射|来源/.test(text)
    })
    console.log(`unmapped_attribute_count: ${mappingQuality.unmapped_attribute_count}`)
    console.log(`attribute_mapping_missing 条目: ${missingIssues.length}`)
    console.log(`outbox 相关映射条目: ${outboxHits.length}`)
    if (outboxHits.length) {
      console.log('FAIL: 仍有 outbox 属性被报未关联来源字段')
      console.log(JSON.stringify(outboxHits.slice(0, 5), null, 2))
      process.exit(1)
    }
    console.log('PASS: 明确忽略的 outbox 属性不再出现在“尚未关联来源字段”中')
  } finally {
    await browser.close()
  }
}

main().catch(error => {
  console.error(error)
  process.exit(1)
})
