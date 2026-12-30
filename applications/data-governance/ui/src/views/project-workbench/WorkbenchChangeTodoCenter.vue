<template>
  <a-modal
    :open="open"
    width="min(840px, calc(100vw - 48px))"
    :footer="null"
    :destroy-on-close="false"
    wrap-class-name="workbench-change-todo-modal"
    @update:open="$emit('update:open', $event)"
  >
    <template #title>
      <div class="change-todo-title">
        <strong>{{ $t('数据来源变更') }}</strong>
      </div>
    </template>

    <div class="change-todo-body">
      <div class="change-todo-tab-row">
        <WorkbenchSegmentedTabs v-model="activeTab" :options="changeTabs" :aria-label="$t('数据来源变更')" />
      </div>
      <section
        class="change-todo-verdict"
        :class="activeTab === 'pending' ? verdictTone : 'change-todo-verdict--calm'"
      >
        <div class="change-todo-verdict-copy">
          <strong>
            <i
              v-if="activeTab === 'pending' && highCount > 0"
              class="change-todo-verdict-dot"
              aria-hidden="true"
            />
            {{ activeTab === 'pending' ? verdictTitle : $t('共 {0} 条变更记录', [recordedChanges.length]) }}
          </strong>
        </div>
        <div class="change-todo-verdict-actions">
          <a-tooltip v-if="!aiMergeDisabled" :title="$t('把当前列表中的结构变更交给 AI 融合建模（本体对象、属性与字段映射）')">
            <a-button size="small" :disabled="aiMergeDisabled" @click="emitAiMerge">
              <AiSparkleIcon /> {{ $t('AI 批量融合（{0}）', [visibleStructureChanges.length]) }} </a-button>
          </a-tooltip>
          <a-button size="small" :loading="loading" @click="$emit('refresh')">
            <ReloadOutlined /> {{ $t('刷新') }} </a-button>
        </div>
      </section>

      <section v-if="activeTab === 'pending' && ontologyPendingChange?.title" class="change-todo-ontology-notice">
        <strong>{{ ontologyPendingChange.title }}</strong>
        <a-button size="small" @click="emit('goto-publish')">{{ $t('去发布') }}</a-button>
      </section>

      <div v-if="tabChanges.length" class="change-todo-toolbar">
        <a-input
          v-model:value="searchText"
          allow-clear
          size="small"
          class="change-todo-search"
          :placeholder="$t('搜索表名、字段或数据来源')"
        >
          <template #prefix><SearchOutlined /></template>
        </a-input>
        <a-select
          v-model:value="typeFilter"
          size="small"
          class="change-todo-filter"
          :options="typeOptions"
        />
      </div>

      <a-button v-if="scopeIds.length" type="link" size="small" @click="emit('clear-scope')">查看全部变更待办</a-button>
      <a-spin :spinning="loading">
        <section v-for="group in visibleRenameGroups" :key="group.key" class="change-todo-rename-review">
          <strong>{{ $t('「{0}」表可能发生了字段改名', [group.table]) }}</strong>
          <p v-if="group.added[0].datasourceName">{{ group.added[0].datasourceName }}</p>
          <p>{{ $t('移除：{0}；新增：{1}', [renameFieldNames(group.removed), renameFieldNames(group.added)]) }}</p>
          <p>{{ $t('如果同一列数据只是换了名字，可以把对应的两条变更合并为一条改名提案，供后续复核映射。') }}</p>
          <div class="change-todo-rename-actions">
            <a-button v-for="change in group.added" :key="change.id" size="small" @click="openRenameReview(group, change)">
              {{ group.added.length === 1 ? $t('核对原字段与新字段') : $t('核对新字段 {0}', [change.fieldName]) }}
            </a-button>
            <a-button size="small" type="text" @click="dismissRenameReview(group.key)">
              {{ group.added.length + group.removed.length === 2 ? $t('按两条变更处理') : $t('按原变更分别处理') }}
            </a-button>
          </div>
        </section>
        <div v-if="visibleChanges.length" class="change-todo-list">
          <article
            v-for="change in visibleChanges"
            :key="change.id"
            class="change-todo-row"
            @click="openDetail(change)"
          >
            <div class="change-todo-main">
              <div class="change-todo-head">
                <strong>{{ isDataBatch(change) ? $t('数据变更') : change.change }}</strong>
                <span v-if="isDataBatch(change) && change.batchRowCount > 0">
                  {{ $t('（约 {0} 行）', [change.batchRowCount]) }}
                </span>
                <span v-else-if="!isDataBatch(change) && resourcePath(change)" class="change-todo-resource" :title="resourcePath(change)">
                  {{ resourcePath(change) }}
                </span>
                <span v-if="change.severity === 'high'" class="change-todo-chip change-todo-chip--danger">{{ $t('高风险') }}</span>
                <span v-if="isBlocked(change)" class="change-todo-chip change-todo-chip--danger">{{ $t('处理被阻断') }}</span>
                <span v-else-if="isStale(change)" class="change-todo-chip change-todo-chip--stale">{{ $t('版本已过期') }}</span>
                <span v-else-if="change.status && change.status !== $t('待确认')" class="change-todo-chip" :class="'change-todo-chip--' + changeStatusTone(change)">
                  {{ change.status }}
                </span>
              </div>
              <div class="change-todo-meta">
                <span class="change-todo-resource" :title="sourceContext(change)">{{ sourceContext(change) }}</span>
              </div>
            </div>
            <div class="change-todo-actions">
              <a-tooltip v-if="sourcePaths.has(String(change.id))" title="在资源树中定位">
                <a-button type="text" size="small" @click.stop="emit('locate-source', change)">{{ $t('定位') }}</a-button>
              </a-tooltip>
              <a-button size="small" @click.stop="openDetail(change)">{{ activeTab === 'records' ? $t('查看') : $t('处理') }}</a-button>
            </div>
          </article>
        </div>
        <div v-else class="change-todo-empty">
          {{ tabChanges.length ? $t('没有符合当前筛选条件的变更。') : (activeTab === 'records' ? $t('暂无数据来源变更记录。') : $t('当前没有待处理的数据来源变更。')) }}
        </div>
      </a-spin>
    </div>

    <WorkbenchSourceChangeDetailDrawer
      v-model:open="detailOpen"
      :project-id="projectId"
      :change="selectedChange"
      :rename-review-ids="renameReviewIds"
      @changed="$emit('changed')"
    />

  </a-modal>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { ReloadOutlined, SearchOutlined } from '@ant-design/icons-vue'
