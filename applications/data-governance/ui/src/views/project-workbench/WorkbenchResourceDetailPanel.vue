<template>
  <aside
    class="resource-detail-panel"
    :class="[`resource-detail-panel--${resourceTypeKey}`, { 'is-compact': compact }]"
    :aria-label="$t('资源详情')"
  >
    <header class="resource-detail-head">
      <div class="resource-detail-title">
        <span
          v-if="resourceTypeLabel"
          class="resource-detail-type-badge"
          :class="`resource-detail-type-badge--${resourceTypeKey}`"
        >
          {{ resourceTypeLabel }}
        </span>
        <strong>{{ selectedDrawerTypeLabel || $t('资源详情') }}</strong>
        <span
          v-if="selectedNode.title && selectedNodeType !== 'business-question'"
          class="resource-title-chip"
          :title="selectedNode.title"
        >
          {{ selectedNode.title }}
        </span>
      </div>
      <a-tooltip :title="$t('关闭资源详情')">
        <button
          class="panel-icon-btn"
          type="button"
          :aria-label="$t('关闭资源详情')"
          @click="emit('close')"
        >
          <CloseOutlined />
        </button>
      </a-tooltip>
    </header>

    <div class="resource-detail-body">
      <WorkbenchInspectorPanel
        :inspector-tabs="inspectorTabs"
        :active-tab="inspectorTab"
        :selected-node="selectedNode"
        :sections="inspectorContextSections"
        :hide-tabs="hideInspectorTabs"
        :get-tab-badge="getInspectorTabBadge"
        :resolve-action-tooltip="resolveDatasourceActionTooltip"
        @update:active-tab="value => emit('update:inspector-tab', value)"
        @section-action="(...args) => emit('section-action', ...args)"
        @row-action="(...args) => emit('row-action', ...args)"
        @source-field-click="(...args) => emit('source-field-click', ...args)"
        @capability-changed="payload => emit('capability-changed', payload)"
        @change-select="change => emit('change-select', change)"
      />
    </div>

    <footer
      v-if="isDatasource(selectedNode) && resourceActions.length || footerActions.length"
      :ref="setResourceFooter"
      class="resource-detail-footer"
    >
      <strong>{{ resourceFooterTitle }}</strong>
      <div class="resource-detail-action-list">
        <a-tooltip
          v-for="action in visibleResourceActions"
          :key="action.key"
          :title="resolveResourceActionTooltip(action)"
        >
          <a-button
            class="resource-detail-action-button"
            :type="action.type || 'default'"
            :disabled="action.disabled"
            :danger="action.danger"
            :aria-label="resolveResourceActionTooltip(action)"
            @click="emitResourceAction(action)"
          >
            <component :is="datasourceActionIcon(action.iconKey || action.key)" />
            <span class="resource-detail-action-label">{{ resolveActionShortLabel(action) }}</span>
          </a-button>
        </a-tooltip>

        <a-dropdown
          v-if="overflowResourceActions.length"
          trigger="click"
          placement="topRight"
        >
          <a-tooltip :title="$t('更多\u007b0\u007d', [resourceFooterTitle])">
            <a-button
              class="resource-detail-action-button"
              :aria-label="$t('更多\u007b0\u007d', [resourceFooterTitle])"
            >
              <EllipsisOutlined />
              <span class="resource-detail-action-label">{{ $t('更多') }}</span>
            </a-button>
          </a-tooltip>
          <template #overlay>
            <a-menu class="resource-detail-action-menu">
              <template
                v-for="action in overflowResourceActions"
                :key="action.key"
              >
                <a-menu-divider v-if="action.groupStart && action !== overflowResourceActions[0]" />
                <a-menu-item
                  :disabled="action.disabled"
                  :class="{
                    'resource-detail-action-menu-item--danger': action.danger,
                  }"
                  @click="emitResourceAction(action)"
                >
                  <component :is="datasourceActionIcon(action.iconKey || action.key)" />
                  <span>{{ action.label }}</span>
                </a-menu-item>
              </template>
            </a-menu>
          </template>
        </a-dropdown>
      </div>
    </footer>
  </aside>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import {
  ApiOutlined,
  BranchesOutlined,
  BulbOutlined,
  CloseOutlined,
  DatabaseOutlined,
  DeleteOutlined,
  DownloadOutlined,
  EditOutlined,
  EllipsisOutlined,
  PlusOutlined,
  PartitionOutlined,
  ReloadOutlined,
  SafetyCertificateOutlined,
  SyncOutlined,
  PauseCircleOutlined,
  PlayCircleOutlined,
  StopOutlined,
  TagsOutlined,
  ToolOutlined,
} from '@ant-design/icons-vue'
import WorkbenchInspectorPanel from './WorkbenchInspectorPanel.vue'
import { resolveActionShortLabel } from './datasourceActionRegistry'
import { t } from '@/i18n'

