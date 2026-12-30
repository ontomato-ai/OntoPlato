import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const previewSource = readFileSync(new URL('../src/components/sync/SyncChangePreview.vue', import.meta.url), 'utf8')
const volumeSource = readFileSync(new URL('../src/components/sync/SyncDataVolumePanel.vue', import.meta.url), 'utf8')
const modalSource = readFileSync(new URL('../src/components/sync/OnnOneClickSyncModal.vue', import.meta.url), 'utf8')
const homeSource = readFileSync(new URL('../src/views/PluginSyncHome.vue', import.meta.url), 'utf8')

test('change preview only carries objective change facts, not the write volume', () => {
  // 「本次变更」= 客观事实：本体变更 / 目标结构收敛 / 源侧变更窗口。
  assert.match(previewSource, /本次变更/)
  assert.match(previewSource, /客观变更事实/)
  assert.match(previewSource, /本体变更/)
  assert.match(previewSource, /结构收敛/)
  assert.match(previewSource, /源侧变更窗口/)
  // 写入条数属于「用户选择的结果」，必须移出变更区块并指回对象选择处。
  assert.doesNotMatch(previewSource, /本次写入数据量/)
  assert.doesNotMatch(previewSource, /data_impact/)
  assert.match(previewSource, /左侧「同步对象与数据量」/)
  // 变更明细改为列表明细（不是文字堆砌）
  assert.match(previewSource, /a-table/)
  assert.match(previewSource, /查看列表明细/)
  assert.doesNotMatch(previewSource, /<ul>/)
})

test('change preview separates ontology / target / source-change sources', () => {
  assert.match(previewSource, /preview\.value\?\.ontology/)
  assert.match(previewSource, /preview\.value\?\.target_structure/)
  assert.match(previewSource, /preview\.value\?\.source_change/)
  // 数据库目标与 M3 的结构动作口径不同，按 target_kind 分流
  assert.match(previewSource, /create_table/)
  assert.match(previewSource, /create_class/)
})

test('change preview states the automatic full/incremental decision', () => {
  // 全量/增量不给用户选：执行方式只在顶部统一叙事里说一次，不再有第三处重复。
  assert.match(previewSource, /syncNarrative/)
  assert.match(previewSource, /本次一键同步按全量执行|数据按全量口径写入所选对象/)
  assert.doesNotMatch(previewSource, /scopeDecisionText/)
  assert.match(previewSource, /pendingIncremental/)
  assert.match(previewSource, /变更待办中心/)
  // 待执行批次能不能真增量，取决于主服务判定，不能无条件承诺
  assert.match(previewSource, /pendingIncrementalNote/)
  assert.match(previewSource, /它们目前不会自动执行/)
  assert.match(modalSource, /pendingIncrementalChanges: \{ type: Array, default: \(\) => \[\] \}/)
  assert.match(homeSource, /:pending-incremental-changes="pendingIncrementalChanges"/)
  assert.match(homeSource, /async function loadPendingIncrementalChanges\(\)/)
  assert.match(homeSource, /url: '\/v1\/data-access\/changes'/)
})

test('one-click modal puts preflight and change preview in right-rail tabs', () => {
  // 右栏分两个 TAB：预检内容 / 本次变更，任何一项都不再内联在左栏。
  assert.match(modalSource, /<a-tabs/)
  assert.match(modalSource, /key="preflight"/)
  assert.match(modalSource, /key="change"/)
  assert.match(modalSource, /预检内容/)
  assert.match(modalSource, /本次变更/)
  assert.match(modalSource, /v-model:activeKey="railTab"/)
  const asideStart = modalSource.indexOf('class="onn-sync-review-panel"')
  const asideEnd = modalSource.indexOf('</aside>', asideStart)
  const aside = modalSource.slice(asideStart, asideEnd)
  assert.match(aside, /<SyncPreflightPanel/)
  assert.match(aside, /<SyncChangePreview/)
  // 左栏不再出现变更区块
  const mainStart = modalSource.indexOf('class="onn-sync-config-main"')
  const mainEnd = modalSource.indexOf('class="onn-sync-review-panel"', mainStart)
  assert.doesNotMatch(modalSource.slice(mainStart, mainEnd), /<SyncChangePreview/)
})

test('write volume lives with the selectable scope and follows the user selection', () => {
  assert.match(volumeSource, /你本次选择的同步范围/)
  assert.match(volumeSource, /selectedClasses: \{ type: Array, default: \(\) => \[\] \}/)
  assert.match(volumeSource, /classRowLimits: \{ type: Object, default: \(\) => \(\{\}\) \}/)
  assert.match(volumeSource, /function isClassSelected/)
  assert.match(volumeSource, /selectedClassCount/)
  // 联动：本体变更按对象收敛成角标，挂在所选对象上（变更归变更、数量归数量）
  assert.match(volumeSource, /changeNotesByClass/)
  assert.match(volumeSource, /本体变更/)
  // 明细弹框是列表明细
  assert.match(volumeSource, /本次写入数据量明细/)
  assert.match(volumeSource, /:columns="detailColumns"/)
  assert.match(volumeSource, /relationColumns/)
  assert.match(volumeSource, /expandedRowRender/)
  assert.match(modalSource, /import SyncDataVolumePanel from '@\/components\/sync\/SyncDataVolumePanel\.vue'/)
  assert.match(modalSource, /<SyncDataVolumePanel[\s\S]*?:change-preview="changePreview"/)
  assert.match(modalSource, /同步对象与数据量/)
})

