<template>
  <!-- 用户 2026-10-10：**支持 embedded（嵌入「本体发布」弹框的顶级 TAB「版本与发布」）**。
       嵌入时不套 a-modal 外壳，只渲染内部内容；外壳、顶级 TAB 与底部操作条由
       WorkbenchGovernanceTodoCenter（宿主）提供，避免两个弹框互相指路却只有一边有入口。 -->
  <component
    :is="embedded ? 'div' : AModal"
    v-bind="embedded
      ? { class: 'governance-modal-embedded' }
      : {
        open,
        width: 'min(1120px, calc(100vw - 48px))',
        footer: null,
        destroyOnClose: false,
        wrapClassName: 'workbench-governance-modal',
      }"
    @update:open="$emit('update:open', $event)"
  >
    <template v-if="!embedded" #title>
      <div class="governance-modal-title">
        <strong>{{ $t('版本与发布') }}</strong>
        <span>{{ $t('草稿、待提交版本、发布检查与版本历史') }}</span>
      </div>
    </template>
    <section class="governance-modal-shell">
      <div v-if="loading" class="governance-loading-skeleton" :aria-label="$t('正在加载治理信息')">
        <div class="governance-skeleton-toolbar">
          <span class="governance-skeleton-block governance-skeleton-block--short" />
          <span class="governance-skeleton-block governance-skeleton-block--medium" />
          <span class="governance-skeleton-block governance-skeleton-block--wide" />
        </div>
        <div class="governance-skeleton-tabs">
          <span v-for="item in 3" :key="item" class="governance-skeleton-tab" />
        </div>
        <div class="governance-skeleton-content">
          <span class="governance-skeleton-block governance-skeleton-block--title" />
          <span class="governance-skeleton-block governance-skeleton-block--line" />
          <div class="governance-skeleton-columns">
            <div v-for="column in 2" :key="column" class="governance-skeleton-column">
              <span v-for="row in 5" :key="row" class="governance-skeleton-row" />
            </div>
          </div>
        </div>
      </div>
      <div v-else-if="error" class="governance-state-panel governance-state-panel--error">
        <span>{{ $t('治理信息加载失败：\u007b0\u007d', [error]) }}</span>
        <a-button size="small" @click="$emit('retry')">{{ $t('重新加载') }}</a-button>
      </div>
      <div v-if="!loading && !embedded" class="drawer-status-left">
        <!-- 发布状态：与治理待办中心同一事实源（stats.can_publish），一眼可见能否发布；
             发布动作不在此重复：由下方「草稿状态」的创建待提交版本入口承接 -->
        <div :class="['governance-publish-status', publishStatusTone]">
          <component :is="publishStatusIcon" class="governance-publish-status__icon" />
          <span class="governance-publish-status__label">{{ publishStatusLabel }}</span>
          <span v-if="publishBlockingCount > 0" class="governance-publish-status__count">{{ publishBlockingCount }}</span>
          <a-button
            v-if="!publishReady && !publishPendingVersion"
            size="small"
            type="text"
            @click="$emit('open-todos')"
          > {{ $t('查看待办') }} </a-button>
        </div>
        <div class="governance-stage-line">
          <span>{{ $t('当前阶段') }}</span>
          <strong>{{ ontologyDraftStateLabel }}</strong>
          <i aria-hidden="true">·</i>
          <span>{{ $t('最近已固化') }}</span>
          <strong>{{ ontologyVersionLabel === '未发布' ? $t('尚未固化') : ontologyVersionLabel }}</strong>
        </div>
      </div>
      <a-tabs
        v-if="!loading"
        :active-key="activeTab"
        class="governance-tabs"
        @change="$emit('open-tab', $event)"
      >
        <a-tab-pane
          v-for="tab in tabs"
          :key="tab.key"
        >
          <template #tab>
            <span class="governance-tab-label">
              <strong>
                {{ tab.label }}
                <a-badge
                  v-if="tabBadge(tab.key)?.count"
                  :count="tabBadge(tab.key).count"
                  :overflow-count="99"
                  size="small"
                />
                <span
                  v-else-if="tabBadge(tab.key)?.state"
                  :class="['governance-tab-state', `governance-tab-state--${tabBadge(tab.key).tone}`]"
                >
                  {{ tabBadge(tab.key).text }}
                </span>
              </strong>
              <small v-if="tab.description">{{ tab.description }}</small>
            </span>
          </template>
        </a-tab-pane>
      </a-tabs>
      <div v-if="!loading && !error" class="drawer-body">
      <div
        v-for="section in sections"
        :key="section.title"
        class="drawer-section"
        :class="`drawer-section-${section.type}`"
      >
        <div
          v-if="section.type !== 'version-history'"
          class="drawer-section-head"
        >
          <strong>{{ section.title }}</strong>
          <span v-if="section.description" class="drawer-section-description">{{ section.description }}</span>
          <div
            v-if="section.actions?.length"
            class="drawer-section-actions"
          >
            <a-button
              v-for="action in section.actions"
              :key="action.label"
              :size="action.type === 'primary' ? 'middle' : 'small'"
              :type="action.type || 'default'"
              @click="$emit('section-action', action)"
            >
              {{ action.label }}
            </a-button>
          </div>
        </div>

        <div
          v-if="section.type === 'info'"
          class="drawer-info-grid"
        >
          <div
            v-for="item in section.items"
            :key="item.label"
            class="drawer-info-item"
          >
            <span>{{ item.label }}</span>
            <strong :class="item.tone ? `drawer-info-value--${item.tone}` : ''">{{ item.value }}</strong>
          </div>
        </div>

        <div
          v-else-if="section.type === 'stats'"
          class="drawer-stat-grid"
        >
          <div
            v-for="item in section.items"
            :key="item.label"
            class="drawer-stat-item"
          >
            <strong>{{ item.value }}</strong>
            <span>{{ item.label }}</span>
          </div>
        </div>

        <div
          v-else-if="section.type === 'change-summary'"
          class="drawer-change-summary"
        >
          <div
            v-if="!section.hasChanges"
            class="drawer-change-empty"
          >
            <CheckCircleFilled />
            <span>{{ section.emptyText || $t('暂无变更') }}</span>
          </div>
          <ul
            v-else
            class="drawer-change-list"
          >
            <li
              v-for="item in section.items"
              :key="item.key"
              class="drawer-change-item"
              :class="{ 'is-changed': item.tone === 'changed' }"
            >
              <span class="drawer-change-dot" aria-hidden="true" />
              <span class="drawer-change-label">{{ item.label }}</span>
              <span class="drawer-change-value">{{ item.value }}</span>
            </li>
          </ul>
        </div>

        <WorkbenchSectionTable
          v-else-if="section.type === 'table'"
          :rows="section.rows"
          :columns="section.columns"
          :row-actions="section.rowActions"
          @row-action="(action, row) => $emit('row-action', section, action, row)"
        />

        <div
          v-else-if="section.type === 'validation-step-list'"
          class="drawer-validation-steps"
        >
          <div
            v-for="row in section.rows"
            :key="row.key || row.source"
            class="validation-step-row"
          >
            <div class="validation-step-summary">
              <span>{{ row.source }}</span>
              <strong>{{ row.output }}</strong>
              <em :class="row.status === '通过' ? 'is-pass' : 'is-warn'">{{ row.status }}</em>
            </div>
            <div class="validation-step-chain">
              <div
                v-for="step in row.stepOutputs"
                :key="`${row.key}-${step.nodeKey}`"
                class="validation-step-card"
                :class="step.status === '通过' ? 'is-pass' : step.status === '跳过' ? 'is-skip' : 'is-warn'"
              >
                <span>{{ step.title }}</span>
                <strong>{{ step.value }}</strong>
                <small>{{ step.message || step.status }}</small>
              </div>
            </div>
            <div
              v-if="row.failedNodeKey || row.status !== '通过'"
              class="validation-step-actions"
            >
              <a-button
                v-for="action in section.rowActions"
                :key="action.key"
                size="small"
                @click="$emit('row-action', section, action, row)"
              >
                {{ action.label }}
              </a-button>
            </div>
          </div>
        </div>

        <div
          v-else-if="section.type === 'version-history'"
          class="ontology-version-history"
        >
          <div class="version-history-head">
            <div>
              <strong>{{ section.title || $t('版本历史') }}</strong>
              <span>{{ section.description || $t('查看已固化版本及其变更记录。') }}</span>
            </div>
            <div class="version-history-actions">
              <span v-if="section.inactiveCandidateCount">
                {{ $t('待提交 \u007b0\u007d · 已取消/过期 \u007b1\u007d', [section.activeCandidateCount || 0, section.inactiveCandidateCount]) }}
              </span>
              <span v-else>{{ $t('\u007b0\u007d 项', [section.rows?.length || 0]) }}</span>
              <a-button
                v-for="action in section.actions || []"
                :key="action.key || action.label"
                size="small"
                :type="action.type || 'default'"
                @click="$emit('section-action', action)"
              >
                {{ action.label }}
              </a-button>
            </div>
          </div>
          <div
            v-if="section.rows?.length"
            class="version-history-split"
          >
            <!-- 左栏：紧凑版本列表，相当于左侧 TAB。2026-11-06：按生命周期分组，
                 「待提交」只放当前还能发布的版本；已取消/已过期单独成组，灰色只读。 -->
            <nav class="version-rail" :aria-label="$t('\u007b0\u007d列表', [section.title || $t('版本')])">
              <div
                v-for="group in versionRailGroups"
                :key="group.key"
                class="version-rail-group"
              >
                <span v-if="group.label" class="version-rail-group-label">
                  {{ group.label }}
                  <i>{{ group.rows.length }}</i>
                </span>
                <button
                  v-for="row in group.rows"
                  :key="row.key"
                  type="button"
                  class="version-rail-item"
                  :class="{
                    active: selectedVersionKey === row.key,
                    'is-inactive': row.lifecycleGroup === 'inactive',
                  }"
                  @click="selectedVersionKey = row.key"
                >
                  <strong>{{ row.version }}</strong>
                  <span :class="['version-rail-status', `version-rail-status--${versionRailTone(row)}`]">
                    {{ row.statusShort || row.status }}
                  </span>
                </button>
              </div>
            </nav>
            <!-- 右栏：选中版本的内容与操作 -->
            <div class="version-detail">
              <template v-if="selectedVersion">
                <header class="version-detail-head">
                  <div class="version-detail-title">
                    <strong>{{ selectedVersion.version }}</strong>
                    <span class="version-pill version-pill--status">{{ selectedVersion.statusShort || selectedVersion.status }}</span>
                    <span
                      v-if="selectedVersion.workingCopyChanged"
                      class="version-pill version-pill--stale"
                    >{{ $t('草稿已有新变更') }}</span>
                  </div>
                  <div class="version-detail-actions">
                    <a-button
                      v-for="action in selectedVersion.actions || []"
                      :key="action.key"
                      size="small"
                      :type="action.type || 'default'"
                      :danger="action.danger"
                      @click="$emit('row-action', section, action, selectedVersion)"
                    >
                      {{ action.label }}
                    </a-button>
                  </div>
                </header>

                <p
                  v-if="selectedVersion.lifecycleGroup !== 'inactive'"
                  class="version-detail-summary"
                >{{ selectedVersion.summary || selectedVersion.description || $t('未填写版本说明') }}</p>

                <div
                  v-if="selectedVersion.facts?.length"
                  class="version-detail-facts"
                >
                  <span
                    v-for="fact in selectedVersion.facts"
                    :key="fact.label"
                    class="version-fact-chip"
                  >
                    <em>{{ fact.label }}</em>{{ fact.value }}
                  </span>
                </div>

                <div class="version-detail-meta">
                  <span>{{ selectedVersion.createdAt || '-' }}</span>
                  <span v-if="selectedVersion.createdBy">{{ selectedVersion.createdBy }}</span>
                </div>

                <section
                  v-if="selectedVersion.rowType === 'release-candidate'"
                  class="version-candidate-validation"
                >
                  <template v-if="selectedVersion.lifecycleStatus === 'active'">
                    <details :key="selectedVersion.key" @toggle="$event.target.open && $emit('view-candidate-check', selectedVersion.candidateId)">
                      <summary>{{ $t('查看该版本的发布检查记录') }}</summary>
                      <p v-if="selectedVersion.validationError" class="version-publish-check-state">{{ selectedVersion.validationError }}</p>
                      <p v-else-if="!selectedVersion.validationDetailsReady">{{ $t('检查记录准备中') }}</p>
                      <p v-else-if="!selectedVersion.validationProblems.length">{{ $t('该版本检查通过。') }}</p>
                    <div v-else class="version-publish-check-list">
                      <article v-for="item in selectedVersion.validationProblems" :key="item.id" class="version-publish-check-item">
                        <div class="version-publish-check-item__copy">
                          <div class="version-publish-check-item__head">
                            <strong>{{ item.title }}</strong>
                            <span :class="['version-publish-check-item__tag', item.blocks_version_publish ? 'is-blocking' : 'is-advice']">
                              {{ item.blocks_version_publish ? $t('阻断版本发布') : item.blocks_data_sync ? $t('影响数据同步') : $t('提示') }}
                            </span>
                          </div>
                          <p>{{ item.detail || item.fact }}</p>
                          <p v-if="item.recommendation">{{ item.recommendation }}</p>
                        </div>
                        <a-button size="small" @click="$emit('ai-handle-finding', item)">{{ $t('AI 处理') }}</a-button>
                      </article>
                    </div>
                    </details>
                  </template>

                  <!-- 已取消 / 已过期：不再展示历史校验 findings（它们不代表当前草稿），
                       只说明版本状态与唯一有效下一步，避免把过期清单误当发布检查。 -->
                  <div v-else class="version-lifecycle-notice">
                    <strong>
                      {{ selectedVersion.lifecycleStatus === 'cancelled'
                        ? $t('该版本已取消')
                        : $t('该版本已过期') }}
                    </strong>
                    <p>{{ selectedVersion.description }}</p>
                    <div class="version-lifecycle-notice__actions">
                      <a-button size="small" @click="$emit('go-to-publish-check')">
                        {{ $t('查看当前草稿的发布检查') }}
                      </a-button>
                      <a-button
                        size="small"
                        type="primary"
                        @click="$emit('row-action', section, { key: 'create-release-candidate' }, selectedVersion)"
                      >
                        {{ $t('用当前草稿重新创建') }}
                      </a-button>
                    </div>
                  </div>
                </section>
              </template>
              <div
                v-else
                class="version-history-empty"
              >
                {{ section.emptyText || $t('暂无版本记录。完成发布后，这里会展示可追溯的已固化版本。') }}
              </div>
            </div>
          </div>
          <div
            v-else
            class="version-history-empty"
          >
            {{ section.emptyText || $t('暂无版本记录。完成发布后，这里会展示可追溯的已固化版本。') }}
          </div>
        </div>

        <p v-else>
          {{ section.text }}
        </p>
      </div>
      </div>
    </section>
  </component>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { Modal as AModal } from 'ant-design-vue'
