<template>
  <a-modal
    :open="open"
    width="min(1240px, calc(100vw - 32px))"
    :footer="null"
    :destroy-on-close="false"
    wrap-class-name="workbench-version-diff-modal"
    @update:open="$emit('update:open', $event)"
  >
    <section class="version-diff-shell">
      <header class="version-diff-header">
        <div>
          <span class="version-diff-kicker">{{ $t('只读版本画布') }}</span>
          <h2>{{ $t('本体版本差异') }}</h2>
          <p>{{ $t('在同一张只读画布中查看当前草稿与已固化版本，所有变化均来自版本快照，不会修改本体。') }}</p>
        </div>
        <a-button size="small" @click="$emit('update:open', false)">
          <ArrowLeftOutlined /> {{ $t('返回版本列表') }} </a-button>
      </header>

      <div v-if="loading" class="version-diff-loading" :aria-label="$t('正在加载版本差异')">
        <div class="version-diff-loading__toolbar" />
        <div class="version-diff-loading__graphs">
          <div v-for="pane in 2" :key="pane" class="version-diff-loading__pane">
            <span v-for="row in 5" :key="row" />
          </div>
        </div>
        <div class="version-diff-loading__ledger">
          <span v-for="row in 4" :key="row" />
        </div>
      </div>

      <template v-else>
        <div class="version-diff-toolbar">
          <div class="version-diff-side-label version-diff-side-label--draft">
            <i />
            <span>{{ sourceLabel || $t('当前草稿') }}</span>
          </div>
          <span class="version-diff-arrow">{{ $t('对比') }}</span>
          <div class="version-diff-side-label version-diff-side-label--release">
            <i />
            <span>{{ targetLabel || $t('已固化版本') }}</span>
          </div>
          <div class="version-diff-legend">
            <span><i class="is-added" />{{ $t('新增') }}</span>
            <span><i class="is-removed" />{{ $t('移除') }}</span>
            <span><i class="is-modified" />{{ $t('调整') }}</span>
          </div>
        </div>

        <div class="version-diff-graph-grid">
          <section class="version-diff-graph-pane">
            <header>
              <div>
                <strong>{{ sourceLabel || $t('当前草稿') }}</strong>
                <span>{{ graphSummary(draftGraph) }}</span>
              </div>
              <a-tag color="blue">{{ $t('只读查看') }}</a-tag>
            </header>
            <div class="version-diff-graph-stage">
              <WorkbenchRelationGraph
                :graph-data="draftGraph"
                :domains="draftGraph.domains"
                :can-edit="false"
                :show-structure-focus-action="false"
                :group-large-graphs-by-domain="true"
                relation-layout-mode="semantic"
              />
              <div v-if="!draftGraph.classes.length" class="version-diff-graph-empty">{{ $t('当前草稿没有可展示的本体对象') }}</div>
            </div>
          </section>

          <section class="version-diff-graph-pane">
            <header>
              <div>
                <strong>{{ targetLabel || $t('已固化版本') }}</strong>
                <span>{{ graphSummary(targetGraph) }}</span>
              </div>
              <a-tag color="green">{{ $t('已固化 · 只读') }}</a-tag>
            </header>
            <div class="version-diff-graph-stage">
              <WorkbenchRelationGraph
                :graph-data="targetGraph"
                :domains="targetGraph.domains"
                :can-edit="false"
                :show-structure-focus-action="false"
                :group-large-graphs-by-domain="true"
                relation-layout-mode="semantic"
              />
              <div v-if="!targetGraph.classes.length" class="version-diff-graph-empty">{{ $t('该版本没有可展示的本体对象') }}</div>
            </div>
          </section>
        </div>

        <section class="version-diff-ledger">
          <header>
            <div>
              <strong>{{ $t('变化清单') }}</strong>
              <span>{{ totalChanges ? $t('共 \u007b0\u007d 项变化', [totalChanges]) : $t('两个版本的结构一致') }}</span>
            </div>
            <a-tag v-if="!totalChanges">{{ $t('无变化') }}</a-tag>
          </header>
          <div v-if="totalChanges" class="version-diff-ledger-grid">
            <article v-for="group in groups" :key="group.key" class="version-diff-ledger-group">
              <div class="version-diff-ledger-group__head">
                <strong>{{ group.label }}</strong>
                <span>{{ $t('\u007b0\u007d 项', [group.total]) }}</span>
              </div>
              <div v-if="group.total" class="version-diff-ledger-list">
                <div v-for="kind in changeKinds" :key="kind">
                  <div v-for="item in group.changes[kind] || []" :key="`${group.key}-${kind}-${changeLabel(group.key, item)}`" class="version-diff-ledger-row">
                    <span :class="`change-kind change-kind--${kind}`">{{ changeKindLabel(kind) }}</span>
                    <strong>{{ changeLabel(group.key, item) }}</strong>
                  </div>
                </div>
              </div>
              <span v-else class="version-diff-ledger-empty">{{ $t('没有变化') }}</span>
            </article>
          </div>
          <div v-else class="version-diff-ledger-empty-state">{{ $t('本体对象、关系、属性和字段映射均与对比版本一致。') }}</div>
        </section>
      </template>
    </section>
  </a-modal>
