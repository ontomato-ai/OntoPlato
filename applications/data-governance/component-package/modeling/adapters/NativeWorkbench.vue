<template>
  <div class="project-workbench" :style="workbenchStyle">
    <div class="workbench-grid" :style="workbenchStyle">
      <WorkbenchResourceSidebar
        :resource-tabs="[]"
        :ontology-classes="graph.classes || []"
        :resource-navigation-groups="[]"
        active-rail-tab="objects"
        :resource-pane-visible="leftPanelState.resourcePaneVisible"
        :resource-loading="false"
        :refreshing="false"
        :active-tree-data="graphTree"
        :active-expanded-keys="expandedKeys"
        :selected-keys-for-tree="selectedKeys"
        :get-rail-tab-badge="emptyText"
        :render-rail-icon-key="renderRailIconKey"
        :get-tree-node-type="getTreeNodeType"
        :get-tree-node-domain-color="getTreeNodeDomainColor"
        :get-tree-node-icon-key="getTreeNodeIconKey"
        :get-tree-node-title="getTreeNodeTitle"
        :get-tree-node-meta-text="getTreeNodeMetaText"
        :get-tree-node-subtitle="getTreeNodeSubtitle"
        :compact-tree-subtitle="compactTreeSubtitle"
        :get-tree-mapping-chip-tooltip="getTreeMappingChipTooltip"
        :is-tree-field-mapped="isTreeFieldMapped"
        :is-tree-field-ignored="isTreeFieldIgnored"
        :should-show-tree-change-badge="no"
        :get-tree-change-summary="emptyChangeSummary"
        :get-tree-change-badge-title="emptyText"
        :get-tree-change-badge-label="emptyText"
        :get-tree-type-review-count="getTreeTypeReviewCount"
        :get-tree-type-review-badge-label="getTreeTypeReviewBadgeLabel"
        :get-tree-type-review-badge-tooltip="getTreeTypeReviewBadgeTooltip"
        :get-tree-identity-badges="getTreeIdentityBadges"
        :get-tree-readiness-badges="getTreeReadinessBadges"
        :get-tree-readiness-overflow-badges="getTreeReadinessOverflowBadges"
        :is-ontology-action-node="isOntologyActionNode"
        :ontology-locks="ontologyLocks"
        :attribute-source-focus="null"
        :modeling-scope-can-edit="modelingScopeCanEdit"
        :can-edit-ontology="canEditStructure"
        :batch-validating-relations="false"
        @tree-expand="emit('tree-expand', $event)"
        @tree-title-click="handleTreeTitleClick"
        @tree-select="emit('tree-select', $event)"
        @ontology-tree-row-action="onOntologyTreeRowAction"
        @tree-action="emit('tree-action', $event)"
        @module-action="emit('module-action', $event)"
        @ontology-lock-batch="emit('ontology-lock-batch', $event)"
        @ontology-lock-manage="emit('ontology-lock-manage', $event)"
        @workbench-primary-action="emit('workbench-primary-action', $event)"
        @batch-delete-all="emit('ontology-row-action', { action: 'batch-delete-all' })"
        @delete-ontology-model="emit('ontology-row-action', { action: 'delete-ontology-model' })"
        @batch-validate-relations="emit('ontology-row-action', { action: 'batch-validate-relations', payload: $event })"
      />
      <div
        class="panel-resize-handle left-panel-resize-handle"
        :class="{ disabled: !leftPanelState.resourcePaneVisible }"
        @mousedown="startResize('left', $event)"
      />
      <main class="canvas-shell">
        <a-tooltip :title="leftPanelState.resourcePaneVisible ? $t('收起资源列表') : $t('展开资源列表')">
          <button
            type="button"
            class="resource-pane-toggle"
            :aria-label="leftPanelState.resourcePaneVisible ? $t('收起资源列表') : $t('展开资源列表')"
            :aria-expanded="leftPanelState.resourcePaneVisible ? 'true' : 'false'"
            @click="toggleLeftResourcePane"
          >
            <LeftOutlined v-if="leftPanelState.resourcePaneVisible" />
            <RightOutlined v-else />
          </button>
        </a-tooltip>
        <WorkbenchOntologyGraph
          ref="ontologyGraphRef"
          :graph="graph"
          :view-mode="viewMode"
          :relation-domain-filter="relationDomainFilter"
          :saved-positions="savedPositions"
          :domain-frames="domainFrames"
          :selected-object-name="selectedObjectName"
          :selected-relation-key="selectedRelationKey"
          :selected-relation-group-key="selectedRelationGroupKey"
          :relation-neighborhood-depth="relationNeighborhoodDepth"
          :governance-issue-flags="governanceIssueFlags"
          :ontology-locks="ontologyLocks"
          :affected-class-names="affectedClassNames"
          :can-edit-structure="canEditStructure"
          :can-create-object="canCreateObject"
          :relation-editing-supported="relationEditingSupported"
          :ontology-id="ontologyId"
          :ontology-model="ontologyModel"
          :maximized="!leftPanelState.resourcePaneVisible"
          :project-id="projectId"
          @update:view-mode="emit('update:view-mode', $event)"
          @update:relation-domain-filter="emit('update:relation-domain-filter', $event)"
          @update:domain-frames="emit('update:domain-frames', $event)"
          @select-node="emit('select-node', $event)"
          @select-relation="emit('select-relation', $event)"
          @open-detail="emit('open-detail', $event)"
          @toggle-maximize="toggleGraphMaximize"
          @modeling-action="emit('modeling-action', $event)"
          @open-modeling-canvas="emit('open-modeling-canvas', $event)"
          @open-modeling-report="emit('open-modeling-report', $event)"
          @open-data-preview="emit('open-data-preview', $event)"
          @open-business-questions="emit('open-business-questions', $event)"
          @external-ontology-sync="emit('external-ontology-sync')"
          @save-layout-request="emit('save-layout-request', $event)"
          @layout-change="emit('layout-change', $event)"
          @open-field-coverage="emit('open-field-coverage', $event)"
          @open-mapping-coverage="emit('open-mapping-coverage', $event)"
          @create-object="emit('create-object', $event)"
          @create-relation="emit('create-relation', $event)"
          @delete-graph-target="emit('delete-graph-target', $event)"
          @reload-layout="emit('reload-layout')"
          @ontology-lock-selection="emit('ontology-lock-selection', $event)"
          @ontology-structure-updated="emit('ontology-structure-updated', $event)"
          @open-edit-object="emit('open-edit-object', $event)"
          @edit-object="emit('edit-object', $event)"
          @delete-object="emit('delete-object', $event)"
          @publish-version="emit('publish-version')"
        >
          <template #overlay>
            <WorkbenchResourceDetailPanel
              v-if="detailOpen"
              :selected-node="detailNode || {}"
              :selected-node-type="detailNode?.nodeType || 'ontology-object'"
              :selected-drawer-type-label="detailNode?.nodeType === 'ontology-relation' ? $t('本体关系') : $t('本体对象')"
              :inspector-tabs="[]"
              inspector-tab="detail"
              :hide-inspector-tabs="true"
              :context-sections="detailSections || []"
              :get-inspector-tab-badge="emptyBadge"
              :resolve-datasource-action-tooltip="detailTooltip"
              @close="emit('close-detail')"
              @section-action="emit('detail-action', $event)"
            />
          </template>
        </WorkbenchOntologyGraph>
      </main>
    </div>
  </div>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { LeftOutlined, RightOutlined } from '@ant-design/icons-vue'