import {
  CheckCircleFilled,
  ClockCircleFilled,
  WarningFilled,
} from '@ant-design/icons-vue'
import { phaseLabels } from './releaseCheckState.js'
import WorkbenchSectionTable from './WorkbenchSectionTable.vue'
import { t } from '@/i18n'

const props = defineProps({
  /** 用户 2026-10-10：嵌入「本体发布」弹框的顶级 TAB 时置 true（不套 a-modal 外壳）。 */
  embedded: {
    type: Boolean,
    default: false,
  },
  open: {
    type: Boolean,
    default: false,
  },
  projectId: {
    type: Number,
    default: 0,
  },
  ontologyVersionLabel: {
    type: String,
    default: '',
  },
  ontologyDraftStateLabel: {
    type: String,
    default: '草稿',
  },
  ontologyVersionHint: {
    type: String,
    default: '当前内容是可编辑草稿；提交发布后会形成已固化版本。',
  },
  tabs: {
    type: Array,
    default: () => [],
  },
  activeTab: {
    type: String,
    required: true,
  },
  sections: {
    type: Array,
    default: () => [],
  },
  getTabBadge: {
    type: Function,
    required: true,
  },
  loading: { type: Boolean, default: false },
  error: { type: String, default: '' },
  // 发布状态（与治理待办中心 stats.can_publish 同一事实源）
  publishReady: { type: Boolean, default: false },
  publishBlockingCount: { type: Number, default: 0 },
  publishCandidatePhase: { type: String, default: '' },
  publishPendingVersion: { type: String, default: '' },

})