</template>

<script setup>
import { computed } from 'vue'
import { ArrowLeftOutlined } from '@ant-design/icons-vue'
import WorkbenchRelationGraph from './WorkbenchRelationGraph.vue'
import { t } from '@/i18n'

const props = defineProps({
  open: { type: Boolean, default: false },
  loading: { type: Boolean, default: false },
  draftGraph: { type: Object, default: () => ({}) },
  targetGraph: { type: Object, default: () => ({}) },
  sourceLabel: { type: String, default: '' },
  targetLabel: { type: String, default: '' },
  diff: { type: Object, default: () => ({}) },
})

defineEmits(['update:open'])

const changeKinds = ['added', 'removed', 'modified']
const groupDefinitions = [
  ['domains', t('业务域')],
  ['classes', t('对象')],
  ['attributes', t('属性')],
  ['relationships', t('关系')],
  ['mapping_definitions', t('字段映射')],
  ['mapping_rules', t('映射规则')],
  ['source_schema', t('来源结构')],
]

function normalizeGraph(value) {
  const graph = value?.graph && typeof value.graph === 'object' ? value.graph : value || {}
  return {
    ...graph,
    classes: Array.isArray(graph.classes) ? graph.classes : (Array.isArray(graph.objects) ? graph.objects : []),
    relationships: Array.isArray(graph.relationships) ? graph.relationships : (Array.isArray(graph.relations) ? graph.relations : []),
    domains: Array.isArray(graph.domains) ? graph.domains : [],
    mapping_definitions: Array.isArray(graph.mapping_definitions)
      ? graph.mapping_definitions
      : (Array.isArray(graph.field_mappings) ? graph.field_mappings : []),
  }
}

const draftGraph = computed(() => normalizeGraph(props.draftGraph))
const targetGraph = computed(() => normalizeGraph(props.targetGraph))

const groups = computed(() => groupDefinitions.map(([key, label]) => {
  const changes = props.diff?.changes?.[key] || {}
  const normalized = {
    added: Array.isArray(changes.added) ? changes.added : [],
    removed: Array.isArray(changes.removed) ? changes.removed : [],
    modified: Array.isArray(changes.modified) ? changes.modified : [],
  }
  return {
    key,
    label,
    changes: normalized,
    total: changeKinds.reduce((sum, kind) => sum + normalized[kind].length, 0),
  }
}))

const totalChanges = computed(() => groups.value.reduce((sum, group) => sum + group.total, 0))

function graphSummary(graph) {
  const attributes = graph.classes.reduce((sum, item) => sum + (Array.isArray(item.attributes) ? item.attributes.length : 0), 0)
  return t('{0} 个对象 · {1} 个属性 · {2} 条关系', [graph.classes.length, attributes, graph.relationships.length])
}

