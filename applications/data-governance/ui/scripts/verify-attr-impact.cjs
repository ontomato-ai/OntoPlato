// 验证：属性编辑 PUT 响应现在带 invalidated_rule_versions / auto_mapping_count
const baseUrl = process.env.UI_BASE_URL || 'http://127.0.0.1:18182'

;(async () => {
  const fd = new URLSearchParams(); fd.append('username', 'admin'); fd.append('password', 'admin123')
  const loginRes = await fetch(`${baseUrl}/api/v1/auth/login`, { method: 'POST', headers: { 'Content-Type': 'application/x-www-form-urlencoded' }, body: fd.toString() })
  const loginData = await loginRes.json()
  const token = loginData?.access_token || loginData?.data?.access_token || ''
  const headers = { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` }

  // 找项目 92 的本体
  const ontRes = await fetch(`${baseUrl}/api/v1/ontology/?project_id=92`, { headers })
  const ontData = await ontRes.json()
  const onts = ontData?.data?.items || ontData?.data || []
  const ont = onts[0]
  if (!ont) { console.log('无本体'); return }
  const ontologyId = ont.id
  console.log('本体 id:', ontologyId)

  // 找第一个对象
  const classesRes = await fetch(`${baseUrl}/api/v1/ontology/${ontologyId}/classes?project_id=92`, { headers })
  const classesData = await classesRes.json()
  const classes = classesData?.data || classesData || []
  if (!classes.length) { console.log('无对象'); return }
  const cls = classes[0]
  const className = cls.class_name || cls.entity_key || cls.name
  console.log('对象:', className)

  // 找该对象的一个属性
  const detailRes = await fetch(`${baseUrl}/api/v1/ontology/${ontologyId}/classes/${encodeURIComponent(className)}?project_id=92`, { headers })
  const detailData = await detailRes.json()
  const attrs = detailData?.data?.attributes || detailData?.attributes || []
  if (!attrs.length) { console.log('无属性'); return }
  const attr = attrs[0]
  const attrName = attr.attr_key || attr.name_en || attr.name
  console.log('属性:', attrName, '类型:', attr.data_type || attr.type)

  // 只改描述（无真实影响），检查响应字段
  const putRes = await fetch(`${baseUrl}/api/v1/ontology/${ontologyId}/classes/${encodeURIComponent(className)}/attributes/${encodeURIComponent(attrName)}?project_id=92`, {
    method: 'PUT',
    headers,
    body: JSON.stringify({ description: `验证字段透传 ${Date.now()}` }),
  })
  const putData = await putRes.json()
  console.log('PUT status:', putRes.status)
  console.log('响应含 invalidated_rule_versions:', 'invalidated_rule_versions' in putData, '=', putData.invalidated_rule_versions)
  console.log('响应含 auto_mapping_count:', 'auto_mapping_count' in putData, '=', putData.auto_mapping_count)
})().catch(e => { console.error(e); process.exit(1) })
