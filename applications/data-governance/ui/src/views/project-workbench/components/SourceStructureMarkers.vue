<script setup>
import { changeTypeLabel } from '../workbenchChangeLabels.js'
defineProps({ marker: Object })
const emit = defineEmits(['open'])
const symbols = { added: '+', removed: '−', modified: '~', descendant: '•' }
function label(group) {
  const types = [...new Set(group.changes.map(change => changeTypeLabel((change.raw || change).change_type)))].join('、')
  return `${group.kind === 'descendant' ? '下级' : ''}待处理结构变更 ${group.changes.length} 条 · ${types}`
}
</script>

<template>
  <span v-if="marker" class="source-structure-markers">
    <a-tooltip v-for="group in marker.groups" :key="group.kind" :title="label(group)">
      <button type="button" :class="`is-${group.kind}`" :aria-label="label(group)" @click.stop="emit('open', group.changes)">{{ symbols[group.kind] }}</button>
    </a-tooltip>
  </span>
</template>

<style scoped>
.source-structure-markers { display: inline-flex; flex: none; align-items: center; gap: 2px; }
button { display: inline-grid; place-items: center; width: 21px; height: 24px; border: 0; padding: 0; border-radius: 5px; background: transparent; color: #b45309; font-size: 16px; line-height: 1; cursor: pointer; }
button.is-added { color: #15803d; }
button.is-removed { color: #be123c; }
button:hover, button:focus-visible { background: #eef2ff; }
</style>