test('row impact detail is on-demand, per-class paged and bounded', () => {
  // 按钮按需触发（不在预检里做重活）
  assert.match(volumeSource, /计算影响明细/)
  assert.match(volumeSource, /@click="loadRowImpact"/)
  assert.match(volumeSource, /\/v1\/application\/onn-sync-runs\/row-impact/)
  // 按对象类切换 + 分页 + 带上限说明
  assert.match(volumeSource, /selectRowImpactClass/)
  assert.match(volumeSource, /impactsPagination/)
  assert.match(volumeSource, /detail_total/)
  assert.match(volumeSource, /已达单类行数上限/)
  // 新增/更新/删除三态可区分，且明细是表格
  assert.match(volumeSource, /新增/)
  assert.match(volumeSource, /更新/)
  assert.match(volumeSource, /删除/)
  assert.match(volumeSource, /impactDetailColumns/)
  // 目标 id 由外层传入（要按目标读现有行）
  assert.match(volumeSource, /targetId: \{ type: \[Number, String\], default: null \}/)
  assert.match(modalSource, /targetId: \{ type: \[Number, String\], default: null \}/)
  // 目标以预检实际解析出的 target_id 为准（从首页「一键同步」进入时没有激活的目标页签）。
  assert.match(homeSource, /:target-id="onnOneClickPreflight\?\.target_id \?\? activeTarget\?\.instanceId \?\? null"/)
})

test('object list appears once: volume info is folded into the scope selector', () => {
  const selectorSource = readFileSync(new URL('../src/components/sync/SyncClassScopeSelector.vue', import.meta.url), 'utf8')
  const metaSource = readFileSync(new URL('../src/utils/syncClassMeta.js', import.meta.url), 'utf8')
  // 同一批对象只能有一个列表：写入量/目标现有/本体变更角标并入选择器的每一行。
  assert.match(selectorSource, /classMeta: \{ type: Object, default: \(\) => \(\{\}\) \}/)
  assert.match(selectorSource, /sync-scope-class-meta/)
  assert.match(selectorSource, /本次写入/)
  assert.match(selectorSource, /目标现有/)
  assert.match(selectorSource, /本体变更：/)
  // 面板里不再重复渲染对象表（行级影响明细是另一回事，保留）
  const panelBody = volumeSource.slice(0, volumeSource.indexOf('<a-drawer'))
  assert.doesNotMatch(panelBody, /:data-source="scopeRows"/)
  assert.doesNotMatch(volumeSource, /scopeColumns/)
  assert.match(volumeSource, /<a-drawer/)
  // 两处共用同一份 per-class 文案来源
  assert.match(metaSource, /export function buildClassMeta/)
  assert.match(metaSource, /export function buildChangeNotesByClass/)
  assert.match(modalSource, /import \{ buildClassMeta \} from '@\/utils\/syncClassMeta'/)
  assert.match(modalSource, /const scopeClassMeta = computed/)
  assert.match(modalSource, /:class-meta="scopeClassMeta"/)
  assert.match(volumeSource, /import \{ buildChangeNotesByClass \} from '@\/utils\/syncClassMeta'/)
})

test('change preview states what this sync will do, per target system', () => {
  // 用户要的是「本体变了什么 → 这次同步在**这个目标**上会发生什么」，按三组分述。
  assert.match(previewSource, /本次同步将发生/)
  assert.match(previewSource, /preview\.value\?\.sync_effect/)
  assert.match(previewSource, /syncEffect\.target_label/)
  assert.match(previewSource, /<strong>结构<\/strong>/)
  assert.match(previewSource, /<strong>对象数据<\/strong>/)
  assert.match(previewSource, /<strong>关系数据<\/strong>/)
  // 该目标不支持的变更必须显式提示，不能让人以为已经同步
  assert.match(previewSource, /syncEffect\.structure\?\.unsupported/)
  assert.match(previewSource, /不支持「/)
  assert.match(previewSource, /full_rewrite/)
  assert.match(previewSource, /carrier_note/)
})

