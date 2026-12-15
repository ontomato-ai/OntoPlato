<script setup>
defineProps({
  label: { type: String, required: true },
  pinned: Boolean,
})
const emit = defineEmits(['toggle', 'dragstart', 'dragend'])
</script>

<template>
  <a-tooltip :title="`拖到画布，或点击${label}`" :trigger="['hover', 'focus']">
    <button
      type="button"
      class="mcv-card-grip"
      draggable="true"
      :aria-label="label"
      :aria-pressed="pinned"
      @click.stop="emit('toggle')"
      @dragstart.stop="emit('dragstart', $event)"
      @dragend.stop="emit('dragend')"
    >
      <span class="grip-dots" aria-hidden="true">
        <i v-for="dot in 6" :key="dot" />
      </span>
    </button>
  </a-tooltip>
</template>

<style scoped>
.mcv-card-grip {
  display: inline-grid;
  place-items: center;
  flex: 0 0 20px;
  width: 20px;
  height: 26px;
  padding: 0;
  border: 1px solid transparent;
  border-radius: 4px;
  background: transparent;
  color: #64748b;
  cursor: grab;
}
.mcv-card-grip:active { cursor: grabbing; }
.mcv-card-grip:hover, .mcv-card-grip:focus-visible, .mcv-card-grip[aria-pressed='true'] {
  color: #4338ca;
  background: #eef2ff;
  border-color: #c7d2fe;
}
.grip-dots { display: grid; grid-template-columns: repeat(2, 2px); gap: 2px; pointer-events: none; }
.grip-dots i { width: 2px; height: 2px; border-radius: 50%; background: currentColor; }
</style>
