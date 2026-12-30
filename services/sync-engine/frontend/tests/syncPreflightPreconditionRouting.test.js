import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

import {
  SYNC_PRECONDITION_CODES,
  TARGET_SIDE_CODES,
  isApiDispatchIssue,
  isSyncPreconditionCode,
  isTargetSideIssue,
  issueDetail,
  issueRecommendation,
  issueTitle,
} from '../src/utils/syncIssueText.js'

const panelSource = readFileSync(
  new URL('../src/components/sync/SyncPreflightPanel.vue', import.meta.url),
  'utf8',
)
const modalSource = readFileSync(
  new URL('../src/components/sync/OnnOneClickSyncModal.vue', import.meta.url),
  'utf8',
)
const syncHomeSource = readFileSync(
  new URL('../src/views/PluginSyncHome.vue', import.meta.url),
  'utf8',
)
const batchesSource = readFileSync(
  new URL('../src/views/application/ReleaseBatches.vue', import.meta.url),
  'utf8',
)

test('sync precondition codes mirror the governance-todo exclusion set', () => {
  // 与主后端 services/quality_finding_text.py::_SYNC_PRECONDITION_KINDS 同口径：
  // 这一族不进本体治理待办，预检面板不能再把用户往空的治理待办引导。
  assert.deepEqual(
    [...SYNC_PRECONDITION_CODES].sort(),
    [
      'incremental_source_scope_empty',
      'ontology_model_missing',
      'release_candidate_not_found',
      'release_candidate_not_published',
      'release_candidate_required',
      'release_quality_not_syncable',
      'release_validation_stale',
    ],
  )
  assert.equal(isSyncPreconditionCode('ontology_model_missing'), true)
  assert.equal(isSyncPreconditionCode('ontology_model_missing '), true)
  assert.equal(isSyncPreconditionCode('mapping_ir_missing'), false)
  assert.equal(isSyncPreconditionCode(''), false)
})

test('preflight panel routes missing-ontology blockers to ontology modeling, not the empty governance todo', () => {
  assert.match(panelSource, /isSyncPreconditionCode/)
  assert.match(panelSource, /const ontologyMissingBlockers = computed/)
  assert.match(panelSource, /const otherPreconditionBlockers = computed/)
  assert.match(panelSource, /const nonSkippableGovernanceItems = computed/)
  // 治理待办入口只对真正的治理阻断项展示
  assert.match(
    panelSource,
    /v-if="nonSkippableGovernanceItems\.length"[\s\S]*?去治理待办/,
  )
  // 缺本体时给本体建模入口
  assert.match(panelSource, /v-if="ontologyMissingBlockers\.length"/)
  assert.match(panelSource, /去完成本体建模/)
  assert.match(panelSource, /@click="emit\('open-ontology-modeling'\)"/)
  assert.match(panelSource, /'open-ontology-modeling'/)
  // 其余前置条件不再提供治理待办入口，只说明并指向整改建议
  assert.match(panelSource, /otherPreconditionBlockers\.length/)
  assert.match(panelSource, /v-for="item in otherPreconditionBlockers"/)
  assert.match(panelSource, /issueTitle\(item\.issue\)/)
  assert.match(panelSource, /issueDetail\(item\.issue\)/)
  assert.match(panelSource, /issueRecommendation\(item\.issue\)/)
  assert.match(panelSource, /返回工作台发布版本/)
})

test('ontology-modeling entry is wired from the panel through to the sync home', () => {
  assert.match(modalSource, /@open-ontology-modeling="emit\('open-ontology-modeling'\)"/)
  assert.match(modalSource, /'open-ontology-modeling'/)
  assert.match(syncHomeSource, /@open-ontology-modeling="openOntologyModelingFromSync"/)
  assert.match(syncHomeSource, /function openOntologyModelingFromSync\(\)/)
  // 批次列表页只保留历史/进度/重试；本体建模入口随创建弹框一起收敛到一键同步。
  assert.match(batchesSource, /function openOntologyModelingFromSync\(\)/)
})

