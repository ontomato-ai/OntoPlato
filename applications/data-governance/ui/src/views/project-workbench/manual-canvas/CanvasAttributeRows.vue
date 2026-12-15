<script setup>
import { computed, ref, watch } from 'vue'
import { moveVisibleCanvasRow, orderedCanvasKeys } from './canvasRowOrder.js'

const props = defineProps({
  scope: { type: String, required: true },
  rows: { type: Array, required: true },
  visibleRows: Array,
  rowKey: { type: String, required: true },
})
const emit = defineEmits(['layout-change'])
const preference = ref([])
const dragging = ref('')
const marker = ref(null)
function cancel() { dragging.value = ''; marker.value = null }
watch(() => props.scope, scope => {
  cancel()
  try { preference.value = JSON.parse(localStorage.getItem(scope)) } catch { preference.value = [] }
}, { immediate: true })
const orderedKeys = computed(() => orderedCanvasKeys(props.rows.map(r => r[props.rowKey]), preference.value))
const shown = computed(() => {
  const rows = new Map((props.visibleRows ?? props.rows).map(r => [r[props.rowKey], r]))
  return orderedKeys.value.filter(key => rows.has(key)).map(key => rows.get(key))
})
watch(shown, () => emit('layout-change'), { flush: 'post' })
function move(from, to, after) {
  const keys = orderedKeys.value
  const result = moveVisibleCanvasRow(keys, shown.value.map(r => r[props.rowKey]), from, to, after)
  if (result.every((key, i) => key === keys[i])) return
  preference.value = result
  try { localStorage.setItem(props.scope, JSON.stringify(result)) } catch { /* Keep the order for this session. */ }
}
function gripKey(event) {
  return event.target.closest('[data-row-grip]')?.closest('[data-order-key]')?.dataset.orderKey
}
function start(event) {
  const key = gripKey(event)
  if (!key || !event.dataTransfer) return
  event.stopPropagation()
  dragging.value = key
  event.dataTransfer.effectAllowed = 'move'
  event.dataTransfer.setData('application/x-datagov-attribute-order', key)
  const row = event.target.closest('[data-order-key]')
  event.dataTransfer.setDragImage(row, 12, row.offsetHeight / 2)
}
function placement(event) {
  const row = event.target.closest('[data-order-key]')
  if (!dragging.value || !row || !event.currentTarget.contains(row)) return null
  const rect = row.getBoundingClientRect()
  return { key: row.dataset.orderKey, after: event.clientY >= rect.top + rect.height / 2 }
}
function over(event) {
  const target = placement(event)
  if (!target) return
  event.preventDefault(); event.stopPropagation()
  event.dataTransfer.dropEffect = 'move'
  marker.value = target.key === dragging.value ? null : target
}
function drop(event) {
  const target = placement(event)
  if (!target) return
  event.preventDefault(); event.stopPropagation()
  move(dragging.value, target.key, target.after)
  cancel()
}
function byKeyboard(event) {
  const key = gripKey(event)
  if (!key || !['ArrowUp', 'ArrowDown'].includes(event.key)) return
  event.preventDefault(); event.stopPropagation()
  const down = event.key === 'ArrowDown'
  const i = shown.value.findIndex(r => r[props.rowKey] === key)
  const other = shown.value[i + (down ? 1 : -1)]
  if (i >= 0 && other) move(key, other[props.rowKey], down)
}
function markerClass(key) {
  return marker.value?.key === key ? (marker.value.after ? 'insert-after' : 'insert-before') : ''
}
</script>

<template>
  <div class="mcv-ordered-rows" @dragstart="start" @dragover="over" @drop="drop" @dragend="cancel"
       @dragleave="!$event.currentTarget.contains($event.relatedTarget) && (marker = null)" @keydown="byKeyboard">
    <slot :rows="shown" :marker-class="markerClass" />
  </div>
</template>

<style scoped>
.mcv-ordered-rows :deep(button[data-row-grip]) {
  flex: 0 0 14px; padding: 0; border: 0; border-radius: 3px; background: transparent;
  color: #94a3b8; font: 14px/20px sans-serif; cursor: grab; user-select: none;
}
.mcv-ordered-rows :deep(button[data-row-grip]:hover), .mcv-ordered-rows :deep(button[data-row-grip]:focus-visible) {
  color: #4f46e5; background: #eef2ff;
}
.mcv-ordered-rows :deep(button[data-row-grip]:active) { cursor: grabbing; }
.mcv-ordered-rows :deep(.insert-before) { box-shadow: inset 0 2px #6366f1; }
.mcv-ordered-rows :deep(.insert-after) { box-shadow: inset 0 -2px #6366f1; }
</style>
