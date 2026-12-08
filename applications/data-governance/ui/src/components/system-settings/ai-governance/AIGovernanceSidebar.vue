<script setup lang="ts">
export interface NavItemWithCount {
  key: string; label: string; count: number; sub?: string
}
defineProps<{ items: NavItemWithCount[]; activeKey: string }>()
const emit = defineEmits<{ select: [key: string] }>()
</script>

<template>
  <aside class="sidebar">
    <button
      v-for="item in items"
      :key="item.key"
      class="nav-btn"
      :class="{ active: activeKey === item.key }"
      @click="emit('select', item.key)"
    >
      <span class="nav-label">{{ item.label }}</span>
      <span class="nav-badge">{{ item.count }}</span>
      <span v-if="item.sub" class="nav-sub">{{ item.sub }}</span>
    </button>
  </aside>
</template>

<style scoped>
.sidebar {
  width: 180px; flex-shrink: 0;
  background: #fff; border: 1px solid #e2e8f0; border-radius: 12px;
  padding: 8px; display: flex; flex-direction: column; gap: 2px;
}
.nav-btn {
  display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
  width: 100%; border: none; background: transparent; border-radius: 8px;
  padding: 8px 10px; cursor: pointer; transition: background 0.15s; text-align: left;
}
.nav-btn:hover { background: #f1f5f9; }
.nav-btn.active { background: #eff6ff; }
.nav-label { font-size: 13px; color: #475569; font-weight: 400; }
.nav-btn.active .nav-label { color: #1d4ed8; font-weight: 600; }
.nav-badge {
  margin-left: auto; font-size: 11px; font-weight: 600;
  background: #f1f5f9; color: #64748b; border-radius: 10px;
  padding: 1px 7px; min-width: 20px; text-align: center;
}
.nav-btn.active .nav-badge { background: #dbeafe; color: #1d4ed8; }
.nav-sub { width: 100%; font-size: 10px; color: #94a3b8; padding-left: 2px; }
</style>