const props = defineProps({
  inspectorTabs: { type: Array, default: () => [] },
  selectedDrawerTypeLabel: { type: String, default: '' },
  selectedNodeType: { type: String, default: '' },
  inspectorTab: { type: String, default: 'detail' },
  selectedNode: { type: Object, default: () => ({}) },
  contextSections: { type: Array, default: () => [] },
  hideInspectorTabs: { type: Boolean, default: false },
  // 数据来源画布：浮框收成左下角的小卡片（用户 2026-11-25「不要拉通了，精致一点」）
  compact: { type: Boolean, default: false },
  getInspectorTabBadge: { type: Function, required: true },
  resolveDatasourceActionTooltip: { type: Function, required: true },
})

const emit = defineEmits([
  'close',
  'update:inspector-tab',
  'section-action',
  'row-action',
  'source-field-click',
  'capability-changed',
  'change-select',
])

const resourceFooterRef = ref(null)
const visibleResourceActionCount = ref(Number.MAX_SAFE_INTEGER)
let footerResizeObserver = null

const resourceTypeLabels = {
  datasource: t('数据来源'),
  table: '源表',
  field: '源字段',
  'source-table': t('源表'),
  'source-field': t('源字段'),
  'business-question': t('业务问题'),
  'ontology-domain': t('业务域'),
  'ontology-object': t('本体对象'),
  'ontology-attribute': t('本体属性'),
  'ontology-relation': t('本体关系'),
  'ontology-relation-group': t('关系分组'),
}

const resourceTypeLabel = computed(() => resourceTypeLabels[props.selectedNodeType] || '')
const resourceTypeKey = computed(() => String(props.selectedNodeType || 'resource').replace(/[^a-z0-9-]/gi, '-'))

const resourceActions = computed(() => (
  isDatasource(props.selectedNode) && Array.isArray(props.selectedNode.detail?.actions)
    ? props.selectedNode.detail.actions
    : []
))

// Only explicit action sections belong in the fixed footer. Change/overview
// sections may expose contextual actions while their evidence must remain in
// the scrollable body; moving the whole section would hide that evidence.
function isFooterActionSection(section = {}) {
  return Boolean(
    section
    && section.type === 'actions'
    && !section.inline
    && Array.isArray(section.actions)
    && section.actions.length,
  )
}

const footerActionSections = computed(() => props.contextSections.filter(isFooterActionSection))
const inspectorContextSections = computed(() => props.contextSections.filter(section => !isFooterActionSection(section)))
const footerActions = computed(() => {
  const sectionActions = footerActionSections.value.flatMap(section => section.actions || [])
  const actions = [...resourceActions.value, ...sectionActions]
  return actions.filter((action, index, rows) => (
    action?.key && rows.findIndex(candidate => candidate?.key === action.key) === index
  ))
})
const resourceFooterTitle = computed(() => {
  if (isDatasource(props.selectedNode)) return t('数据来源操作')
  if (footerActionSections.value[0]?.title) return footerActionSections.value[0].title
  return t('{0}操作', [props.selectedDrawerTypeLabel || t('资源')])
})
const visibleResourceActions = computed(() => (
  footerActions.value.slice(0, visibleResourceActionCount.value)
))
const overflowResourceActions = computed(() => (
  footerActions.value.slice(visibleResourceActionCount.value)
))

function isDatasource(node = {}) {
  return (node?.nodeType || node?.type || '') === 'datasource'
}