test('database targets do not ask the user to pick an M3 namespace', () => {
  // 用户口径（2026-09-23 真机）：目标系统是 PostgreSQL/MySQL 时，一键同步弹框里
  // 不应该再出现「目标命名空间 / 没有可用命名空间」，也不该因为项目没有命名空间而挡住同步。
  assert.match(syncHomeSource, /const activeSyncNeedsNamespace = computed\(\(\) => activeSyncStepKeys\.value\.includes\('ontology'\)\)/)
  assert.match(syncHomeSource, /:namespace-required="activeSyncNeedsNamespace"/)
  assert.match(modalSource, /namespaceRequired: \{ type: Boolean, default: true \}/)
  assert.match(modalSource, /v-if="namespaceRequired"[\s\S]*?目标命名空间/)
  // 开始同步的可用性与校验都必须按 namespaceRequired 分流
  assert.match(modalSource, /!props\.namespaceRequired \|\| Boolean\(props\.namespaces\.length\)/)
  assert.match(modalSource, /if \(props\.namespaceRequired && !props\.selectedNamespaceId\)/)
  assert.match(modalSource, /if \(!props\.namespaceRequired\) return props\.mode === 'configure'/)
  // 预检与创建运行都不再强制命名空间；后端解析结果回填到选择状态
  assert.match(syncHomeSource, /if \(!projectId \|\| \(activeSyncNeedsNamespace\.value && !namespaceId\)\)/)
  assert.match(syncHomeSource, /namespace_id: namespaceId \|\| undefined/)
  assert.match(syncHomeSource, /function adoptResolvedNamespaceFromPreflight\(preflight\)/)
})