function changeKindLabel(kind) {
  return { added: t('新增'), removed: t('移除'), modified: t('调整') }[kind] || kind
}

function changeLabel(group, item = {}) {
  const source = item.after || item.before || item
  if (group === 'domains') return source.name_zh || source.display_name || source.name || source.domain_key || t('未命名业务域')
  if (group === 'classes') return source.name_zh || source.display_name || source.class_name || source.entity_key || source.name || t('未命名对象')
  if (group === 'attributes') return [
    source.object_name || source.entity_name || source.class_name || source.entity_key || source.object_key,
    source.name_zh || source.display_name || source.attribute_name || source.attribute_key || source.property_key || source.name,
  ].filter(Boolean).join(' · ') || t('未命名属性')
  if (group === 'relationships') return source.edge_alias || source.name_zh || source.relationship_key || source.edge_name || source.name || t('未命名关系')
  if (group === 'mapping_definitions') return [
    source.source_field || source.source_column || source.field_name || source.source?.field_name,
    source.target_attribute || source.attribute_key || source.target?.attribute_name || source.target?.attribute_key,
  ].filter(Boolean).join(' → ') || t('字段映射')
  if (group === 'mapping_rules') return source.display_name || source.name || source.target_attribute || source.mapping_definition_id || t('字段映射规则')
  if (group === 'source_schema') return source.table_name || source.table_ref || source.source_name || source.datasource_name || t('来源结构')
  return t('本体内容')
}
</script>

