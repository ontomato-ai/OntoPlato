<template>
  <div class="ontology-domain-list">
    <section
      v-for="domain in domains"
      :key="domain.key"
      class="ontology-domain-card"
      :class="{ 'is-selected': selectedKeys.includes(domain.key) }"
    >
      <a-tree
        :tree-data="[domain]"
        :virtual="treeNodeCount(domain) > 120"
        :height="treeNodeCount(domain) > 120 ? 420 : undefined"
        :expanded-keys="expandedKeys"
        :selected-keys="selectedKeys"
        :show-line="false"
        :checkable="checkable"
        :checked-keys="checkedKeys"
        block-node
        @check="keys => emit('check', keys)"
        @expand="keys => emit('expand', { domain, keys })"
        @select="keys => emit('select', keys)"
      >
        <template #switcherIcon="{ expanded }">
          <span class="ontology-tree-toggle" :class="{ expanded }">
            <RightOutlined class="ontology-tree-chevron" />
          </span>
        </template>
        <template #title="node">
          <RowRenderer :node="node" />
        </template>
      </a-tree>
    </section>
  </div>
</template>

<script setup>
import { h, useSlots } from 'vue'
import { RightOutlined } from '@ant-design/icons-vue'

defineProps({
  domains: { type: Array, default: () => [] },
  expandedKeys: { type: Array, default: () => [] },
  selectedKeys: { type: Array, default: () => [] },
  checkable: { type: Boolean, default: false },
  checkedKeys: { type: Array, default: () => [] },
})
const emit = defineEmits(['select', 'check', 'expand'])
const slots = useSlots()

function nodeKey(node = {}) { return node.key || node.dataRef?.key || '' }
function nodeType(node = {}) { return String(node.nodeType || node.dataRef?.nodeType || '') }
function nodeTitle(node = {}) { return node.title || node.dataRef?.title || node.name || nodeKey(node) }
function DomainRow(rowProps) {
  const node = rowProps.node || {}
  const type = nodeType(node)
  return h('span', { class: ['shared-tree-row', `shared-tree-row--${type}`], 'data-node-key': nodeKey(node), onClick: () => emit('select', [nodeKey(node)]) }, [
    type === 'ontology-domain'
      ? h('span', { class: 'shared-tree-type is-domain' }, '域')
      : type === 'ontology-object'
        ? h('span', { class: 'shared-tree-type is-object' }, '对象')
        : h('span', { class: 'shared-tree-dot' }),
    h('span', { class: 'shared-tree-main' }, [
      h('span', { class: 'shared-tree-name' }, nodeTitle(node)),
      type === 'ontology-domain' && (node.stats || node.dataRef?.stats)
        ? h('em', { class: 'shared-tree-stats' }, node.stats || node.dataRef?.stats)
        : null,
      type === 'ontology-object' && (node.english || node.dataRef?.english)
        ? h('em', { class: 'shared-tree-en' }, node.english || node.dataRef?.english)
        : null,
    ]),
    type === 'ontology-object'
      ? h('em', { class: 'shared-tree-count' }, String((node.children || []).length))
      : null,
  ])
}
function RowRenderer(rowProps) {
  const raw = rowProps?.node || {}
  return slots.row ? slots.row(raw) : h(DomainRow, { node: raw })
}
RowRenderer.props = { node: { type: Object, default: () => ({}) } }
function treeNodeCount(domain = {}) {
  return (domain.children || []).reduce((sum, child) => sum + 1 + (child.children?.length || 0), 0)
}
</script>

<style scoped>
.ontology-domain-list { display: grid; gap: 8px; padding: 8px 8px 12px; }
.ontology-domain-card {
  min-width: 0;
  overflow: hidden;
  border: 1px solid #dbe3ef;
  border-radius: 8px;
  background: #fff;
  transition: border-color 0.16s ease, box-shadow 0.16s ease;
}
.ontology-domain-card:hover { border-color: #cbd5e1; }
.ontology-domain-card.is-selected { border-color: #a5b4fc; box-shadow: 0 0 0 1px rgba(99, 102, 241, 0.08); }
.ontology-domain-card :deep(.ant-tree) { background: transparent; }
.ontology-domain-card :deep(.ant-tree-indent) { display: none; }
.ontology-domain-card :deep(.ant-tree-node-content-wrapper) { padding: 0; }
.ontology-domain-card :deep(.ant-tree-treenode) { padding-bottom: 0; }
.ontology-domain-card :deep(.ant-tree-switcher) {
  width: 20px; min-width: 20px; height: 100%; min-height: 28px; margin: 0;
  display: inline-flex; align-items: center; justify-content: center; cursor: pointer;
}
.ontology-tree-toggle {
  display: inline-grid; place-items: center; width: 20px; height: 28px; min-height: 28px;
  border-radius: 5px; color: #64748b; font-size: 11px; cursor: pointer;
}
.ontology-tree-toggle:hover { background: #e9edff; color: #4338ca; }
.ontology-tree-chevron { transition: transform 0.16s ease; pointer-events: none; }
.ontology-tree-toggle.expanded .ontology-tree-chevron { transform: rotate(90deg); }
.shared-tree-row { display: flex; align-items: center; gap: 6px; width: 100%; min-width: 0; min-height: 34px; padding: 5px 8px; text-align: left; }
.shared-tree-row--ontology-domain { min-height: 40px; background: #eef2ff; }
.shared-tree-main { flex: 1 1 auto; min-width: 0; display: flex; flex-direction: column; align-items: flex-start; gap: 1px; }
.shared-tree-name { max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: #1e293b; font-size: 12.5px; font-weight: 600; }
.shared-tree-type { flex: none; height: 17px; padding: 0 5px; border-radius: 5px; color: #fff; font-size: 9px; line-height: 17px; }
.shared-tree-type.is-domain { background: #2563eb; }
.shared-tree-type.is-object { background: #e0edff; color: #1d4ed8; }
.shared-tree-dot { flex: none; width: 6px; height: 6px; border-radius: 50%; background: #cbd5e1; }
.shared-tree-stats, .shared-tree-en { max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: #94a3b8; font-style: normal; font-size: 9.5px; line-height: 12px; }
.shared-tree-count { flex: none; color: #94a3b8; font-style: normal; font-size: 9.5px; }
</style>



