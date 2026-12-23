// Numbering and titles follow ontology-modeling/references/principles.md.
export const modelingPrinciples = [
  ['业务实体优先，数据库表其次', '判断对象的业务职责与边界。同一实体的多张表可合并，一张表中的不同实体可拆开。'],
  ['奥卡姆剃刀（如无必要，勿增实体）', '比较对象各自用什么编号识别、负责哪项业务、何时产生和结束，避免把同一件业务建成两个对象。'],
  ['无双向关系', '检查同一业务事实是否被正向和反向各建了一次。'],
  ['关系语义优先', '关系名称应能读成业务动词，并说清谁对谁做什么。'],
  ['强语义关系 + 合理路径', '用代表性业务问题走一遍关系路径，各步都应有明确含义。'],
  ['属性归并（字典内聚）', '检查枚举、状态和类型等字典值是否归入了合适的对象属性。'],
  ['关系显性化', '对象间的业务联系应建成明确的关系，能够读出两端对象和方向。'],
  ['与上游一致', '对照业务资料、知识和来源清单，核对对象含义、术语与关系。'],
  ['源字段处置（治理提示）', '只盘点本阶段来源列的去向，不要求每列成为属性，不计入对象得分。'],
  ['本体簇规模合理', '结合职责与治理边界判断对象所在业务域的划分是否合理。'],
  ['对象技术键稳定唯一', '核对技术键在本体内唯一，并且属性、关系和映射持续引用同一对象。'],
  ['状态与类型分离', '区分对象类型、当前状态和有历史记录的事件。'],
].map(([title, criterion], index) => ({ id: String(index + 1), title, criterion }))

const rows = value => Array.isArray(value) ? value : []
const unique = values => [...new Set(values.filter(Boolean))]
const join = values => unique(values).join('、')
const actual = value => typeof value === 'string' && Boolean(value.trim()) && !/^(未记录|已有对象依据，见关联证据)/.test(value.trim())
const labels = attrs => join(attrs.map(a => a.key))
const owned = (item, name) => [item.entity_key, item.class_name, item.object_key, item.target?.entity_key, item.target?.class_name].includes(name)

const keyOf = obj => obj.class_name || obj.entity_key
const display = obj => (obj.class_alias || obj.name_zh) && (obj.class_alias || obj.name_zh) !== keyOf(obj)
  ? `${obj.class_alias || obj.name_zh}（${keyOf(obj)}）` : keyOf(obj)
const businessKeys = obj => rows(obj.identity_rule?.source_key_fields || obj.identity_rule?.source_columns)
// Conservative fallback for a one-table object. A question, example, tentative statement,
// bare table name or a description of a different grain is not an accepted decision.
function assertedRowMeaning(definition, obj) {
  if (!actual(definition)) return ''
  const aliases = [obj.class_alias, obj.name_zh, keyOf(obj)].filter(Boolean)
  for (const sentence of definition.split(/[。；;\n]/)) {
    if (/是否|不是|并非|不能|不代表|可能|疑似|假设|尚未|待确认|例如|示例|比如|建议|如果|还是|或者|[？?]/.test(sentence)) continue
    const match = sentence.match(/(?:每一?行|一行|每(?:一)?条(?:数据|记录))\s*(?:代表|对应|描述|表示|就是|是)\s*(一[份张个件笔条项名台位座][^，,：:（）()]{1,48})/)
    if (match && aliases.some(label => match[1].trim().endsWith(label))) return match[0].trim()
  }
  return ''
}
// Object evidence_refs are stored with the entity and returned in object_decisions.
// Accept a comparison only if it still describes the current participants and identifiers.
function boundaryComparison(decision, object, peers) {
  if (!peers.length) return null
  const expected = [object, ...peers]
  return [...rows(decision.evidence_refs), ...rows(object.evidence_refs)].reverse().find(d =>
    d?.evidence_type === 'object_boundary_comparison' && actual(d.conclusion) &&
    expected.every(o => rows(d.objects).some(entry => entry?.entity_key === keyOf(o) &&
      rows(entry.identity_fields).length && businessKeys(o).length === rows(entry.identity_fields).length &&
      businessKeys(o).every(k => entry.identity_fields.includes(k)) &&
      actual(entry.responsibility) && actual(entry.lifecycle) && actual(entry.basis)))) || null
}

