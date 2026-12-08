<script setup>
import { computed } from 'vue'
import { BranchesOutlined, CheckCircleOutlined, ExclamationCircleOutlined, StopOutlined } from '@ant-design/icons-vue'
import { modelingScopeTone, modelingScopeTooltip } from '../modelingScopeState.js'

const props = defineProps({
  kind: { type: String, required: true },
  scope: { type: Object, default: () => ({}) },
  status: { type: String, default: '' },
  focused: Boolean,
  readonly: Boolean,
  title: { type: String, default: '' },
  label: { type: String, default: '' },
})
const emit = defineEmits(['activate'])
const tone = computed(() => modelingScopeTone(props.scope))
const tooltip = computed(() => props.title || (props.kind === 'scope' ? modelingScopeTooltip(props.scope) : ''))
const scopeIcon = computed(() => ({
  unknown: ExclamationCircleOutlined,
  mixed: BranchesOutlined,
  exclude: StopOutlined,
  'inherited-exclude': StopOutlined,
}[tone.value] || CheckCircleOutlined))
</script>

<template>
  <a-tooltip placement="right" :title="tooltip" :trigger="['hover', 'focus']">
    <component
      :is="readonly ? 'span' : 'button'"
      :type="readonly ? undefined : 'button'"
      :tabindex="readonly ? 0 : undefined"
      :class="kind === 'scope'
        ? ['modeling-scope-chip', `modeling-scope-chip--${tone}`]
        : ['tree-mapping-chip', status, { focused }]"
      :aria-label="label || tooltip"
      @click.stop="!readonly && emit('activate', $event)"
      @keydown.enter.stop
      @keydown.space.stop
    >
      <component :is="scopeIcon" v-if="kind === 'scope'" />
      <span v-else class="tree-mapping-dot" />
    </component>
  </a-tooltip>
</template>

<style scoped>
.modeling-scope-chip,
.tree-mapping-chip {
  flex-shrink: 0;
  display: inline-grid;
  place-items: center;
  padding: 0;
  border: 1px solid #e2e8f0;
  border-radius: 50%;
  background: #f8fafc;
  color: #94a3b8;
  font-size: 11px;
  cursor: pointer;
}
.modeling-scope-chip { width: 20px; height: 20px; border-color: #dbe2ea; color: #64748b; }
.modeling-scope-chip--include { border-color: #bbf7d0; background: #f0fdf4; color: #15803d; }
.modeling-scope-chip--exclude { border-color: #fecaca; background: #fff1f2; color: #b91c1c; }
.modeling-scope-chip--inherited-exclude { border-color: #fde68a; background: #fffbeb; color: #a16207; }
.modeling-scope-chip--mixed { border-color: #c7d2fe; background: #eef2ff; color: #4f46e5; }
.modeling-scope-chip--unknown { border-color: #d9dee8; background: #f3f4f6; color: #7a8295; }
.tree-mapping-chip { width: 18px; height: 18px; }
.tree-mapping-chip.mapped { border-color: #bfdbfe; background: #eff6ff; color: #2563eb; }
.tree-mapping-chip.ignored { border-color: #fde68a; background: #fffbeb; color: #b45309; }
.tree-mapping-chip.conflict { border-color: #fecaca; background: #fff1f2; color: #b91c1c; }
.tree-mapping-chip.focused { border-color: #818cf8; background: #eef2ff; }
.tree-mapping-chip.focused:not(.conflict):not(.ignored) { color: #4f46e5; }
.tree-mapping-dot { width: 7px; height: 7px; border-radius: 50%; background: currentColor; }
button:hover, button:focus-visible { border-color: #4f46e5; }
span.modeling-scope-chip { cursor: default; }
</style>
