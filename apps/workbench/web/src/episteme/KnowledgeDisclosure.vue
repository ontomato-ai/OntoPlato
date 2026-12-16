<script setup lang="ts">
import { ref, useId } from "vue";
import { ChevronRight } from "lucide-vue-next";
defineProps<{ title: string; count?: number | string }>();
const open = ref(false), contentId = useId();
</script>

<template>
  <section class="knowledge-disclosure" :class="{ open }">
    <button type="button" class="disclosure-toggle" :aria-expanded="open" :aria-controls="contentId" @click="open = !open">
      <ChevronRight :size="16" class="disclosure-chevron" aria-hidden="true" />
      <span class="disclosure-title">{{ title }}</span>
      <span v-if="count !== undefined" class="disclosure-count">{{ count }}</span>
    </button>
    <div v-show="open" :id="contentId" class="disclosure-content"><slot /></div>
  </section>
</template>

<style scoped>
.knowledge-disclosure { min-width: 0; border-block: 1px solid var(--el-border-color-lighter); }
.disclosure-toggle { display: flex; align-items: center; gap: var(--spacing-sm); width: 100%; min-height: var(--control-height, 32px); padding: var(--spacing-sm) 0; border: 0; background: transparent; color: var(--el-text-color-regular); font: inherit; font-size: var(--text-sm); text-align: start; cursor: pointer; }
.disclosure-toggle:hover { color: var(--el-text-color-primary); }
.disclosure-toggle:focus-visible { outline: 2px solid var(--el-color-primary); outline-offset: 2px; border-radius: var(--radius-sm); }
.disclosure-chevron { flex: none; color: var(--el-text-color-secondary); transition: transform var(--motion-fast, 120ms) ease; }
.open .disclosure-chevron { transform: rotate(90deg); }
.disclosure-title { flex: 1; min-width: 0; overflow-wrap: anywhere; font-weight: var(--font-medium); }
.disclosure-count { color: var(--el-text-color-secondary); font-variant-numeric: tabular-nums; }
.disclosure-content { container-type: inline-size; padding-block: var(--spacing-xs) var(--spacing-md); }
@media (prefers-reduced-motion: reduce) { .disclosure-chevron { transition: none; } }
</style>