defineEmits([
  'update:open',
  'open-tab',
  'section-action',
  'row-action',
  'open-version-history',
  'locate-finding',
  'ai-handle-finding',
  'view-candidate-check',
  'retry',
  'open-todos',
  'go-to-publish-check',
])

// ── 发布状态（极简三态：可发布 / 待确认 / 有阻断） ──
const publishStatusTone = computed(() => {
  if (props.publishPendingVersion) {
    if (['blocked', 'failed'].includes(props.publishCandidatePhase)) return 'governance-publish-status--blocked'
    return props.publishCandidatePhase === 'passed' ? 'governance-publish-status--ready' : 'governance-publish-status--pending'
  }
  if (props.publishReady) return 'governance-publish-status--ready'
  return 'governance-publish-status--blocked'
})
const publishStatusIcon = computed(() => {
  if (props.publishPendingVersion) {
    if (['blocked', 'failed'].includes(props.publishCandidatePhase)) return WarningFilled
    return props.publishCandidatePhase === 'passed' ? CheckCircleFilled : ClockCircleFilled
  }
  if (props.publishReady) return CheckCircleFilled
  return WarningFilled
})
const publishStatusLabel = computed(() => {
  if (props.publishPendingVersion) return `${t('待提交版本 {0}', [props.publishPendingVersion])} · ${t(phaseLabels[props.publishCandidatePhase] || phaseLabels.unknown)}`
  if (props.publishReady) return t('工作稿检查通过，待核验候选版本')
  return t('工作稿尚未就绪')
})