// Object-level analysis only. A project score or a missing finding is not proof for one object.
export function analyzeObjectPrinciples({ object, facts, classes = [], report = {}, sourceTables = [], questions = [], identityMissing = [] }) {
  const name = object.class_name
  const attrs = facts.attributes, relations = facts.relations
  const decision = rows(report.object_decisions || report.objectDecisions).find(d => owned(d, name)) || {}
  const scoped = rows(report.principle_validation?.results).filter(d => owned(d, name))
  const results = modelingPrinciples.map(rule => ({...rule, code:`P${rule.id.padStart(2,'0')}`, status:'unknown', evidence:'', findings:[]}))
  const finding = (gap, impact, action) => ({gap, impact, action})
  const set = (i, status, evidence, ...findings) => Object.assign(results[i-1], {status, evidence, findings})
  const refs = unique([...rows(object.source_tables).filter(n=>typeof n==='string'), object.source_table, object.identity_rule?.primary_source_table, ...attrs.flatMap(a => rows(a.attribute?.sourceFields).map(f => f.tableName))])
  const source = join(refs) || '尚未指定来源表'
  const who = display(object), definition = actual(facts.rationale) ? facts.rationale : ''
  const grain = assertedRowMeaning(definition, object)
  const boundaryRecords = [decision, ...rows(report.boundary_decisions), ...rows(report.object_decision_matrix)]
    .filter(d => (owned(d,name) || rows(d.entities || d.object_keys).some(k=>(k?.entity_key || k)===name)) && (!d.state || d.state==='accepted'))
  const boundary = boundaryRecords.find(d => (d.decision || d.classification || d.boundary_type || d.decision_type) && actual(d.rationale || d.business_reason || d.reason))
  const reason = boundary?.rationale || boundary?.business_reason || boundary?.reason
  if (boundary) set(1,'pass',`对象的建模说明给出了保留、拆分或合并的理由：${reason}`)
  else if (grain && refs.length === 1) set(1,'pass',`来源表：${source}。${who} 的对象定义写明“${grain}”。这说明建模的是一项具体业务，而不只是照搬表名。`)
  else set(1, definition ? 'unknown' : 'fail', `来源表：${source}。${definition ? '已保存的对象定义：'+definition : '对象定义尚未填写。'}`, finding(
    refs.length > 1 ? `已连接 ${source}，但缺少把这些表作为同一种业务对象的理由。` : `还不能从当前来源和对象定义确认一行数据具体代表哪一项业务。`,
    `使用 ${who} 做统计时，无法确认数的是业务事项还是来源表的行；二者可能不同。`,
    refs.length > 1 ? `分别核对 ${source} 中每行代表的业务、使用的编号，以及重复行如何处理，再说明为什么合并。` : `对照来源表的一行样例，在「对象定义」说明一行代表的具体业务事项，并确认连接的是这张表。`))
  const peerObjects = classes.filter(c => keyOf(c) !== name && c.domain_key && c.domain_key === object.domain_key)
  const peers = peerObjects.map(display)
  const ids = [object,...peerObjects].map(o=>`${display(o)}：${join(businessKeys(o)) || '尚未指定身份字段'}`).join('；')
  const compared = boundaryComparison(decision,object,peerObjects)
  if (compared) set(2,'pass',`已对照同域对象的编号、职责和生命周期：${compared.conclusion}。` + compared.objects.filter(o=>[name,...peerObjects.map(keyOf)].includes(o?.entity_key)).map(o=>`${o.entity_key}：${o.responsibility}；${o.lifecycle}（依据：${o.basis}）`).join('。'))
  else set(2,'unknown',`模型目前使用的身份字段：${ids}。`, finding(`还缺一份业务对照说明：${peers.length ? who+' 与 '+join(peers) : who+' 与可能重复的同类对象'}各自负责哪项业务、何时产生、何时结束。这里指建模说明，不是数据库缺了数据行。`,
    `不同编号能区分数据行，但不能单凭编号决定这些对象应分别保留还是合并。补写属性说明不会解决这一项。`,
    `核对业务流程或操作规程，对照上面的编号、职责和起止条件，给出分别保留或合并的理由；资料不全时列明待业务方确认的条件。`))
  const edge = r => `${r.from} → ${r.to}（${r.label}）`
  const directions = new Set(relations.map(r=>JSON.stringify([r.from,r.to])))
  const reverse = relations.filter(r=>r.from!==r.to && directions.has(JSON.stringify([r.to,r.from])))
  if (!relations.length) for (const i of [3,4,5]) set(i,'na',`当前图中没有以 ${name} 为端点的关系。`)
  else {
    set(3, reverse.length ? 'unknown' : 'pass', `当前对象的有向关系：${join(relations.map(edge))}。`, ...(reverse.length ? [finding(`同一对端点存在两个方向：${join(reverse.map(edge))}。`, '尚不能区分这是两种业务事实还是同一事实被重复记录。', '对照两条关系成立的业务事件；若是同一事实，只保留主动方向，用反向说明表达另一侧。')] : []))
    const invalid = relations.filter(r=>/^(被|属于|归属|隶属)|(^|_)(fk|id|ref)(_|$)/i.test(r.label))
    const verbs = /负责|包含|生成|提交|创建|管理|分配|执行|拥有|支撑|触发|处理|产生|维护|使用|审核|关联到|关联了|^(contains|creates|assigns|manages|owns|generates)$/i
    const unsure = relations.filter(r=>!verbs.test(r.label))
    const flagged = invalid.length ? invalid : unsure
    set(4, invalid.length ? 'fail' : unsure.length ? 'unknown' : 'pass', `已保存的关系方向和名称：${join(relations.map(edge))}。`, ...(flagged.length ? [finding(`${join(flagged.map(edge))} ${invalid.length ? '使用了被动或技术名称' : '的名称尚不能识别为明确的业务动作'}。`, '无法按箭头直接读出谁对谁做了什么。', `对照 ${join(flagged.map(r=>r.key))} 的业务含义。关系名称使用“负责、包含、生成”等动作，箭头从执行动作的对象指向接受动作的对象。`)] : []))
    const lacking = relations.filter(r=>!actual(r.rationale) || r.evidenceMissing)
    set(5,'unknown',`涉及路径：${join(relations.map(edge))}。${lacking.length ? '缺成立依据：'+join(lacking.map(r=>r.key)) : '有关系说明，但说明不等于已验证问题路径'}。`, finding(`业务问题验证中还没有一条已验证的问题，能指出如何从 ${who} 沿图上的关系查到答案。`, `不能证明沿 ${join(relations.map(edge))} 能回答预期业务问题。`, `选一个必须经过 ${name} 的问题，记录问题、起止对象、所经关系和验证结果。`))
  }
  const keys = new Set([name, ...relations.map(r=>r.key)])
  const referencesObject = ref => {
    const key = typeof ref === 'string' ? ref : ref?.target_key || ref?.targetKey || ref?.entity_key || ref?.entity || ref?.relation
    return typeof key === 'string' && (keys.has(key) || key.startsWith(`${name}.`))
  }
  const paths = questions.filter(q=>rows(q.evidence_path).some(referencesObject) || rows(q.question_ontology_references?.targets).some(referencesObject) || rows(q.expected_entities).includes(name))
  if (paths.length) {
    const problems = paths.filter(q=>q.validation_status !== 'answerable' || !rows(q.evidence_path).some(referencesObject))
    const confirmedGap = problems.some(q=>['not_answerable','partially_answerable'].includes(q.validation_status) && [...rows(q.missing_relations), ...rows(q.missing_attributes), ...rows(q.missing_entities)].some(referencesObject))
    set(5, confirmedGap ? 'fail' : problems.length ? 'unknown' : 'pass', join(paths.map(q=>`${q.title || q.question_text}（${q.status_label || q.validation_status}）`)),
      ...problems.map(q=>finding(`「${q.title || q.question_text}」${q.status_label || '没有可定位到本对象的已验证路径'}。`, `不能据此确认 ${name} 对该问题的完整支持。`, `在业务问题验证中检查「${q.title || q.question_text}」的对象、属性和关系路径后复验。`)))
  }
  const enums = attrs.filter(a=>/状态|类型|类别|(_|^)(status|state|type|category)($|_)/i.test(a.key+' '+a.label) || /(_|^)(status|state|type|category)$/i.test(a.key))
  const enumDecision = rows(report.enum_merge_decisions).find(d=>owned(d,name) && actual(d.rationale))
  const evidenceRefs = [...rows(decision.evidence_refs), ...rows(object.evidence_refs)]
  const dictionaries = enums.map(a => evidenceRefs.find(d=>d?.evidence_type==='attribute_value_dictionary' && d.attribute_key===a.key && d.complete===true && actual(d.basis) && actual(d.conversion) && rows(d.values).length && d.values.every(v=>v && v.value != null && String(v.value).trim() && actual(v.meaning))))
  if (dictionaries.length && dictionaries.every(Boolean)) set(6,'pass',dictionaries.map(d=>`${d.attribute_key} 的允许值：${d.values.map(v=>`${v.value}＝${v.meaning}`).join('、')}。来源：${d.basis}；换码处理：${d.conversion}`).join('；'))
  else if (enumDecision) set(6,'pass',`字典归并决定：${enumDecision.rationale}`)
  else if (enums.length) set(6,'unknown',`当前以对象属性保存状态或类型：${enums.map(a=>`${a.key}：${actual(a.definition) ? a.definition : '尚未填写取值说明'}`).join('；')}。`,finding(
    `还没有能确认 ${labels(enums)} 全部合法取值的字段规范或业务字典。样例中出现的值不一定是全部允许的值。`,
    '按状态或类型筛选统计时，不能保证其他来源、未出现过的值也按同一含义归类。',
    `对照 ${source} 的字段规范，核实 ${labels(enums)} 允许的值、每个值的含义和不同来源是否需要换码；只有样例时标明样本范围。`))
  else set(6,'unknown',`当前属性：${labels(attrs) || '无'}。未识别出明确的状态或类型字段。`,finding('来源字段说明尚未明确哪些列用编码代替业务名称。','只看列名，可能把业务代码当作普通文字使用。',`核对 ${source} 的列说明，指出编码列及对应字典；没有编码列时说明不涉及字典。`))
  const badEnds = relations.filter(r=>![r.from,r.to].every(k=>classes.some(c=>c.class_name===k || c.entity_key===k)))
  if (badEnds.length) set(7,'fail',`无法解析端点：${join(badEnds.map(edge))}`,finding('关系引用的端点不在当前对象清单中。','不能从当前图定位关系的另一端。',`修正 ${join(badEnds.map(r=>r.key))} 引用的对象技术键。`))
  else if (relations.length) set(7,'pass',`已定义的 ${relations.length} 条关系均可定位两端：${join(relations.map(edge))}。本项检查已建关系，不证明没有遗漏。`)
  else set(7,'unknown',`${name} 当前没有显式关系。`,finding('业务资料与对象图还未对照，无法确定这个对象是独立使用还是应连接其他对象。','无法区分确实独立和漏建关系。',`核对 ${name} 的负责人、上下游或归属对象；只为有业务依据的联系建边。`))
  const missing = attrs.filter(a=>!a.configured && !a.ignored)
  const evidence = rows(decision.evidence_refs).length || rows(object.evidence_refs).length
  const businessAttrs = attrs.filter(a=>!a.attribute?.mappingPresentation?.isIdentity && !a.ignored)
  const defined = businessAttrs.filter(a=>actual(a.definition))
  set(8, missing.length ? 'fail' : 'unknown', `已配置取值 ${attrs.filter(a=>a.configured).length}/${attrs.length}。已有业务属性说明：${labels(defined) || '无'}；对象关联了 ${evidence} 条依据引用。能找到来源列，不等于含义已经核实。`, finding(missing.length ? `以下属性尚未设置取值来源：${labels(missing)}。` : `当前报告未找到把 ${who} 的业务含义与来源字段说明或业务规程逐项核对的结论。`,
    `使用这些属性筛选、汇总时，还不能断定两边同名的字段含义相同。`, `对照 ${source} 的表结构说明或业务规程，核实 ${labels(missing.length ? missing : businessAttrs) || name} 表示的业务、取值和单位，注明参照的表列或文档章节。`))
  const tables = refs.map(n=>sourceTables.filter(t=>t.tableName===n))
  const inventory = tables.flatMap(list=>list.length===1 ? rows(list[0].fields).map(f=>({...f, table:list[0].tableName})) : [])
  const unfinished = inventory.filter(f=>!f.ignored && !['mapped','hidden','transformed','ignored','unresolved'].includes(f.disposition) && !f.mappingCount)
  const completeInventory = tables.length && tables.every(list=>list.length===1 && rows(list[0].fields).length)
  const missingFields = join(unfinished.map(f=>`${f.table}.${f.fieldName}`))
  set(9, unfinished.length ? 'review' : completeInventory ? 'complete' : 'unknown', `对象定义及属性映射指向的来源表：${source}；读到 ${inventory.length} 个源字段。此处检查源字段处置，不检查执行规则。`, ...(unfinished.length || !completeInventory ? [finding(unfinished.length ? `这些来源列还没有标明去向：${missingFields}。` : `未取得能与 ${who} 唯一对应的来源表列清单。`, '无法证明当前来源范围内每个字段都已说明去向。', unfinished.length ? `只核对本阶段需要的列；${missingFields} 可忽略、记录待确认原因或留待后续。` : `核对 ${source} 的数据来源、表和列清单，再运行字段覆盖检查。`)] : []))
  const domain = object.domain_key || object.domain
  const domainDecision = rows(report.domain_decisions).find(d=>d.domain_key===domain && actual(d.rationale) && !d.gap)
  set(10, domainDecision ? 'pass' : 'unknown', `所在域：${domain || '未分域'}。${domainDecision ? '划分依据：'+domainDecision.rationale : '未读到该域的业务边界说明。'}`, ...(domainDecision ? [] : [finding(`业务域 ${domain || name} 的说明没有列出负责的业务、纳入的对象和不纳入的对象。`, '不能据对象数量判断是否应拆域或并域。', `核对 ${name} 由哪项业务负责，在业务域记录纳入范围、排除范围和治理责任。`)]))
  const keyCount = classes.filter(c=>(c.class_name || c.entity_key)===name).length
  set(11, keyCount===1 ? 'pass' : keyCount>1 ? 'fail' : 'unknown',`当前本体中技术键 ${name} 出现 ${keyCount} 次。本项核对当前快照的键，不代替实例 ID 或历史迁移校验。`,...(keyCount===1 ? [] : [finding(`技术键 ${name} 未能唯一定位。`,'映射或关系可能引用错误对象。',`在对象定义中核对 ${name} 的英文技术键和引用。`)]))
  const statusAttrs = attrs.filter(a=>/状态|status|state/i.test(a.key+' '+a.label))
  set(12,statusAttrs.length ? 'pass' : 'unknown',statusAttrs.length ? `当前状态由 ${name} 的属性 ${labels(statusAttrs)} 承载，而不是把该取值建成对象类型。此结论仅针对这些属性。` : `${name} 没有可识别的状态属性或状态建模决定。`,...(statusAttrs.length ? [] : [finding('对象定义尚未说明业务只需查看当前状态，还是还要查询每一次状态变化。','无法区分当前值与过去发生的事件。',`核对 ${name} 的生命周期；当前状态用属性，独立查询的历史事件单独建模。`)]))
  // An explicitly object-scoped analysis may judge semantics unavailable in graph metadata.
  for (const rule of results) {
    if (rule.code === 'P09') continue // Historical scoped verdicts are not semantic evidence for inventory.
    const evaluations = scoped.filter(d=>d.code===rule.code && typeof d.passed==='boolean' && actual(d.detail))
    if (!evaluations.length) continue
    const failures = evaluations.filter(d=>!d.passed)
    if (!failures.length && ['fail','na'].includes(rule.status)) continue
    rule.status = failures.length ? 'fail' : 'pass'
    rule.evidence += ' 对象专项校验：'+join(evaluations.map(d=>join([d.detail,...rows(d.evidence).filter(e=>typeof e==='string')])) )
    rule.findings = failures.map(d=>finding(d.detail, d.impact || `当前对象不能通过「${rule.title}」校验。`,d.suggestion || `按${rule.code}核对 ${name} 的上述证据后重新校验。`))
  }
  const operational = []
  const pending = attrs.filter(a=>a.configured && !a.executable && !a.ignored)
  if (pending.length) operational.push({code:'SYNC', title:'同步就绪 · 对照 P09 字段处置', ...finding(`已配置取值但未见可执行规则：${labels(pending)}。`, `这些属性已选好来源，但尚不能确认同步时会生成所需的目标值。`, `打开 ${name} 的字段映射，检查 ${join(pending.map(a=>`${a.source || '已配置来源'} → ${a.key}`))} 的规则，然后用一条样例预览目标值。`)})
  if (identityMissing.length) operational.push({code:'ID',title:'实例身份 · 与 P11 对象技术键区分', ...finding(`身份规则缺少 ${join(identityMissing)}。`, `不能确认重复同步时 ${name} 的同一记录会得到相同 ID。`, `在 ${name} 的对象身份与来源中补齐 ${join(identityMissing)} 并校验重复及空值样例。`)})
  for (const rel of relations.filter(r=>r.mode!=='semantic_only' && r.executable===false)) operational.push({code:'REL', title:'关系同步 · 对照 P07 关系显性化',...finding(`${edge(rel)} 没有可执行关系规则。`,'图上有关系不代表能写入关系实例。',`核对 ${rel.key} 的连接键和两端实例 ID，再预览关系记录。`)})
  const findings = results.flatMap(r=>r.findings.map(f=>({code:r.code,title:r.title,...f}))).concat(operational)
  const semantic = results.filter(r=>r.code!=='P09')
  const passed = semantic.filter(r=>r.status==='pass').length, failed = semantic.filter(r=>r.status==='fail').length
  return {results,findings,passed,failed,scoredTotal:semantic.length,unknown:semantic.filter(r=>r.status==='unknown').length,na:results.filter(r=>r.status==='na').length,score:passed+failed ? Math.round(100*passed/(passed+failed)) : null}
}