test('sync narrative unifies "what this sync changes" and explains a full-scope fallback', () => {
  // 统一叙事：本次同步 = 把该目标收敛到「本次同步版本」。
  // 注：原措辞「把『最近已发布版本 → 本次版本』之间的变更对齐到…」已演进为下面的措辞
  // （AGENTS.md 的变更链路口径仍写作「工作稿 vs 最近已发布候选」，此处如实反映实现）。
  assert.match(previewSource, /syncNarrative/)
  assert.match(previewSource, /本次同步 = 把 \$\{target\} 收敛到本次同步版本/)
  assert.match(previewSource, /结构做增量收敛/)
  assert.match(previewSource, /数据只写变更集/)
  assert.match(previewSource, /未变更的行也会重写一遍/)
  assert.match(previewSource, /原因：/)
  // 数据范围判定由主服务给出并透传到预览
  assert.match(previewSource, /scopeDecision: \{ type: Object, default: null \}/)
  assert.match(previewSource, /props\.scopeDecision\?\.reason/)
  assert.match(previewSource, /props\.scopeDecision\?\.batch_id/)
  assert.match(modalSource, /scopeDecision: \{ type: Object, default: null \}/)
  assert.match(modalSource, /:scope-decision="scopeDecision"/)
  assert.match(homeSource, /:scope-decision="onnOneClickPreflight\?\.release_scope_decision \|\| null"/)
})

test('version selector shows the version actually used, and buttons keep their text', () => {
  const selectorSource = readFileSync(new URL('../src/components/sync/SyncVersionSelector.vue', import.meta.url), 'utf8')
  const appSource = readFileSync(new URL('../src/App.vue', import.meta.url), 'utf8')
  // 未显式选择时显示「最新已发布版本（vX.Y）」，而不是空占位符（预检实际用的就是它）
  assert.match(selectorSource, /const DEFAULT_OPTION_VALUE = 0/)
  assert.match(selectorSource, /defaultOptionLabel/)
  assert.match(selectorSource, /最新已发布版本（\$\{version\}）/)
  assert.match(selectorSource, /:value="resolvedValue"/)
  assert.match(selectorSource, /当前使用：最新已发布版本/)
  // 两字按钮不再被 antd 自动插空格（「取消」不显示成「取 消」）
  assert.match(appSource, /a-config-provider/)
  assert.match(appSource, /:auto-insert-space-in-button="false"/)
})

test('each structure layer states its own comparison baseline', () => {
  // 三层结构信息比的是不同基线；不写基线就会被读成自相矛盾
  // （本体：工作稿 vs 本次同步版本 = 0；目标：本次本体 vs 目标当前结构 = 建类 10）。
  assert.match(previewSource, /sync-change-layer__baseline/)
  assert.match(previewSource, /工作稿 vs 本次同步版本/)
  assert.match(previewSource, /本次本体 vs 目标当前结构/)
  assert.match(previewSource, /syncEffect\.structure\?\.baseline/)
})

test('change preview tells the user how to get change-only sync', () => {
  // 没有"只同步变更"的开关（能不能增量由门禁决定），必须把缺哪一步说出来。
  assert.match(previewSource, /scopeDecisionHint/)
  assert.match(previewSource, /想只同步变更的内容？/)
  assert.match(previewSource, /变更后的下游增量同步/)
  assert.match(previewSource, /release_validation_required/)
  assert.match(previewSource, /source_data_revision_mismatch/)
  assert.match(previewSource, /no_published_candidate/)
  // 「有变更没批准」与「压根没有变更」必须给不同的下一步，否则会把人送进空的待办中心
  assert.match(previewSource, /decision\?\.batch_stats/)
  assert.match(previewSource, /个数据变更批次还没批准/)
  assert.match(previewSource, /目前还没有任何数据变更：文件型数据来源需要重新上传或编辑数据/)
  assert.match(previewSource, /目前没有新的变更；产生新变更后会自动走增量/)
})

test('change preview surfaces the source change window (watermark / CDC / delete)', () => {
  // 与同步策略、变更策略同一口径：水位字段、变更集、删除边界
  assert.match(previewSource, /源侧变更窗口/)
  assert.match(previewSource, /preview\.value\?\.source_change/)
  assert.match(previewSource, /sourceChange\.watermark_field/)
  assert.match(previewSource, /sourceChange\.window_start/)
  assert.match(previewSource, /sourceChange\.cutoff/)
  assert.match(previewSource, /sourceChange\.overlap_seconds/)
  assert.match(previewSource, /sourceChange\.safety_delay_seconds/)
  assert.match(previewSource, /sourceChange\.delete_mode/)
  assert.match(previewSource, /sourceChange\.batch_id/)
  assert.match(previewSource, /sourceChange\.tables/)
  assert.match(previewSource, /dataModeLabel/)
  // 增量范围下「目标有、变更集没有」不是删除：删除数未知时必须显式写「未知」，不能显示 0
  assert.match(volumeSource, /delete_known === false \? '未知'/)
  assert.match(volumeSource, /item\.delete_rows === null \|\| item\.delete_rows === undefined \? '未知'/)
})