import { createWorkbenchTreeDisplay } from '@/views/project-workbench/workbenchTreeDisplay.js'
import { resolveOntologyDomainColor } from '@/views/project-workbench/workbenchUtils.js'
import WorkbenchResourceSidebar from '@/views/project-workbench/WorkbenchResourceSidebar.vue'
import WorkbenchOntologyGraph from '@/views/project-workbench/WorkbenchOntologyGraph.vue'
import WorkbenchResourceDetailPanel from '@/views/project-workbench/WorkbenchResourceDetailPanel.vue'
import {
  defaultLeftPanelState,
  resolveLeftPanelTrackWidth,
  transitionLeftPanelState,
} from '@/views/project-workbench/workbenchConfig.js'

const props = defineProps({
  draftView: { type: Boolean, default: false },
  graph: { type: Object, default: () => ({ classes: [], relationships: [], domains: [] }) },
  graphTree: { type: Array, default: () => [] },
  expandedKeys: { type: Array, default: () => [] },
  selectedKeys: { type: Array, default: () => [] },
  viewMode: { type: String, default: 'semantic' },
  relationDomainFilter: { type: String, default: '' },
  savedPositions: { type: Object, default: () => ({}) },
  domainFrames: { type: Boolean, default: true },
  selectedObjectName: { type: String, default: '' },
  selectedRelationKey: { type: String, default: '' },
  selectedRelationGroupKey: { type: String, default: '' },
  relationNeighborhoodDepth: { type: Number, default: 0 },
  governanceIssueFlags: { type: Object, default: () => ({}) },
  ontologyLocks: { type: Array, default: () => [] },
  affectedClassNames: { type: Array, default: () => [] },
  canEditStructure: { type: Boolean, default: false },
  canCreateObject: { type: Boolean, default: false },
  relationEditingSupported: { type: Boolean, default: false },
  modelingScopeCanEdit: { type: Boolean, default: false },
  ontologyId: { type: [Number, String], default: 0 },
  ontologyModel: { type: Object, default: null },
  projectId: { type: Number, default: 0 },
  detailOpen: { type: Boolean, default: false },
  detailNode: { type: Object, default: null },
  detailSections: { type: Array, default: () => [] },
  detailTitle: { type: String, default: '' },
})
const notify = defineEmits([
  'draft-blocked',
  'tree-expand', 'tree-select', 'ontology-row-action', 'ontology-lock-batch',
  'ontology-lock-manage', 'modeling-action', 'workbench-primary-action',
  'update:view-mode', 'update:relation-domain-filter', 'update:domain-frames',
  'select-node', 'select-relation', 'open-detail', 'toggle-maximize',
  'open-modeling-canvas', 'open-modeling-report', 'open-data-preview',
  'open-business-questions', 'external-ontology-sync', 'save-layout-request', 'layout-change',
  'open-field-coverage', 'open-mapping-coverage',
  'create-object', 'create-relation', 'delete-graph-target', 'reload-layout',
  'ontology-lock-selection', 'ontology-structure-updated', 'open-edit-object',
  'edit-object', 'delete-object', 'close-detail', 'detail-action',
  'tree-action', 'module-action', 'publish-version',
])