import AiSparkleIcon from '@/components/icons/AiSparkleIcon.vue'
import WorkbenchSegmentedTabs from './components/WorkbenchSegmentedTabs.vue'
import { changeStatusTone, isDataBatchChange as isDataBatch, isPendingChange } from './changePresentation'
import { groupPossibleColumnRenames } from './sourceChangeRenameReview'
import WorkbenchSourceChangeDetailDrawer from './WorkbenchSourceChangeDetailDrawer.vue'
import { t } from '@/i18n'

const props = defineProps({
  open: { type: Boolean, default: false },
  initialTab: { type: String, default: 'pending' },
  changes: { type: Array, default: () => [] },
  projectId: { type: Number, default: 0 },
  loading: { type: Boolean, default: false },
  scopeIds: { type: Array, default: () => [] },
  sourcePaths: { type: Map, default: () => new Map() },
  // 本体侧「未发布结构变更」提示（标题来自治理待办 ontology_pending_publish）
  ontologyPendingChange: { type: Object, default: null },
})

const emit = defineEmits(['update:open', 'refresh', 'changed', 'ai-merge', 'goto-publish', 'clear-scope', 'locate-source'])

const searchText = ref('')
const typeFilter = ref('all')
const selectedChange = ref(null)
const renameReviewIds = ref([])
const dismissedRenameGroups = ref(new Set())
const detailOpen = computed({
  get: () => Boolean(selectedChange.value),
  set: value => {
    if (value) return
    selectedChange.value = null
    renameReviewIds.value = []
  },
})

const typeOptions = [
  { value: 'all', label: t('全部类型') },
  { value: 'structure', label: t('结构变更') },
  { value: 'data', label: t('数据变更') },
]

// 待处理 = 尚未结案的变更（结构提案未确认/未应用、数据批次未确认），口径统一在 changePresentation
const pendingChanges = computed(() => props.changes.filter(isPendingChange))
const recordedChanges = computed(() => props.changes.filter(change => !isPendingChange(change)))
const activeTab = ref('pending')
const changeTabs = computed(() => [
  { key: 'pending', label: t('待处理'), count: pendingChanges.value.length || undefined },
  { key: 'records', label: t('变更记录') },
])
const tabChanges = computed(() => activeTab.value === 'records' ? recordedChanges.value : pendingChanges.value)