<style scoped>
.version-diff-shell { display: grid; gap: 12px; min-height: min(760px, 78vh); padding: 2px 0 4px; }
.version-diff-header { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; padding: 2px 2px 12px; border-bottom: 1px solid #e2e8f0; }
.version-diff-header > div { min-width: 0; display: grid; gap: 3px; }
.version-diff-kicker { color: #64748b; font-size: 11px; }
.version-diff-header h2 { margin: 0; color: #0f172a; font-size: 18px; line-height: 24px; }
.version-diff-header p { margin: 0; color: #64748b; font-size: 12px; line-height: 18px; }
.version-diff-toolbar { display: flex; align-items: center; gap: 12px; min-height: 34px; padding: 0 2px; }
.version-diff-side-label { display: inline-flex; align-items: center; gap: 6px; color: #334155; font-size: 12px; font-weight: 650; }
.version-diff-side-label i,
.version-diff-legend i { width: 8px; height: 8px; display: inline-block; border-radius: 999px; background: #2563eb; }
.version-diff-side-label--release i { background: #16a34a; }
.version-diff-arrow { color: #94a3b8; font-size: 11px; }
.version-diff-legend { display: inline-flex; align-items: center; gap: 10px; margin-left: auto; color: #64748b; font-size: 11px; }
.version-diff-legend span { display: inline-flex; align-items: center; gap: 4px; }
.version-diff-legend .is-added { background: #16a34a; }
.version-diff-legend .is-removed { background: #dc2626; }
.version-diff-legend .is-modified { background: #d97706; }
.version-diff-graph-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; min-height: 0; }
.version-diff-graph-pane { min-width: 0; overflow: hidden; border: 1px solid #e2e8f0; border-radius: 7px; background: #fff; }
.version-diff-graph-pane > header { display: flex; align-items: center; justify-content: space-between; gap: 10px; padding: 9px 11px; border-bottom: 1px solid #eef2f6; background: #fafbfd; }
.version-diff-graph-pane > header > div { min-width: 0; display: grid; gap: 2px; }
.version-diff-graph-pane strong { color: #0f172a; font-size: 13px; }
.version-diff-graph-pane header span { color: #64748b; font-size: 11px; }
.version-diff-graph-stage { position: relative; height: 360px; min-height: 300px; background: #fff; }
.version-diff-graph-stage :deep(.workbench-relation-graph-wrap) { position: absolute; inset: 0; }
.version-diff-graph-empty { position: absolute; inset: 0; display: grid; place-items: center; color: #94a3b8; font-size: 12px; pointer-events: none; }
.version-diff-ledger { min-width: 0; overflow: hidden; border: 1px solid #e2e8f0; border-radius: 7px; background: #fff; }
.version-diff-ledger > header { display: flex; align-items: center; justify-content: space-between; gap: 10px; padding: 10px 12px; border-bottom: 1px solid #eef2f6; background: #fafbfd; }
.version-diff-ledger > header > div { display: grid; gap: 2px; }
.version-diff-ledger > header strong { color: #0f172a; font-size: 13px; }
.version-diff-ledger > header span { color: #64748b; font-size: 11px; }
.version-diff-ledger-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 10px; padding: 10px; max-height: 230px; overflow: auto; }
.version-diff-ledger-group { min-width: 0; border: 1px solid #eef2f6; border-radius: 5px; }
.version-diff-ledger-group__head { display: flex; justify-content: space-between; gap: 8px; padding: 7px 9px; border-bottom: 1px solid #eef2f6; background: #fafbfd; }
.version-diff-ledger-group__head strong { color: #334155; font-size: 11px; }
.version-diff-ledger-group__head span { color: #94a3b8; font-size: 10px; }
.version-diff-ledger-list { display: grid; }
.version-diff-ledger-row { display: grid; grid-template-columns: 38px minmax(0, 1fr); gap: 7px; align-items: center; padding: 6px 8px; border-top: 1px solid #f1f5f9; }
.version-diff-ledger-row strong { min-width: 0; overflow: hidden; color: #475467; font-size: 11px; text-overflow: ellipsis; white-space: nowrap; }
.change-kind { width: max-content; padding: 1px 4px; border-radius: 3px; font-size: 9px; line-height: 14px; }
.change-kind--added { background: #ecfdf3; color: #027a48; }
.change-kind--removed { background: #fef3f2; color: #b42318; }
.change-kind--modified { background: #fffaeb; color: #b54708; }
.version-diff-ledger-empty { display: block; padding: 10px 8px; color: #94a3b8; font-size: 11px; }
.version-diff-ledger-empty-state { padding: 22px 12px; color: #64748b; font-size: 12px; text-align: center; }
.version-diff-loading { display: grid; gap: 12px; min-height: min(680px, 72vh); }
.version-diff-loading__toolbar { height: 34px; border-radius: 5px; background: #eef2f7; }
.version-diff-loading__graphs { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
.version-diff-loading__pane { display: grid; align-content: center; gap: 13px; height: 360px; padding: 24px; border: 1px solid #e2e8f0; border-radius: 7px; background: linear-gradient(90deg, #f4f6fa 25%, #fafbfd 37%, #f4f6fa 63%); background-size: 400% 100%; animation: versionDiffShimmer 1.35s ease-in-out infinite; }
.version-diff-loading__pane span { display: block; width: 74%; height: 18px; border-radius: 4px; background: rgba(226, 232, 240, .85); }
.version-diff-loading__pane span:nth-child(even) { width: 54%; margin-left: 18%; }
.version-diff-loading__ledger { display: grid; gap: 8px; padding: 14px; border: 1px solid #e2e8f0; border-radius: 7px; }
.version-diff-loading__ledger span { display: block; height: 16px; border-radius: 4px; background: #eef2f7; }
@keyframes versionDiffShimmer { 0% { background-position: 100% 0; } 100% { background-position: -100% 0; } }
@media (max-width: 900px) { .version-diff-graph-grid, .version-diff-loading__graphs { grid-template-columns: minmax(0, 1fr); } .version-diff-ledger-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
@media (max-width: 600px) { .version-diff-header { flex-direction: column; } .version-diff-toolbar { flex-wrap: wrap; } .version-diff-legend { width: 100%; margin-left: 0; } .version-diff-ledger-grid { grid-template-columns: minmax(0, 1fr); } }
</style>
