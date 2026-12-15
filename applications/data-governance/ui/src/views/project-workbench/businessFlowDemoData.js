// 演示数据采用本体对象与有向关系两种记录。画布布局独立于业务名称。
const domains = [
  ['service', '服务受理', '#4f65cf', '#eef1ff', [['request', '服务请求'], ['case', '受理记录'], ['assessment', '需求评估'], ['plan', '服务方案'], ['task', '处理任务'], ['result', '处理结果']]],
  ['asset', '设备运维', '#137483', '#e7f7f8', [['device', '设备'], ['inspection', '巡检记录'], ['incident', '异常记录'], ['maintenance', '维修工单'], ['check', '复核记录'], ['history', '运维档案']]],
  ['material', '物料供应', '#7350bf', '#f2edff', [['material', '物料'], ['requestMaterial', '物料需求'], ['reservation', '预留记录'], ['issue', '领用单'], ['receipt', '领用回执'], ['inventory', '库存台账']]],
  ['transport', '运输协同', '#9b5a15', '#fff3e4', [['shipment', '发运申请'], ['booking', '预约记录'], ['dispatch', '调度单'], ['waybill', '运单'], ['delivery', '签收记录'], ['tracking', '运输档案']]],
  ['quality', '质量治理', '#a54769', '#fceef4', [['sample', '检测样品'], ['test', '检测记录'], ['finding', '质量发现'], ['correction', '整改任务'], ['verification', '验收记录'], ['report', '质量报告']]],
  ['finance', '费用结算', '#277650', '#eaf7ee', [['expense', '费用凭证'], ['account', '费用归集单'], ['bill', '结算单'], ['approval', '结算审批记录'], ['payment', '付款记录'], ['ledger', '结算台账']]],
]

export const demoDomains = domains.map(([id, label, color, tint]) => ({ id, label, color, tint }))
export const demoObjects = domains.flatMap(([domain, , , , objects]) =>
  objects.map(([id, label]) => ({ id, label, domain })),
)

const localPredicates = [
  ['形成', '依据', '支持', '拆分为', '产出'],
  ['产生', '识别', '触发', '提交复核', '归入'],
  ['列入', '生成', '转为', '形成', '登记至'],
  ['产生', '依据', '下达', '留存', '归入'],
  ['接受', '记录', '触发', '提交验收', '形成'],
  ['归入', '形成', '提交审批', '授权', '记入'],
]

const links = domains.flatMap(([, , , , objects], domainIndex) =>
  objects.slice(1).map(([to], index) => [objects[index][0], to, localPredicates[domainIndex][index]]),
)

links.push(
  ['request', 'incident', '报告'], ['assessment', 'device', '涉及'],
  ['task', 'maintenance', '引用'], ['incident', 'requestMaterial', '提出'],
  ['maintenance', 'issue', '领用'], ['device', 'material', '使用'],
  ['reservation', 'shipment', '触发'], ['issue', 'dispatch', '委托'],
  ['receipt', 'delivery', '引用'], ['waybill', 'expense', '产生'],
  ['delivery', 'sample', '提供'], ['check', 'test', '引用'],
  ['result', 'verification', '提交'], ['finding', 'maintenance', '触发'],
  ['verification', 'bill', '作为依据'], ['issue', 'expense', '产生'],
  ['payment', 'report', '附于'], ['result', 'expense', '核算'],
)

export const demoRelationships = links.map(([from, to, label], index) => ({
  id: `relation-${index + 1}`, from, to, label,
}))