test('target label and rail menu cannot overflow the sidebar', () => {
  // 真机 2026-09-23：目标名很长时侧栏内容被撑到 465px（侧栏只有 204px），
  // 顶部导航与左侧菜单都露出到卡片外。锁住这几条收敛规则。
  assert.match(syncHomeSource, /\.sync-target-side-rail \{[\s\S]*?grid-template-columns: minmax\(0, 1fr\);[\s\S]*?overflow: hidden;/)
  assert.match(syncHomeSource, /\.sync-target-rail-header strong \{[\s\S]*?-webkit-line-clamp: 2;[\s\S]*?overflow-wrap: anywhere;/)
  assert.match(syncHomeSource, /\.sync-target-rail-tabs \{[\s\S]*?grid-template-columns: minmax\(0, 1fr\);[\s\S]*?overflow-x: hidden;/)
  assert.match(syncHomeSource, /\.sync-workbench-tabs \{[\s\S]*?justify-content: safe center;/)
  assert.match(syncHomeSource, /\.sync-workbench-tabs button \{[\s\S]*?max-width: 240px;[\s\S]*?text-overflow: ellipsis;/)
  // 完整目标名通过 title 兜底可见
  assert.match(syncHomeSource, /<strong :title="activeTarget\?\.label">/)
  assert.match(syncHomeSource, /:title="tab\.label"/)
})

test('target-side structure conflicts route to namespace management, not to the governance todo', () => {
  // 用户 2026-10-10 口径：目标端硬边界（M3 已有同名字段、类型不一致且不支持原地改类型）
  // 是**目标侧**问题，出头在数据同步（一键同步弹框讲清原因 + 新建命名空间），
  // 不能塞一条阻断给本体治理待办（主后端已有意不落库/不展示）。
  assert.deepEqual([...TARGET_SIDE_CODES].sort(), [
    'm3_namespace_conflict',
    'm3_schema_read_failed',
    'm3_schema_type_mismatch',
    'target_capability_blocked',
  ])
  // ① 逐项判定：登记码 或 同步侧显式标记
  assert.equal(isTargetSideIssue({ code: 'm3_schema_type_mismatch' }), true)
  assert.equal(isTargetSideIssue({ code: 'whatever', target_side: true }), true)
  assert.equal(isTargetSideIssue({ code: 'whatever', responsibility: 'target' }), true)
  assert.equal(isTargetSideIssue({ code: 'mapping_ir_missing' }), false)
  assert.equal(isTargetSideIssue(null), false)
  // ② 面板必须单独成组、单独出路，且不被"通用前置条件/治理待办"两条分支吃掉
  assert.match(panelSource, /isTargetSideIssue/)
  assert.match(panelSource, /const targetSideItems = computed/)
  assert.match(panelSource, /v-if="targetSideItems\.length"/)
  assert.match(panelSource, /去新建命名空间/)
  assert.match(panelSource, /new-namespace|新建命名空间（蓝绿：旧命名空间保留用于回滚）/)
  assert.match(panelSource, /@click="emit\('manage-namespace'\)"/)
  assert.match(panelSource, /\.filter\(item => !isTargetSideIssue\(item\.issue\)\)/)
  // ③ 从面板一路接到已有的命名空间管理入口（不新增平行通道）
  assert.match(modalSource, /@manage-namespace="emit\('manage-namespace'\)"/)
  assert.match(syncHomeSource, /@manage-namespace="openNamespaceManagementFromSync"/)
  assert.match(syncHomeSource, /switchTargetCapability\('namespace'\)/)
  // ④ 命名空间管理页得有一键"蓝绿副本"（后端 /blue-green 早已存在，此前无 UI 入口）
  const namespaceSource = readFileSync(
    new URL('../src/views/application/NamespaceManagement.vue', import.meta.url),
    'utf8',
  )
  assert.match(namespaceSource, /function doBlueGreen\(ns\)/)
  assert.match(namespaceSource, /\/namespaces\/\$\{ns\.id\}\/blue-green/)
  assert.match(namespaceSource, /新建蓝绿副本/)
})

test('target-side blocker text explains why re-syncing cannot fix it', () => {
  const issue = {
    code: 'm3_schema_type_mismatch',
    reason: '目标命名空间中对象「结算结果」的属性 settlement_date 类型为 varchar，与当前本体的 date 不一致。',
  }
  assert.equal(issueTitle(issue), '目标端不支持这种字段类型变更')
  // 必须说清"再同步一次也覆盖不了"，否则用户会反复重试
  assert.match(issueDetail(issue), /不支持原地修改字段类型/)
  assert.match(issueDetail(issue), /再同步一次也覆盖不了/)
  // 建议的第一步必须是"新建命名空间"，不是"改本体属性类型"
  assert.match(issueRecommendation(issue), /^为当前模型新建命名空间/)
  assert.doesNotMatch(issueRecommendation(issue), /^调整本体属性类型/)
})

test('api-source dispatch blockers are routed as channel limits, not governance todos', () => {
  // 项目 317 真机：一键同步只报了 1 个阻断（api_source_requires_dispatch_channel），
  // 面板却把它归进「需要到治理待办处理」，而治理待办里根本没有这个条目。
  assert.equal(isApiDispatchIssue({ code: 'api_source_requires_dispatch_channel' }), true)
  assert.equal(isApiDispatchIssue({ code: 'mapping_ir_missing' }), false)
  assert.equal(isApiDispatchIssue(null), false)
  // 治理组必须排除它，前置条件组也不应吞掉它（单独成一族）
  assert.match(
    panelSource,
    /const nonSkippableGovernanceItems = computed[\s\S]*?!isApiDispatchIssue/,
  )
  assert.match(panelSource, /const apiDispatchItems = computed/)
  assert.match(panelSource, /v-if="apiDispatchItems.length"/)
  assert.match(panelSource, /API 类型数据来源需要单独发起同步/)
  assert.match(panelSource, /不是本体或映射内容问题，因此不会出现在本体治理待办中/)
})
