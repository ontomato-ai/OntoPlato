<script setup lang="ts">
import { Inbox } from "lucide-vue-next";

defineProps<{ description: string; hint?: string }>();
</script>

<template>
  <section class="knowledge-empty" role="status">
    <Inbox class="knowledge-empty__icon" :size="40" :stroke-width="1.25" aria-hidden="true" />
    <h3 class="knowledge-empty__title">{{ description }}</h3>
    <p v-if="hint" class="knowledge-empty__hint">{{ hint }}</p>
    <div v-if="$slots.default" class="knowledge-empty__actions"><slot /></div>
  </section>
</template>

<style scoped>
.knowledge-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  box-sizing: border-box;
  width: 100%;
  min-height: 240px;
  padding: var(--spacing-2xl) var(--spacing-lg);
  text-align: center;
  line-height: var(--leading-base);
  color: var(--el-text-color-primary);
}
.knowledge-empty__icon { flex-shrink: 0; color: var(--el-text-color-placeholder); margin-bottom: var(--spacing-lg); }
.knowledge-empty__title { margin: 0; font-size: var(--text-base); font-weight: var(--font-semibold); line-height: var(--leading-base); overflow-wrap: anywhere; }
.knowledge-empty__hint { margin: var(--spacing-sm) 0 0; max-width: 440px; font-size: var(--text-sm); line-height: var(--leading-base); color: var(--el-text-color-secondary); overflow-wrap: anywhere; }
.knowledge-empty__actions { display: flex; justify-content: center; flex-wrap: wrap; gap: var(--spacing-sm); margin-top: var(--spacing-lg); }
.knowledge-empty__actions :deep(.el-button + .el-button) { margin-left: 0; }
</style>