// TAB 徽章：getTabBadge 可返回数字（计数徽标）或 { text, tone }（状态徽章，
// 如草稿的「有变更 / 无变更」）。这里归一化成模板可判断的形态。
function tabBadge(tabKey) {
  const badge = props.getTabBadge(tabKey)
  if (!badge) return null
  if (typeof badge === 'object') return { state: true, ...badge }
  return { count: badge }
}

// 版本历史区块：左侧紧凑版本列表 + 右侧选中版本内容
const selectedVersionKey = ref('')

const versionHistorySection = computed(() => (
  props.sections.find(section => section.type === 'version-history') || null
))

const versionRows = computed(() => (versionHistorySection.value?.rows || []))

const selectedVersion = computed(() => (
  versionRows.value.find(row => row.key === selectedVersionKey.value)
  || versionRows.value[0]
  || null
))

// TAB 切换后版本列表整体替换：重置选中到第一条
watch(versionRows, rows => {
  const keys = new Set(rows.map(row => row.key))
  if (selectedVersionKey.value && !keys.has(selectedVersionKey.value)) {
    selectedVersionKey.value = rows[0]?.key || ''
  } else if (!selectedVersionKey.value) {
    selectedVersionKey.value = rows[0]?.key || ''
  }
}, { immediate: true })

function versionRailTone(row = {}) {
  if (row.lifecycleGroup === 'inactive') return 'muted'
  if (row.rowType === 'release-candidate') {
    if (row.validationError || row.releaseQualityStatus === 'blocked' || row.releaseQualityStatus === 'waiver_required') return 'warn'
    return row.validationDetailsReady ? 'pass' : 'muted'
  }
  return ['stale', 'blocked'].includes(String(row.currentEligibility || '').toLowerCase())
    ? 'warn'
    : 'pass'
}

/** 版本左栏分组：待提交 / 已取消·已过期；已固化版本列表没有分组字段时保持单组。 */
const versionRailGroups = computed(() => {
  const rows = versionRows.value
  if (!Array.isArray(rows) || !rows.length) return []
  const pendingRows = rows.filter(row => row.lifecycleGroup === 'pending')
  const inactiveRows = rows.filter(row => row.lifecycleGroup === 'inactive')
  if (!pendingRows.length && !inactiveRows.length) {
    return [{ key: 'all', label: '', rows }]
  }
  return [
    pendingRows.length ? { key: 'pending', label: t('待提交'), rows: pendingRows } : null,
    inactiveRows.length ? { key: 'inactive', label: t('已取消 / 已过期'), rows: inactiveRows } : null,
  ].filter(Boolean)
})

</script>

<style scoped>
.governance-modal-shell {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: min(720px, 78vh);
}

.governance-state-panel {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  min-height: 54px;
  margin: 8px 0;
  padding: 10px 12px;
  border: 1px solid #eef2f7;
  border-radius: 8px;
  background: #f7f8fa;
  color: #475569;
  font-size: 13px;
}