const highCount = computed(() => pendingChanges.value.filter(change => change?.severity === 'high').length)

const visibleChanges = computed(() => {
  const search = searchText.value.trim().toLowerCase()
  const scope = new Set(props.scopeIds)
  return tabChanges.value.filter(change => {
    if (scope.size && !scope.has(String(change.id))) return false
    if (typeFilter.value === 'structure' && change.category !== '结构变更') return false
    if (typeFilter.value === 'data' && change.category !== '数据变更') return false
    if (search) {
      const haystack = [change.title, change.summary, change.tableName, change.fieldName, change.datasourceName]
        .filter(Boolean)
        .join(' ')
        .toLowerCase()
      if (!haystack.includes(search)) return false
    }
    return true
  })
})

const visibleRenameGroups = computed(() => {
  if (activeTab.value !== 'pending') return []
  const visibleIds = new Set(visibleChanges.value.map(change => String(change.id)))
  return groupPossibleColumnRenames(pendingChanges.value).filter(group => (
    !dismissedRenameGroups.value.has(group.key)
    && [...group.added, ...group.removed].some(change => visibleIds.has(String(change.id)))
  ))
})

function renameFieldNames(changes) {
  return changes.map(change => rawRow(change).column_name).join('、')
}

function openRenameReview(group, change) {
  renameReviewIds.value = group.removed.map(removed => String(removed.id))
  selectedChange.value = change
}

function dismissRenameReview(key) {
  dismissedRenameGroups.value.add(key)
}

watch(() => props.projectId, () => dismissedRenameGroups.value.clear())

const verdictTone = computed(() => {
  if (highCount.value > 0) return 'change-todo-verdict--danger'
  if (pendingChanges.value.length) return 'change-todo-verdict--warning'
  // 两侧都没有待处理项时不应显示成"告警"（2026-09-18 用户反馈：顶部通栏的黄色边框不符合本系统风格）
  return 'change-todo-verdict--calm'
})
const verdictTitle = computed(() => {
  const total = pendingChanges.value.length
  if (highCount.value > 0) return t('变更待办：共 {0} 条，其中 {1} 条高风险', [total, highCount.value])
  return t('变更待办：共 {0} 条待处理', [total])
})
function openDetail(change) {
  renameReviewIds.value = []
  selectedChange.value = change
}

watch([() => props.open, () => props.initialTab], ([open, tab]) => {
  if (!open) return
  searchText.value = ''
  typeFilter.value = 'all'
  activeTab.value = tab
})

function resourcePath(change) {
  return [change.tableName, change.fieldName].filter(Boolean).join('.')
}

function sourceContext(change) {
  const source = change.datasourceName || t('数据来源')
  return isDataBatch(change) && change.batchTableText ? `${source} / ${change.batchTableText}` : source
}

function rawRow(change = {}) {
  return change?.raw || change || {}
}

function isBlocked(change = {}) {
  const raw = rawRow(change)
  return ['block', 'blocked'].includes(String(raw.policy_decision || raw.status || '').toLowerCase())
    || String(raw.impact_status || '').toLowerCase() === 'blocking'
}

function isStale(change = {}) {
  const raw = rawRow(change)
  if (isBlocked(change)) return false
  if (['stale', 'expired'].includes(String(raw.status || '').toLowerCase())) return true
  const impact = raw.impact_payload || raw.impact || {}
  return (impact.release_candidates || impact.stale_candidates || []).some(item => ['stale', 'expired'].includes(String(item?.status || '').toLowerCase()))
}

// AI 融合入口：当前列表（含筛选）中的结构变更提案
const visibleStructureChanges = computed(() => visibleChanges.value.filter(change => (
  change.category === '结构变更' && !isDataBatch(change)
)))
const aiMergeDisabled = computed(() => activeTab.value !== 'pending' || visibleStructureChanges.value.length === 0)

function emitAiMerge() {
  if (aiMergeDisabled.value) return
  emit('ai-merge', visibleStructureChanges.value.map(change => String(change.id)).filter(Boolean))
}
</script>