// Never dispatch an action against a similarly named working-copy object
// while the tree is showing a source proposal or a session draft.
const viewEvents = new Set([
  'tree-expand','tree-select','select-node','select-relation','open-detail','close-detail',
  'update:relation-domain-filter','update:domain-frames','toggle-maximize','open-modeling-canvas',
])
function emit(name,...args) {
  if (!props.draftView || viewEvents.has(name)) return notify(name,...args)
  if (!['layout-change','save-layout-request','reload-layout'].includes(name)) notify('draft-blocked')
}

// Mirrors ProjectWorkbench.vue leftWidth/leftPanelState/workbenchStyle and the native resize handlers.
const ontologyGraphRef = ref(null)
const leftWidth = ref(236)
const leftPanelState = reactive({ ...defaultLeftPanelState })
const leftResourcePaneVisible = computed(() => leftPanelState.resourcePaneVisible)
const leftPanelTrackWidth = computed(() => resolveLeftPanelTrackWidth(leftPanelState, leftWidth.value))
const resizeState = ref(null)
const workbenchStyle = computed(() => ({
  gridTemplateColumns: `${leftPanelTrackWidth.value}px 0px minmax(0, 1fr)`,
  gridTemplateRows: '0px minmax(0, 1fr)',
  '--ai-panel-width': '0px',
}))
function toggleLeftResourcePane() {
  Object.assign(leftPanelState, transitionLeftPanelState(leftPanelState, 'toggle-resource-pane'))
}
function startResize(kind, event) {
  if (kind !== 'left' || !leftResourcePaneVisible.value) return
  resizeState.value = { kind, startX: event.clientX, leftWidth: leftWidth.value }
  document.addEventListener('mousemove', onResize)
  document.addEventListener('mouseup', stopResize)
  event.preventDefault()
}
function onResize(event) {
  const state = resizeState.value
  if (!state || state.kind !== 'left' || !leftResourcePaneVisible.value) return
  leftWidth.value = clamp(state.leftWidth + event.clientX - state.startX, 240, 420)
}
function stopResize() {
  resizeState.value = null
  document.removeEventListener('mousemove', onResize)
  document.removeEventListener('mouseup', stopResize)
}
function clamp(value, min, max) {
  return Math.min(max, Math.max(min, value))
}
onBeforeUnmount(stopResize)
function toggleGraphMaximize() {
  toggleLeftResourcePane()
  emit('toggle-maximize', !leftPanelState.resourcePaneVisible)
}
// The original relation graph mounts with saved coordinates before its ResizeObserver fit fires.
// Fit once on the next tick so the first painted frame already uses the original fitView lifecycle.
onMounted(async () => {
  await nextTick()
  ontologyGraphRef.value?.fitView?.()
})
defineExpose({
  navigateToNode: id => ontologyGraphRef.value?.navigateToNode?.(id),
  navigateToRelation: relation => ontologyGraphRef.value?.navigateToRelation?.(relation),
  getNodeClientPosition: id => ontologyGraphRef.value?.getNodeClientPosition?.(id),
  relayout: options => ontologyGraphRef.value?.relayout?.(options),
  fitView: () => ontologyGraphRef.value?.fitView?.(),
  exportRelationLayout: () => ontologyGraphRef.value?.exportRelationLayout?.(),
  restoreRelationLayout: layout => ontologyGraphRef.value?.restoreRelationLayout?.(layout),
})

