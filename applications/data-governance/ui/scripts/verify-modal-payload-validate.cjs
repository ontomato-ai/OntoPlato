/* eslint-disable no-console */
// 模拟编辑弹框“校验物化规则”的载荷（旧版 form 只带表名、无 datasource_id），
// 验证后端自动绑定后校验通过并回填绑定，待办保持清零。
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
      // 弹框 save payload 形状：refs 不带 datasource_id（模拟数据树未加载/旧数据）
      const modalPayload = {
        from_class: 'CustomerService',
        to_class: 'CustomerServiceSession',
        edge_name: 'attends',
        edge_alias: '接待',
        description: '',
        cardinality: '1:N',
        direction: 'forward',
        materialization_mode: 'source_backed',
        materialization_status: 'blocked',
        semantic_strength: 'strong',
        decision_reason: '',
        evidence_refs: [],
        relationship_rule: {
          version: 'relationship_rule/v2',
          join_condition: 'session.AgentID = customer_service.AgentID',
          from_id_expression: 'CustomerService:{customer_service.AgentID}',
          to_id_expression: 'CustomerServiceSession:{session.SessionID}',
          materialization_driver: { side: 'from', table: 'session', reason: '' },
          join_rows: [{
            from_table: 'session', from_field: 'AgentID', from_datasource_id: null, from_schema_name: '', from_table_ref: '',
            to_table: 'customer_service', to_field: 'AgentID', to_datasource_id: null, to_schema_name: '', to_table_ref: '',
          }],
          null_handling: 'skip',
          orphan_handling: 'report',
        },
        source_field_refs: [
          { table_name: 'session', field_name: 'AgentID', usage: 'relationship_join_from' },
          { table_name: 'customer_service', field_name: 'AgentID', usage: 'relationship_join_to' },
          { table_name: 'session', usage: 'relationship_driver_table' },
        ],
        source_fields: [],
        source_table: null,
        source_scope_hash: null,
        schema_fingerprint: null,
      }
      const res = await fetch('/api/v1/ontology/8/relations/customer_service_handles_customer_service_session/validate?project_id=6', {
        method: 'POST',
        headers,
        body: JSON.stringify(modalPayload),
      })
      const data = (await res.json())?.data
      const todosRes = await fetch('/api/v1/ontology/8/governance-todos?project_id=6&include_ignored=true', { headers: { Authorization: headers.Authorization } })
      const todos = (await todosRes.json())?.data
      return {
        passed: data?.passed,
        materialization_status: data?.materialization_status,
        issues: (data?.issues || []).map(item => `${item.code}:${item.table_name || ''}`),
        relationship_todo_items: (todos?.items || []).filter(item => String(item.issue_kind || '').includes('relationship')).length,
      }
    })
    console.log(JSON.stringify(out, null, 2))
    const pass = out.passed === true && out.relationship_todo_items === 0
    console.log(pass ? 'OVERALL PASS' : 'OVERALL FAIL')
    process.exit(pass ? 0 : 1)
  } finally {
    await browser.close()
  }
})().catch(error => { console.error(error); process.exit(1) })