<style scoped>
.change-todo-title {
  min-width: 0;
  display: flex;
  align-items: baseline;
  gap: 10px;
}

.change-todo-title strong {
  color: #0f172a;
  font-size: 16px;
}

.change-todo-tab-row {
  display: flex;
  justify-content: center;
  margin-bottom: 12px;
}

.change-todo-body {
  max-height: calc(88vh - 120px);
  overflow: auto;
  padding: 4px 2px;
}

.change-todo-verdict {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  margin-bottom: 10px;
  padding: 10px 12px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #fff;
}

/* 语气只靠底色 + 情况圆点分层，不用彩色边框（用户明确要求去掉黄色边框，统一走系统中性边框） */
.change-todo-verdict--danger { background: #fef2f2; }
.change-todo-verdict--warning { background: #f8fafc; }
.change-todo-verdict--calm { background: #fff; }

.change-todo-verdict-dot {
  width: 8px;
  height: 8px;
  flex: 0 0 auto;
  display: inline-block;
  margin-right: 6px;
  border-radius: 50%;
  background: #ef4444;
}

.change-todo-verdict-copy {
  min-width: 0;
  display: grid;
  gap: 2px;
}

.change-todo-verdict-copy strong {
  color: #0f172a;
  font-size: 13px;
  line-height: 20px;
}

.change-todo-verdict-copy span {
  color: #64748b;
  font-size: 12px;
  line-height: 18px;
}

.change-todo-toolbar {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 8px;
}

/* 本体未发布结构变更提示：用底色+圆角卡片区分层级（中性边框，不做彩色边框/左侧竖条） */
.change-todo-ontology-notice {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  margin-bottom: 10px;
  padding: 10px 12px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #eff6ff;
}

.change-todo-search { width: 260px; }
.change-todo-filter { width: 130px; }

.change-todo-rename-review {
  display: grid;
  gap: 5px;
  margin-bottom: 8px;
  padding: 10px 12px;
  border-radius: 8px;
  background: #f5f7ff;
  font-size: 13px;
  overflow-wrap: anywhere;
}
.change-todo-rename-review p { margin: 0; color: #475569; }
.change-todo-rename-actions { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 3px; }

.change-todo-list {
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  overflow: hidden;
}

.change-todo-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  align-items: center;
  gap: 8px 12px;
  padding: 9px 12px;
  background: #fff;
  cursor: pointer;
}

.change-todo-row + .change-todo-row { border-top: 1px solid #e2e8f0; }
.change-todo-row:hover,
.change-todo-row:focus-within { background: #f8fafc; }

.change-todo-main {
  min-width: 0;
  display: grid;
  gap: 2px;
}

.change-todo-head,
.change-todo-meta {
  min-width: 0;
  display: flex;
  align-items: baseline;
  gap: 6px;
  color: #475569;
  font-size: 12px;
  line-height: 18px;
}

.change-todo-head {
  flex-wrap: wrap;
  row-gap: 4px;
}

.change-todo-head strong {
  color: #0f172a;
  font-size: 13px;
}

.change-todo-resource {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.change-todo-chip {
  flex-shrink: 0;
  padding: 1px 7px;
  border-radius: 999px;
  background: #f1f5f9;
  color: #475569;
  font-size: 11px;
  line-height: 16px;
}

.change-todo-chip--success { background: #dcfce7; color: #15803d; }
.change-todo-chip--warning { background: #fff7ed; color: #c2410c; }
.change-todo-chip--danger { background: #fee2e2; color: #b91c1c; }
.change-todo-chip--neutral { background: #f1f5f9; color: #64748b; }
.change-todo-chip--stale { background: #fef3c7; color: #b45309; }

.change-todo-actions {
  display: flex;
  justify-content: flex-end;
  gap: 4px;
}

.change-todo-verdict,
.change-todo-verdict-actions {
  flex-wrap: wrap;
}

.change-todo-verdict-actions {
  display: flex;
  gap: 4px;
}

@media (max-width: 480px) {
  .change-todo-row { grid-template-columns: minmax(0, 1fr); }
  .change-todo-search { max-width: 100%; }
}

.change-todo-empty {
  display: grid;
  min-height: 220px;
  place-items: center;
  color: #64748b;
  font-size: 12px;
}
</style>
