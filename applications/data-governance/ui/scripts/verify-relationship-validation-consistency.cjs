/* eslint-disable no-console */
// 验证关系校验一致性：
// 1) 待办只保留就绪度实时条目，且逐条携带关系标识与状态；
// 2) 对已通过验证却被误标 stale 的关系重新校验 → validated；
// 3) 对确实缺第二连接侧绑定的关系，返回具体阻断原因。
const { chromium } = require('playwright')

const BASE_URL = process.env.UI_BASE_URL || 'http://127.0.0.1:18182'
const PROJECT_ID = 6
const ONTOLOGY_ID = 8

async function main() {
  const browser = await chromium.launch({ headless: true })
  const page = await browser.newPage()
  try {
    await page.goto(`${BASE_URL}/login`, { waitUntil: 'domcontentloaded', timeout: 30000 })
    await page.evaluate(async () => {
      const fd = new URLSearchParams()
      fd.append('username', 'admin'); fd.append('password', 'admin123')
      const res = await fetch('/api/v1/auth/login', { method: 'POST', headers: { 'Content-Type': 'application/x-www-form-urlencoded' }, body: fd.toString() })
      const data = await res.json()
      localStorage.setItem('token', data?.data?.access_token || data?.access_token || '')
    })

    const result = await page.evaluate(async ({ projectId, ontologyId }) => {
      const headers = { Authorization: `Bearer ${localStorage.getItem('token')}` }
      const todos = async () => {
        const res = await fetch(`/api/v1/ontology/${ontologyId}/governance-todos?project_id=${projectId}&include_ignored=true`, { headers })
        return (await res.json())?.data
      }
      const validateRelation = async key => {
        const res = await fetch(`/api/v1/ontology/${ontologyId}/relations/${encodeURIComponent(key)}/validate?project_id=${projectId}`, {
          method: 'POST',
          headers: { ...headers, 'Content-Type': 'application/json' },
        })
        return { status: res.status, data: (await res.json())?.data }
      }

      const beforeData = await todos()
      const relItems = (beforeData?.items || []).filter(item => String(item.issue_kind || '').includes('relationship'))
      const aggregate = relItems.find(item => item.issue_kind === 'relationship_materialization_not_validated')
      const duplicate = relItems.filter(item => item.issue_kind === 'relationship_materialization_not_validated')

      const outcomes = {}
      for (const key of [
        'service_order_references_order_snapshot',
        'service_order_cites_service_reason',
        'customer_service_handles_customer_service_session',
        'service_item_references_order_item_snapshot',
      ]) {
        const call = await validateRelation(key)
        const firstIssue = Array.isArray(call.data?.issues) ? call.data.issues[0] : null
        outcomes[key] = {
          http: call.status,
          passed: call.data?.passed,
          materialization_status: call.data?.materialization_status,
          first_issue: firstIssue ? { code: firstIssue.code, message: firstIssue.message } : null,
        }
      }

      const afterData = await todos()
      const afterAggregate = (afterData?.items || []).find(item => item.issue_kind === 'relationship_materialization_not_validated')

      return {
        before: {
          total_items: beforeData?.items?.length,
          relationship_items: relItems.map(item => ({ issue_kind: item.issue_kind, targets: item.targets })),
          aggregate_target_details: aggregate?.target_details,
          duplicate_items: duplicate.length,
        },
        outcomes,
        after: {
          total_items: afterData?.items?.length,
          aggregate_title: afterAggregate?.title || null,
          aggregate_target_details: afterAggregate?.target_details || null,
        },
      }
    }, { projectId: PROJECT_ID, ontologyId: ONTOLOGY_ID })

    console.log(JSON.stringify(result, null, 2))
  } finally {
    await browser.close()
  }
}

main().catch(error => {
  console.error(error)
  process.exit(1)
})