function datasourceActionIcon(iconKey = '') {
  return {
    'recognize-schema': PartitionOutlined,
    recognize_schema: PartitionOutlined,
    'direct-mapping': BranchesOutlined,
    direct_mapping_quick_modeling: BranchesOutlined,
    'semantic-recognition': TagsOutlined,
    semantic_recognition: TagsOutlined,
    'extract-knowledge': BulbOutlined,
    extract_knowledge: BulbOutlined,
    'assess-quality': SafetyCertificateOutlined,
    assess_quality: SafetyCertificateOutlined,
    'download-source-file': DownloadOutlined,
    download_source_file: DownloadOutlined,
    'test-connection': ApiOutlined,
    test_connection: ApiOutlined,
    'edit-datasource': EditOutlined,
    edit_datasource: EditOutlined,
    'delete-datasource': DeleteOutlined,
    delete_datasource: DeleteOutlined,
    'scan-source-changes': ReloadOutlined,
    'scan-data-change': DatabaseOutlined,
    'source-change-policy': ToolOutlined,
    'start-source-cdc': SyncOutlined,
    'pause-source-cdc': PauseCircleOutlined,
    'resume-source-cdc': PlayCircleOutlined,
    'stop-source-cdc': StopOutlined,
    validate_business_question: SafetyCertificateOutlined,
    generate_question_analytics_semantics: SafetyCertificateOutlined,
    ask_ai_handle_question_next_step: BulbOutlined,
    'create-release-candidate': PlusOutlined,
    focus_changed_graph: PartitionOutlined,
    open_change_graph: PartitionOutlined,
    create_knowledge_asset: PlusOutlined,
    edit_knowledge_asset: EditOutlined,
    delete_knowledge_asset: DeleteOutlined,
    // 2026-10-10：关系详情的编辑/删除移到浮框底部动作条（与数据来源、本体对象一致）
    edit_ontology_relation: EditOutlined,
    delete_ontology_relation: DeleteOutlined,
    mark_knowledge_asset_status: StopOutlined,
    model_with_knowledge_asset: BulbOutlined,
    resolve_knowledge_conflict: ToolOutlined,
  }[iconKey] || EllipsisOutlined
}

function resolveResourceActionTooltip(action = {}) {
  const knowledgeTips = {
    create_knowledge_asset: action.label || t('新增知识资产'),
    edit_knowledge_asset: t('编辑知识资产'),
    delete_knowledge_asset: t('删除知识资产'),
    // 状态是决定：「已采纳」由平台按本体落点判定，人工只能标记废弃或恢复候选
    mark_knowledge_asset_status: action.label || t('调整知识状态'),
    model_with_knowledge_asset: t('让 AI 基于此资产建模'),
    resolve_knowledge_conflict: t('处理知识资产冲突'),
  }
  return knowledgeTips[action.key] || props.resolveDatasourceActionTooltip(action)
}

function emitResourceAction(action = {}) {
  if (action.disabled) return
  emit('section-action', action)
}

function updateVisibleResourceActions() {
  const width = Number(resourceFooterRef.value?.clientWidth || 0)
  if (!width) {
    visibleResourceActionCount.value = footerActions.value.length
    return
  }
  const footer = resourceFooterRef.value
  const style = getComputedStyle(footer)
  const contentWidth = width - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight)
  const labelWidth = footer.querySelector(':scope > strong')?.offsetWidth || 0
  // 与按钮固定宽度 66px、按钮间距 6px 一致，不能用最小按钮宽度估算。
  const availableSlots = Math.max(1, Math.floor((contentWidth - labelWidth - 10 + 6) / 72))
  visibleResourceActionCount.value = footerActions.value.length <= availableSlots
    ? footerActions.value.length
    : Math.max(0, availableSlots - 1)
}

function setResourceFooter(element) {
  footerResizeObserver?.disconnect()
  footerResizeObserver = null
  resourceFooterRef.value = element || null
  updateVisibleResourceActions()
  if (!element || typeof ResizeObserver === 'undefined') return
  footerResizeObserver = new ResizeObserver(updateVisibleResourceActions)
  footerResizeObserver.observe(element)
}

watch(footerActions, updateVisibleResourceActions)

onBeforeUnmount(() => footerResizeObserver?.disconnect())
</script>

<style scoped>
.resource-detail-panel {
  position: absolute;
  top: 0px;
  right: 0px;
  bottom: 0px;
  z-index: 41;
  box-sizing: border-box;
  width: min(460px, 100%);
  max-width: 100%;
  height: auto;
  max-height: none;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #fff;
  box-shadow: 0 12px 28px rgba(15, 23, 42, .14);
}

/* 紧凑态：左下角浮卡片，不再占满整列高度 */
.resource-detail-panel.is-compact {
  top: auto;
  left: auto;
  right: 16px;
  /* 让开底部那条模块统计栏（数据来源 / 表 2/23 …），别压住它 */
  bottom: 52px;
  width: min(384px, calc(100% - 32px));
  max-height: 58%;
  border-radius: 12px;
  border-color: #e6e9ee;
  box-shadow: 0 14px 34px -16px rgba(15, 23, 42, .28), 0 2px 6px rgba(15, 23, 42, .04);
}

