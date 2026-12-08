// Reports use the current graph, not the copy that happened to be selected on the canvas.
export function resolveReportObject(node, classes) {
  const key = node.className || node.payload?.class_name || node.payload?.entity_key
  return Array.isArray(classes)
    ? classes.find(row => (row.class_name || row.entity_key) === key)
    : node.payload
}

export const verdictLabels = {review:'治理提示 · 待核对', complete:'治理提示 · 已记录', pass:'满足', fail:'不满足', unknown:'证据不足', na:'不适用'}

export function buildObjectReportRepair(data) {
  const items = data.analysis.findings.map(f => {
    const rule = data.analysis.results.find(r => r.code === f.code)
    return { ...f, status: rule?.status, evidence: rule?.evidence || '' }
  })
  const prompt = [
    `请依据下列对象报告完善「${data.objectLabel}」（${data.objectName}），只修改当前对象有依据的建模内容。`,
    `当前已保存的对象定义：${data.rationale || '尚未填写'}。`,
    ...items.map(f => `[${f.code}] ${f.title}${f.status ? ' · '+verdictLabels[f.status] : ''}\n已有依据：${f.evidence || '见下列检查'}\n尚待核实：${f.gap}\n建议处理：${f.action}`),
    ...(data.issues || []).map(s => `对象治理待办：${s}`),
    '先核对来源表、字段说明和项目业务资料。能证实的内容写回对象定义、属性说明或相应建模配置，再读取已保存内容核对。不要把聊天答复当作保存结果。',
    '逐项反馈：编号、改动位置、保存后的依据；未解决项写明具体缺哪份资料。不要自行打分，不要为了提高分数编造状态值或业务规则。不要发布、同步、删除对象或调整实例身份。',
  ].join('\n\n')
  return {prompt, executionContext:{source:'project_workbench.object_report', module:'ontology_modeling', action:'repair_modeling_report_issue', requested_capability:'repair_ontology_model', project_id:data.projectId, ontology_id:data.ontologyId,
    report_issue:{scope:'entity',entity_key:data.objectName,items}, params:{scope:'entity',entity_key:data.objectName,
      ...(items.some(f=>f.code==='P06') ? {dictionary_guidance:'仅在权威来源确认完整取值范围后，在当前对象 evidence_refs 保留并追加 {evidence_type:attribute_value_dictionary,attribute_key,basis,complete:true,values:[{value,meaning}],conversion}。basis 指明业务字典或字段规范及章节，conversion 写明换码办法或不需要换码的依据。样本不能作为完整字典。'} : {}),
      ...(items.some(f=>f.code==='P02') ? {boundary_comparison_guidance:'仅在业务资料足以支持结论时，保留原有证据，在当前对象 evidence_refs 追加 object_boundary_comparison：{evidence_type, conclusion, objects:[{entity_key, identity_fields, responsibility, lifecycle, basis}]}。basis 引用实际核对的字段或文档章节。不得修改被比较对象或身份规则。缺少资料则列出缺口，不填猜测值。'} : {})}}}
}

export function reportSnapshot(data) {
  return { definition: data.rationale || '', attributes: Object.fromEntries(data.attributes.map(a => [a.key,a.definition || ''])),
    rules: Object.fromEntries(data.analysis.results.map(r => [r.code, {status:r.status, detail:JSON.stringify([r.evidence,r.findings])}])) }
}
export function compareReportSnapshots(before, after) {
  if (!before) return null
  const attributes = [...new Set([...Object.keys(before.attributes),...Object.keys(after.attributes)])].filter(k=>before.attributes[k] !== after.attributes[k])
  const verdicts=[], evidence=[]
  for (const [code,r] of Object.entries(after.rules)) {
    const prior=before.rules[code]
    if (!prior || prior.status !== r.status) verdicts.push(`${code}：${verdictLabels[prior?.status] || '未判定'} → ${verdictLabels[r.status]}`)
    else if (prior.detail !== r.detail) evidence.push(code)
  }
  return {definition:before.definition !== after.definition, attributes, verdicts, evidence}
}
// In-memory only, bounded and scoped. Reopening the inspector can remount its card.
const baselines = new Map()
const scope = d => JSON.stringify([d.projectId,d.ontologyId,d.objectName])
export function rememberReport(data) {
  const key=scope(data); baselines.delete(key); baselines.set(key,reportSnapshot(data))
  if (baselines.size > 12) baselines.delete(baselines.keys().next().value)
}
export function changesSinceRepair(data) { return compareReportSnapshots(baselines.get(scope(data)),reportSnapshot(data)) }
