<template>
  <section class="execution-tree" :aria-label="$t('执行树')">
    <header class="execution-tree-head">
      <strong>{{ $t('执行树') }}</strong>
      <span>{{ $t('\u007b0\u007d 个节点', [flattened.length]) }}</span>
    </header>
    <div class="execution-tree-scroll">
      <a-skeleton v-if="loading && !flattened.length" :paragraph="{ rows: 8 }" active />
      <div
        v-for="row in flattened"
        :key="row.node.id"
        class="tree-row-wrap"
      >
        <button
          type="button"
          class="tree-row"
          :class="{ active: row.node.id === selectedId }"
          :style="{ paddingLeft: `${10 + row.depth * 20}px` }"
          @click="emit('select', row.node)"
        >
          <span class="tree-toggle-slot">
            <span
              v-if="row.node.children?.length"
              class="tree-toggle"
              role="button"
              tabindex="0"
              :aria-label="expanded.has(row.node.id) ? $t('收起节点') : $t('展开节点')"
              @click.stop="toggle(row.node.id)"
              @keydown.enter.stop="toggle(row.node.id)"
            >
              <DownOutlined v-if="expanded.has(row.node.id)" />
              <RightOutlined v-else />
            </span>
          </span>
          <span class="tree-icon" :class="`kind-${row.node.kind}`">
            <component :is="iconFor(row.node.kind)" />
          </span>
          <span class="tree-copy">
            <strong :title="row.node.technical_name || row.node.display_name || row.node.name">
              {{ row.node.display_name || row.node.name || kindLabel(row.node.kind) }}
            </strong>
            <small>
              <template v-if="row.node.technical_name">{{ row.node.technical_name }} · </template>
              {{ kindLabel(row.node.kind) }}
              <template v-if="row.node.duration_ms"> · {{ formatDuration(row.node.duration_ms) }}</template>
            </small>
          </span>
          <span class="tree-state" :class="`status-${row.node.status}`" :title="statusLabel(row.node.status)" />
        </button>
      </div>
      <a-empty v-if="!loading && !flattened.length" :description="$t('暂无执行节点')" />
    </div>
  </section>
</template>

<script setup>
import {
  ApiOutlined,
  BranchesOutlined,
  CodeOutlined,
  DatabaseOutlined,
  DownOutlined,
  SafetyCertificateOutlined,
  ThunderboltOutlined,
  ToolOutlined,
  RightOutlined,
} from '@ant-design/icons-vue'
import AiSparkleIcon from '@/components/icons/AiSparkleIcon.vue'
import { computed, ref, watch } from 'vue'
import { t } from '@/i18n'

const props = defineProps({
  nodes: { type: Array, default: () => [] },
  selectedId: { type: String, default: '' },
  loading: { type: Boolean, default: false },
})

const emit = defineEmits(['select'])
const expanded = ref(new Set())

watch(
  () => props.nodes,
  (nodes) => {
    const ids = new Set()
    const visit = (items) => (items || []).forEach((item) => {
      if (item?.children?.length) ids.add(item.id)
      visit(item?.children)
    })
    visit(nodes)
    expanded.value = ids
  },
  { immediate: true, deep: true },
)

const flattened = computed(() => {
  const rows = []
  const visit = (items, depth = 0) => {
    for (const node of items || []) {
      if (!node || !node.id) continue
      rows.push({ node, depth })
      if (node.children?.length && expanded.value.has(node.id)) visit(node.children, depth + 1)
    }
  }
  visit(props.nodes)
  return rows
})

