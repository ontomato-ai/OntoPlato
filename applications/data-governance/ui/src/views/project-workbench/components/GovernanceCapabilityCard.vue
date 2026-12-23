<script setup>
defineProps({
  label: { type: String, required: true },
  description: { type: String, default: '' },
  ariaLabel: { type: String, default: '' },
})
const emit = defineEmits(['activate'])
</script>

<template>
  <button class="empty-capability-card" type="button" :aria-label="ariaLabel || label" @click="emit('activate')">
    <slot name="icon" />
    <span class="empty-capability-label">{{ label }}</span>
    <span class="empty-capability-desc">{{ description }}</span>
  </button>
</template>

<style scoped>
.empty-capability-card {
  display: grid;
  justify-items: start;
  gap: 4px;
  padding: 14px 16px;
  border: 1px solid var(--color-border, #e2e8f0);
  border-radius: var(--radius-lg, 8px);
  background: var(--color-background, #fff);
  text-align: left;
  cursor: pointer;
  transition: background-color .14s ease, border-color .14s ease;
}
.empty-capability-card:hover { background: var(--color-accent-soft, #eef2ff); border-color: var(--color-accent-border, #c7d2fe); }
:slotted(.empty-capability-icon) { color: var(--color-accent, #4f46e5); font-size: 18px; }
.empty-capability-label { color: var(--text-primary, #020617); font-size: 15px; font-weight: 600; line-height: 22px; }
.empty-capability-desc { color: var(--text-tertiary, #94a3b8); font-size: 12px; line-height: 18px; }
</style>