.resource-detail-panel.is-compact .resource-detail-head {
  border-top-left-radius: 11px;
  border-top-right-radius: 11px;
}

.resource-detail-panel--business-question {
  width: min(520px, calc(100% - 24px));
}

.resource-detail-head {
  min-height: 56px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 10px 12px;
  border-bottom: 1px solid #e2e8f0;
  background: #fff;
}

.resource-detail-title {
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 8px;
}

.resource-detail-type-badge {
  flex: 0 0 auto;
  min-width: 42px;
  height: 22px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 0 7px;
  border: 1px solid #e2e8f0;
  border-radius: 5px;
  background: #f8fafc;
  color: #64748b;
  font-size: 11px;
  font-weight: 700;
  line-height: 20px;
  white-space: nowrap;
}

.resource-detail-type-badge--ontology-domain {
  border-color: #fed7aa;
  background: #fff7ed;
  color: #b45309;
}

.resource-detail-type-badge--ontology-object {
  border-color: #c7d2fe;
  background: #eef2ff;
  color: #4338ca;
}

.resource-detail-type-badge--ontology-attribute {
  border-color: #dbeafe;
  background: #eff6ff;
  color: #2563eb;
}

.resource-detail-type-badge--field,
.resource-detail-type-badge--source-field {
  border-color: #e2e8f0;
  background: #f8fafc;
  color: #475569;
}

.resource-detail-body {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.resource-detail-footer {
  min-width: 0;
  min-height: 62px;
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 10px;
  padding: 8px 12px;
  border-top: 1px solid #e2e8f0;
  background: #fff;
}

.resource-detail-footer > strong {
  flex: 0 0 auto;
  color: #475569;
  font-size: 12px;
  font-weight: 700;
  line-height: 20px;
  white-space: nowrap;
}

.resource-detail-action-list {
  min-width: 0;
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 6px;
  margin-left: auto;
}

.resource-detail-action-button {
  box-sizing: border-box;
  flex: 0 0 66px;
  width: 66px;
  min-width: 0;
  height: 46px;
  display: inline-flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 3px;
  padding: 4px 6px;
}

.resource-detail-action-button :deep(.anticon) {
  font-size: 16px;
  line-height: 1;
}

.resource-detail-action-label {
  max-width: 52px;
  overflow: hidden;
  color: inherit;
  font-size: 11px;
  font-weight: 400;
  line-height: 15px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

:global(.ant-dropdown .ant-dropdown-menu.resource-detail-action-menu) {
  min-width: 168px;
}

:global(.ant-dropdown .ant-dropdown-menu.resource-detail-action-menu .ant-dropdown-menu-item) {
  display: flex;
  align-items: center;
  gap: 8px;
}

:global(.ant-dropdown .ant-dropdown-menu.resource-detail-action-menu .resource-detail-action-menu-item--danger) {
  color: #dc2626;
}

.resource-detail-title strong {
  flex: 0 0 auto;
  color: #0f172a;
  font-size: 15px;
  font-weight: 700;
  line-height: 22px;
}

.resource-title-chip {
  min-width: 0;
  max-width: 238px;
  height: 22px;
  display: block;
  padding: 0 8px;
  overflow: hidden;
  border: 1px solid #e0e7ff;
  border-radius: 999px;
  background: #eef2ff;
  color: #4f46e5;
  font-size: 12px;
  font-weight: 600;
  line-height: 20px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.panel-icon-btn {
  width: 28px;
  height: 28px;
  display: inline-grid;
  place-items: center;
  flex: 0 0 auto;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  background: #fff;
  color: #64748b;
  cursor: pointer;
  transition: all .14s ease;
}

.panel-icon-btn:hover {
  color: #4F46E5;
  background: #EEF2FF;
  border-color: #C7D2FE;
}

/* 知识详情中使用百分比分配列宽，表格内容留在抽屉内部。 */
.resource-detail-panel--knowledge-asset :deep(.inspector-field-table) {
  min-width: 0;
}
.resource-detail-panel--knowledge-asset :deep(.inspector-field-table th) {
  white-space: normal;
}
.resource-detail-panel :deep(.right-context-body) {
  min-height: 0;
}
</style>