function toggle(id) {
  const next = new Set(expanded.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  expanded.value = next
}

function iconFor(kind) {
  return {
    agent: AiSparkleIcon,
    quality: SafetyCertificateOutlined,
    llm: ThunderboltOutlined,
    tool: ToolOutlined,
    retriever: DatabaseOutlined,
    python: CodeOutlined,
    bash: CodeOutlined,
    evaluation: SafetyCertificateOutlined,
    event: BranchesOutlined,
  }[kind] || ApiOutlined
}

function kindLabel(kind) {
  return {
    agent: 'Agent',
    quality: t('质检'),
    llm: t('模型调用'),
    tool: t('工具调用'),
    retriever: t('依据检索'),
    python: 'Python',
    bash: 'Shell',
    evaluation: t('评估'),
    event: t('运行事件'),
  }[kind] || t('执行节点')
}

function statusLabel(value) {
  return {
    succeeded: t('已完成'), completed: t('已完成'), ok: t('已完成'), running: t('执行中'),
    failed: t('失败'), error: t('失败'), cancelled: t('已取消'), timed_out: t('已超时'),
    timeout: t('已超时'), interrupted: t('已中断'), ended: t('已结束'), queued: t('排队中'),
  }[String(value || '').toLowerCase()] || t('等待中')
}

function formatDuration(value) {
  const duration = Number(value || 0)
  if (duration >= 1000) return `${(duration / 1000).toFixed(duration >= 10000 ? 0 : 1)} s`
  return `${Math.round(duration)} ms`
}
</script>

<style scoped>
.execution-tree { min-width: 0; height: 100%; display: flex; flex-direction: column; background: #fff; border-right: 1px solid #e6eaf0; }
.execution-tree-head { flex: 0 0 48px; display: flex; align-items: center; justify-content: space-between; padding: 0 14px; border-bottom: 1px solid #e6eaf0; }
.execution-tree-head strong { color: #1f2937; font-size: 13px; }
.execution-tree-head span { color: #98a2b3; font-size: 10px; }
.execution-tree-scroll { min-height: 0; flex: 1; overflow: auto; padding: 7px 6px 16px; }
.tree-row { width: 100%; min-height: 46px; display: grid; grid-template-columns: 16px 28px minmax(0, 1fr) 8px; align-items: center; gap: 6px; padding-top: 5px; padding-right: 9px; padding-bottom: 5px; border: 0; border-radius: 5px; background: transparent; color: #475467; cursor: pointer; text-align: left; }
.tree-row:hover { background: #f7f9fc; }
.tree-row.active { background: var(--color-accent-soft, #eef2ff); color: var(--color-accent, #4f46e5); }
.tree-toggle-slot { width: 16px; display: grid; place-items: center; }
.tree-toggle { width: 18px; height: 24px; display: grid; place-items: center; color: #98a2b3; font-size: 9px; }
.tree-icon { width: 26px; height: 26px; display: grid; place-items: center; border-radius: 5px; background: #f2f4f7; color: #667085; font-size: 13px; }
.tree-icon.kind-agent { background: var(--color-accent-soft, #eef2ff); color: var(--color-accent, #4f46e5); }
.tree-icon.kind-quality, .tree-icon.kind-evaluation { background: #ecfdf3; color: #027a48; }
.tree-icon.kind-llm { background: #fff4e8; color: #b54708; }
.tree-icon.kind-python, .tree-icon.kind-bash { background: #f4f3ff; color: #5925dc; }
.tree-copy { min-width: 0; display: grid; gap: 2px; }
.tree-copy strong { overflow: hidden; color: #344054; font-size: 11px; font-weight: 600; text-overflow: ellipsis; white-space: nowrap; }
.tree-row.active .tree-copy strong { color: var(--color-accent, #4f46e5); }
.tree-copy small { overflow: hidden; color: #98a2b3; font-size: 9px; text-overflow: ellipsis; white-space: nowrap; }
.tree-state { width: 7px; height: 7px; border-radius: 50%; background: #98a2b3; }
.tree-state.status-succeeded, .tree-state.status-completed, .tree-state.status-ok { background: #12b76a; }
.tree-state.status-running { background: #f79009; }
.tree-state.status-failed, .tree-state.status-error, .tree-state.status-timed_out, .tree-state.status-timeout, .tree-state.status-interrupted { background: #f04438; }
</style>