const emptyText = () => ''
const emptyBadge = () => ''
const detailTooltip = action => action?.tooltip || action?.label || ''
const no = () => false
const emptyChangeSummary = () => ({ activeTotal: 0, high: false })
const nativeTreeDisplay = createWorkbenchTreeDisplay({
  buildSourceFieldDragPayload: () => ({}),
  ontologyModelJson: computed(() => ({ domains: props.graph.domains || [] })),
  openRightContextPanel: () => {},
  resolveNodeType: node => node?.nodeType || '',
  resolveOntologyDomainColor,
  selectTreeNode: node => { if (node?.key) emit('tree-select', [node.key]) },
})
const {
  compactTreeSubtitle,
  getTreeMappingChipTooltip,
  getTreeNodeDomainColor,
  getTreeNodeIconKey,
  getTreeNodeMetaText,
  getTreeNodeSubtitle,
  getTreeNodeTitle,
  getTreeNodeType,
  getTreeTypeReviewBadgeLabel,
  getTreeTypeReviewBadgeTooltip,
  getTreeTypeReviewCount,
  getTreeIdentityBadges,
  getTreeReadinessBadges,
  getTreeReadinessOverflowBadges,
  handleTreeTitleClick,
  isTreeFieldMapped,
  isTreeFieldIgnored,
  renderRailIconKey,
} = nativeTreeDisplay
function isOntologyActionNode(node) {
  return ['ontology-domain', 'ontology-object', 'ontology-attribute', 'ontology-relation'].includes(getTreeNodeType(node))
}
function onOntologyTreeRowAction(action, node) {
  emit('ontology-row-action', { action, node })
}
</script>

<style scoped>
/* Adapter-only layout for the embedded modeling container. Original control styles and behavior stay untouched. */
/* Five original object row actions need a 116px hit area so the first icon is not clipped. */
.project-workbench :deep(.resource-tree .ant-tree-treenode:hover .tree-node-title--ontology-object .tree-row-actions--ontology),
.project-workbench :deep(.resource-tree .ant-tree-node-selected .tree-node-title--ontology-object .tree-row-actions--ontology),
.project-workbench :deep(.tree-node-title--ontology-object:focus-within .tree-row-actions--ontology) {
  width: 116px;
}
/* Adapter-only container layout: keep original SFC controls and behavior untouched. */
.project-workbench :deep(.graph-stage--relation) {
  container-type: inline-size;
  container-name: gewu-relation-stage;
}
/* Below the width that can hold the 196px top status and 246px corner toolbar side by side, stack the toolbar beneath the status strip. */
@container gewu-relation-stage (max-width: 476px) {
  .project-workbench :deep(.relation-canvas-corner-tools) {
    top: 58px;
  }
  .project-workbench :deep(.wb-domain-rail.is-right) {
    top: auto;
    bottom: 6rem;
    transform: none;
    max-height: 20%;
  }
}
/* Wrap whole native command groups, never clip the selection button. */
@container gewu-relation-stage (max-width: 270px) {
  .project-workbench :deep(.relation-canvas-corner-tools) {
    left: 12px;
    flex-wrap: wrap;
    justify-content: flex-end;
  }
}
/* Align the original bottom-left quality strip with the original fixed bottom-right zoom baseline (stage bottom is 11px above viewport bottom, zoom is 14px above it). */
.project-workbench :deep(.graph-stage--relation .ontology-quality-status) {
  bottom: 3px;
  max-width: calc(100% - 150px);
  overflow-x: auto;
  overscroll-behavior-x: contain;
  scrollbar-width: thin;
}
</style>