.governance-state-panel--error {
  border-color: #fecaca;
  background: #fff7f7;
  color: #b91c1c;
}

.governance-loading-skeleton {
  display: grid;
  align-content: start;
  gap: 14px;
  min-height: min(650px, 70vh);
  padding: 8px 2px 14px;
}

.governance-skeleton-toolbar,
.governance-skeleton-tabs {
  display: flex;
  align-items: center;
  gap: 12px;
  min-height: 42px;
  padding: 0 2px 12px;
  border-bottom: 1px solid #e2e8f0;
}

.governance-skeleton-tabs {
  align-items: flex-end;
  gap: 24px;
  min-height: 48px;
  padding-bottom: 0;
}

.governance-skeleton-block,
.governance-skeleton-tab,
.governance-skeleton-row {
  display: block;
  border-radius: 5px;
  background: linear-gradient(90deg, #edf1f7 25%, #f7f9fc 37%, #edf1f7 63%);
  background-size: 400% 100%;
  animation: governanceSkeletonShimmer 1.35s ease-in-out infinite;
}

.governance-skeleton-block--short { width: 112px; height: 14px; }
.governance-skeleton-block--medium { width: 164px; height: 14px; }
.governance-skeleton-block--wide { flex: 1 1 auto; height: 14px; }
.governance-skeleton-tab { width: 112px; height: 34px; border-radius: 4px 4px 0 0; }

.governance-skeleton-content {
  display: grid;
  align-content: start;
  gap: 12px;
  min-height: 0;
  padding: 14px;
  border: 1px solid #e2e8f0;
  border-radius: 7px;
  background: #f8fafc;
}

.governance-skeleton-block--title { width: 180px; height: 18px; }
.governance-skeleton-block--line { width: min(560px, 70%); height: 12px; }

.governance-skeleton-columns {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px;
  margin-top: 4px;
}

.governance-skeleton-column {
  display: grid;
  gap: 9px;
  padding: 12px;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  background: #fff;
}

.governance-skeleton-row { width: 100%; height: 34px; }

@keyframes governanceSkeletonShimmer {
  0% { background-position: 100% 0; }
  100% { background-position: -100% 0; }
}

.drawer-status-left {
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 16px;
  padding: 0 2px 10px;
  border-bottom: 1px solid #eef2f7;
}

/* 发布状态药丸：一眼可见能否发布；绿=可发布，琥珀=有阻断，灰=待确认 */
.governance-publish-status {
  flex-shrink: 0;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-height: 28px;
  padding: 0 10px;
  border-radius: 999px;
  font-size: 12px;
}

.governance-publish-status--ready {
  background: #f0fdf4;
  color: #15803d;
}

.governance-publish-status--blocked {
  background: #fffbeb;
  color: #b45309;
}

.governance-publish-status--pending {
  background: #f1f5f9;
  color: #475569;
}

.governance-publish-status__icon {
  font-size: 13px;
}

.governance-publish-status__label {
  font-weight: 600;
}

.governance-publish-status__count {
  min-width: 16px;
  height: 16px;
  padding: 0 5px;
  border-radius: 999px;
  background: rgba(255, 255, 255, .8);
  color: #b45309;
  font-size: 11px;
  font-weight: 600;
  line-height: 16px;
  text-align: center;
}

.governance-stage-line {
  min-width: 0;
  display: inline-flex;
  align-items: baseline;
  gap: 6px;
  color: #64748b;
  font-size: 12px;
  overflow: hidden;
  white-space: nowrap;
}

.governance-stage-line i {
  font-style: normal;
  color: #cbd5e1;
}

.governance-stage-line strong {
  min-width: 0;
  color: #334155;
  font-size: 12px;
  font-weight: 600;
  overflow: hidden;
  text-overflow: ellipsis;
}

.governance-modal-title {
  min-width: 0;
  display: flex;
  align-items: baseline;
  gap: 10px;
}

.governance-modal-title strong {
  color: #0f172a;
  font-size: 16px;
}

.governance-modal-title span {
  color: #64748b;
  font-size: 12px;
  font-weight: 400;
}

.governance-tabs {
  min-height: 0;
}

.governance-tabs :deep(.ant-tabs-nav) {
  margin: 0;
}

.governance-tabs :deep(.ant-tabs-content-holder) {
  display: none;
}

.governance-tab-label {
  position: relative;
  min-width: 112px;
  display: inline-flex;
  align-items: flex-start;
  gap: 2px;
  flex-direction: column;
  padding-right: 12px;
}

/* 徽标挂在 tab 主文字本身的右上方，而不是整个标签容器的右上角 */
.governance-tab-label strong {
  position: relative;
  display: inline-flex;
  align-items: center;
}

.governance-tab-label :deep(.ant-badge) {
  position: absolute;
  top: -5px;
  left: 100%;
  margin-left: 2px;
}

/* 状态徽章（草稿"有变更 / 无变更"）：小药丸，不支持数字计数的 a-badge → 直接写字 */
.governance-tab-state {
  display: inline-flex;
  align-items: center;
  margin-left: 4px;
  padding: 1px 7px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
  line-height: 15px;
  white-space: nowrap;
}

.governance-tab-state--changed {
  color: #b45309;
  background: #fef3c7;
}

.governance-tab-state--clean {
  color: #64748b;
  background: #f1f5f9;
}

.governance-tab-label strong {
  color: inherit;
  font-size: 13px;
  font-weight: 600;
  line-height: 18px;
}

.governance-tab-label small {
  color: #94a3b8;
  font-size: 12px;
  font-weight: 400;
  line-height: 16px;
}

.drawer-body {
  flex: 1 1 auto;
  min-height: 0;
  max-height: calc(82vh - 186px);
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
  padding: 14px;
  overflow: auto;
  background: #f7f8fa;
  animation: drawerBodyIn .16s ease both;
}

:global(.workbench-governance-modal .ant-modal) {
  top: 6vh;
  padding-bottom: 0;
}

:global(.workbench-governance-modal .ant-modal-body) {
  padding-top: 4px;
}

.drawer-section {
  min-width: 0;
  padding: 14px;
  border: 1px solid #eef2f7;
  border-radius: 8px;
  background: #fff;
}

.drawer-section-info,
.drawer-section-stats,
.drawer-section-table,
.drawer-section-validation-step-list,
.drawer-section-version-history,
.drawer-section-change-summary {
  grid-column: 1 / -1;
}

.drawer-section-head {
  min-width: 0;
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
}

.drawer-section-head > strong {
  color: #0f172a;
  font-size: 14px;
  line-height: 20px;
}

.drawer-section-description {
  min-width: 0;
  flex: 1 1 auto;
  color: #64748b;
  font-size: 12px;
  line-height: 20px;
}

.drawer-section-actions {
  flex-shrink: 0;
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

/* 主操作（如「创建待提交版本」）更醒目：加宽 + 加粗，和次要按钮区分层级 */
.drawer-section-actions :deep(.ant-btn-primary) {
  min-width: 116px;
  font-weight: 600;
}

.drawer-section p {
  margin: 8px 0 0;
  color: #64748b;
  line-height: 1.6;
}

.drawer-info-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px 12px;
  margin-top: 10px;
}

.drawer-info-item {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

/* 单个条目（如「草稿状态」的状态行）占满整行，横向排布、收敛空白 */
.drawer-info-item:only-child {
  grid-column: 1 / -1;
  flex-direction: row;
  align-items: center;
  gap: 12px;
  padding: 9px 12px;
  border: 1px solid #eef2f7;
  border-radius: 6px;
  background: #f8fafc;
}

.drawer-info-item span,
.drawer-stat-item span {
  color: #64748b;
  font-size: 12px;
}

.drawer-info-item:only-child span {
  flex-shrink: 0;
  color: #475569;
  font-weight: 500;
}

.drawer-info-item strong {
  min-width: 0;
  color: #1e293b;
  font-size: 13px;
  font-weight: 600;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.drawer-info-item:only-child strong {
  flex: 1 1 auto;
  text-align: right;
  white-space: normal;
  overflow-wrap: anywhere;
}

.drawer-info-value--changed { color: #b45309; }
.drawer-info-value--clean { color: #15803d; }

.drawer-validation-steps {
  display: grid;
  gap: 10px;
  margin-top: 10px;
}

.validation-step-row {
  display: grid;
  gap: 8px;
  padding: 10px;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  background: #f8fafc;
}

.validation-step-summary {
  display: grid;
  grid-template-columns: minmax(0, 1.1fr) minmax(0, 1.4fr) auto;
  gap: 10px;
  align-items: center;
}

.validation-step-summary span,
.validation-step-summary strong {
  min-width: 0;
  overflow-wrap: anywhere;
}

.validation-step-summary span {
  color: #64748b;
}

.validation-step-summary strong {
  color: #0f172a;
  font-weight: 600;
}

.validation-step-summary em {
  min-width: 48px;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 12px;
  font-style: normal;
  text-align: center;
}

.validation-step-summary em.is-pass {
  color: #047857;
  background: #d1fae5;
}

.validation-step-summary em.is-warn {
  color: #b45309;
  background: #fef3c7;
}

.validation-step-chain {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 8px;
}

.validation-step-card {
  min-width: 0;
  display: grid;
  gap: 3px;
  padding: 8px;
  border: 1px solid #dbeafe;
  border-radius: 6px;
  background: #fff;
}

.validation-step-card.is-pass {
  border-color: #bbf7d0;
}

.validation-step-card.is-skip {
  border-color: #e2e8f0;
  background: #f8fafc;
}

.validation-step-card.is-warn {
  border-color: #fed7aa;
  background: #fff7ed;
}

.validation-step-card span {
  color: #475569;
  font-size: 12px;
}

.validation-step-card strong {
  min-width: 0;
  color: #0f172a;
  font-size: 13px;
  font-weight: 600;
  overflow-wrap: anywhere;
}

.validation-step-card small {
  color: #64748b;
}

.validation-step-actions {
  display: inline-flex;
  flex-wrap: wrap;
  gap: 6px;
}

.drawer-stat-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
  margin-top: 10px;
}

.drawer-stat-item {
  min-width: 0;
  padding: 8px;
  border-radius: 6px;
  background: #f8fafc;
}

.drawer-stat-item strong {
  display: block;
  color: #1e293b;
  font-size: 15px;
  font-weight: 600;
  line-height: 20px;
}

.drawer-change-summary {
  min-width: 0;
  margin-top: 10px;
}

.drawer-change-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: grid;
  gap: 6px;
}

.drawer-change-item {
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 8px 12px;
  border: 1px solid #eef2f7;
  border-radius: 6px;
  background: #f8fafc;
}

.drawer-change-item.is-changed {
  border-color: #fde68a;
  background: #fffbf3;
}

.drawer-change-dot {
  width: 6px;
  height: 6px;
  flex-shrink: 0;
  border-radius: 50%;
  background: #cbd5e1;
}

.drawer-change-item.is-changed .drawer-change-dot {
  background: #f59e0b;
}

.drawer-change-label {
  color: #475569;
  font-size: 12px;
  font-weight: 600;
  white-space: nowrap;
}

.drawer-change-value {
  min-width: 0;
  margin-left: auto;
  color: #64748b;
  font-size: 12px;
  text-align: right;
}

.drawer-change-item.is-changed .drawer-change-value {
  color: #b45309;
}

.drawer-change-empty {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 2px;
  color: #64748b;
  font-size: 12px;
}

.drawer-change-empty :deep(.anticon) {
  color: #16a34a;
}

.ontology-version-history {
  display: grid;
  gap: 10px;
  margin-top: 10px;
}

.version-history-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}

.version-history-head div {
  min-width: 0;
  display: grid;
  gap: 2px;
}

.version-history-head strong {
  color: #0f172a;
  font-size: 14px;
}

.version-history-head span {
  color: #64748b;
  font-size: 12px;
}

.version-history-actions {
  display: inline-flex;
  align-items: center;
  justify-content: flex-end;
  gap: 6px;
  white-space: nowrap;
}

.version-history-actions > span {
  color: #64748b;
  font-size: 12px;
}

.version-history-split {
  min-width: 0;
  display: grid;
  grid-template-columns: 200px minmax(0, 1fr);
  gap: 12px;
  align-items: start;
}

/* 左栏：紧凑版本列表，充当左侧 TAB */
.version-rail {
  min-width: 0;
  display: grid;
  align-content: start;
  gap: 4px;
  max-height: calc(82vh - 320px);
  padding: 6px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #f8fafc;
  overflow-y: auto;
}

.version-rail-item {
  min-width: 0;
  display: grid;
  gap: 3px;
  padding: 7px 10px;
  border: 1px solid transparent;
  border-radius: 6px;
  background: transparent;
  color: inherit;
  cursor: pointer;
  font: inherit;
  text-align: left;
}

.version-rail-item:hover {
  background: #f1f5f9;
}

.version-rail-item.active {
  border-color: #c7d2fe;
  background: #eef2ff;
}

.version-rail-item strong {
  min-width: 0;
  color: #1e293b;
  font-size: 13px;
  font-weight: 600;
  line-height: 18px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.version-rail-item.active strong {
  color: #3730a3;
}

.version-rail-status {
  justify-self: start;
  max-width: 100%;
  padding: 1px 8px;
  border-radius: 999px;
  font-size: 11px;
  line-height: 16px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.version-rail-status--pass {
  background: #dcfce7;
  color: #047857;
}

.version-rail-status--warn {
  background: #fef3c7;
  color: #b45309;
}

/* 版本左栏分组：待提交 / 已取消·已过期（2026-11-06） */
.version-rail-group {
  display: grid;
  gap: 4px;
}

.version-rail-group + .version-rail-group {
  margin-top: 6px;
  padding-top: 6px;
  border-top: 1px solid #e8edf4;
}

.version-rail-group-label {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  padding: 0 4px 2px;
  color: #94a3b8;
  font-size: 11px;
  font-weight: 600;
  line-height: 16px;
}

.version-rail-group-label i {
  min-width: 16px;
  padding: 0 5px;
  border-radius: 999px;
  background: #eef2f7;
  color: #64748b;
  font-size: 10px;
  font-style: normal;
  font-weight: 600;
  line-height: 16px;
  text-align: center;
}

.version-rail-item.is-inactive strong {
  color: #64748b;
  font-weight: 500;
}

.version-rail-status--muted {
  background: #f1f5f9;
  color: #64748b;
}

/* 右栏：选中版本内容 —— 统一为一张轻量卡片，去掉层层嵌套的方块 */
.version-detail {
  min-width: 0;
  display: grid;
  align-content: start;
  gap: 10px;
  padding: 14px 16px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: #fff;
}

.version-detail-head {
  min-width: 0;
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}

.version-detail-title {
  min-width: 0;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.version-detail-title strong {
  color: #312e81;
  font-size: 15px;
  font-weight: 650;
}

.version-detail-actions {
  flex-shrink: 0;
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 6px;
}

.version-pill {
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
  line-height: 16px;
}

.version-pill--status {
  background: #eef2ff;
  color: #4338ca;
}

.version-pill--stale {
  background: #fef3c7;
  color: #b45309;
}

.version-detail-summary {
  margin: 0;
  color: #334155;
  font-size: 12px;
  line-height: 1.6;
  overflow-wrap: anywhere;
}

.version-detail-facts {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.version-fact-chip {
  display: inline-flex;
  align-items: baseline;
  gap: 4px;
  padding: 3px 9px;
  border-radius: 999px;
  background: #f8fafc;
  color: #475569;
  font-size: 12px;
  line-height: 18px;
}

.version-fact-chip em {
  font-style: normal;
  color: #94a3b8;
  font-size: 11px;
}

.version-detail-meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  color: #94a3b8;
  font-size: 12px;
}

.version-candidate-validation {
  min-width: 0;
  padding-top: 10px;
  border-top: 1px solid #eef2f7;
}

.version-candidate-validation__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 8px;
}

.version-candidate-validation__head > div {
  min-width: 0;
  display: grid;
  gap: 2px;
}

.version-candidate-validation__head strong {
  color: #1e293b;
  font-size: 13px;
  line-height: 18px;
}

.version-candidate-validation__head span {
  color: #64748b;
  font-size: 12px;
  line-height: 16px;
}

.version-candidate-validation__consistency {
  color: #64748b;
}

/* 待提交版本 = 「发布检查」同一份实时清单（2026-11-06 用户拍板） */
.version-publish-check-list {
  display: grid;
  gap: 8px;
}

.version-publish-check-item {
  min-width: 0;
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 10px 12px;
  border: 1px solid #eef2f7;
  border-radius: 8px;
  background: #fff;
}

.version-publish-check-item__index {
  flex: none;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 18px;
  height: 18px;
  border-radius: 5px;
  background: #f1f5f9;
  color: #64748b;
  font-size: 11px;
  font-weight: 600;
  line-height: 1;
}

.version-publish-check-item__copy {
  min-width: 0;
  flex: 1 1 auto;
  display: grid;
  gap: 4px;
}

.version-publish-check-item__head {
  min-width: 0;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.version-publish-check-item__head strong {
  min-width: 0;
  color: #0f172a;
  font-size: 13px;
  font-weight: 600;
  line-height: 18px;
  overflow-wrap: anywhere;
}

.version-publish-check-item__kind {
  padding: 0 6px;
  border-radius: 999px;
  background: #f1f5f9;
  color: #475569;
  font-size: 10px;
  line-height: 16px;
}

.version-publish-check-item__tag {
  padding: 0 6px;
  border-radius: 999px;
  font-size: 10px;
  font-weight: 600;
  line-height: 16px;
}

.version-publish-check-item__tag.is-blocking {
  background: #fef2f2;
  color: #b91c1c;
}

.version-publish-check-item__tag.is-advice {
  background: #f8fafc;
  color: #64748b;
}

.version-publish-check-item__detail {
  margin: 0;
  color: #64748b;
  font-size: 12px;
  line-height: 1.55;
  overflow-wrap: anywhere;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.version-publish-check-state {
  padding: 16px;
  border: 1px dashed #cbd5e1;
  border-radius: 8px;
  background: #f8fafc;
  color: #64748b;
  font-size: 12px;
  text-align: center;
}

.version-publish-check-note {
  margin: 8px 0 0;
  color: #94a3b8;
  font-size: 11px;
  line-height: 16px;
}

/* 已取消 / 已过期版本：只说明状态与下一步，不再展示过期问题清单 */
.version-lifecycle-notice {
  display: grid;
  gap: 8px;
  padding: 14px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #f8fafc;
}

.version-lifecycle-notice strong {
  color: #334155;
  font-size: 13px;
  line-height: 18px;
}

.version-lifecycle-notice p {
  margin: 0;
  color: #64748b;
  font-size: 12px;
  line-height: 1.6;
  overflow-wrap: anywhere;
}

.version-lifecycle-notice__actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 2px;
}

.version-history-empty {
  padding: 18px;
  text-align: center;
  border: 1px dashed #cbd5e1;
  border-radius: 8px;
  background: #fff;
  color: #64748b;
  font-size: 12px;
}

@media (max-width: 840px) {
  .drawer-status-left {
    flex-wrap: wrap;
  }

  .drawer-body {
    grid-template-columns: minmax(0, 1fr);
  }

  .version-history-split {
    grid-template-columns: minmax(0, 1fr);
  }

  .version-rail {
    max-height: none;
    grid-template-columns: repeat(auto-fill, minmax(180px, 1fr));
  }

  .version-history-meta {
    justify-content: flex-start;
  }
}

@media (max-width: 560px) {
  .governance-modal-title {
    align-items: flex-start;
    flex-direction: column;
    gap: 2px;
  }

  .governance-tab-label {
    min-width: 0;
  }

  .governance-tab-label small {
    display: none;
  }

  .governance-stage-line {
    white-space: normal;
  }

  .governance-skeleton-columns {
    grid-template-columns: minmax(0, 1fr);
  }

  .governance-skeleton-toolbar {
    flex-wrap: wrap;
  }

  .governance-skeleton-block--wide {
    flex-basis: 100%;
  }
}

@keyframes drawerBodyIn {
  from {
    opacity: 0;
    transform: translateY(6px);
  }
  to {
    opacity: 1;
    transform: translateY(0);
  }
}
</style>

<style scoped>
/* 用户 2026-10-10：嵌入「本体发布」弹框时的高度口径。
   外壳由宿主提供，这里只把原来给整屏弹框留的 720px 最小高度收到合适值，
   内部滚动（.drawer-body 的 max-height）保持不动 —— 这样共用的底部操作条始终在视口内。 */
.governance-modal-embedded .governance-modal-shell {
  min-height: min(480px, 62vh);
}
</style>
