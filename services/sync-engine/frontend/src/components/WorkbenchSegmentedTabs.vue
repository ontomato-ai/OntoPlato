<script setup>
/**
 * 同步独立 bundle 的共享分段控件。
 * 同源：frontend/src/views/project-workbench/components/WorkbenchSegmentedTabs.vue。
 * 保持主应用的属性、事件与视觉设计；独立打包不依赖宿主源码，仅补充单行和防收缩约束。
 */
defineProps({
  /** [{ key, label, count?, icon?, disabled? }] */
  options: { type: Array, default: () => [] },
  modelValue: { type: [String, Number], default: '' },
  ariaLabel: { type: String, default: '分段切换' },
  size: { type: String, default: 'sm' },
  variant: { type: String, default: 'default' },
})

const emit = defineEmits(['update:modelValue', 'change'])

function select(option = {}) {
  if (option.disabled) return
  emit('update:modelValue', option.key)
  emit('change', option.key)
}
</script>

<template>
  <div
    class="segmented-tabs"
    :class="[`segmented-tabs--${size}`, `segmented-tabs--${variant}`]"
    role="tablist"
    :aria-label="ariaLabel"
  >
    <button
      v-for="option in options"
      :key="option.key"
      type="button"
      role="tab"
      class="segmented-tabs__item"
      :class="{ active: modelValue === option.key }"
      :aria-selected="modelValue === option.key"
      :disabled="option.disabled"
      @click="select(option)"
    >
      <component :is="option.icon" v-if="option.icon" />
      <span>{{ option.label }}</span>
      <span
        v-if="option.count !== undefined && option.count !== null"
        class="segmented-tabs__count"
      >{{ option.count }}</span>
    </button>
  </div>
</template>

<style scoped>
.segmented-tabs {
  display: inline-flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 4px;
  padding: 3px;
  border-radius: 8px;
  background: #f1f5f9;
  white-space: nowrap;
}
.segmented-tabs--sm { height: 36px; }
.segmented-tabs--md { height: 38px; }

.segmented-tabs__item {
  display: inline-flex;
  flex: 0 0 auto;
  align-items: center;
  justify-content: center;
  gap: 6px;
  min-width: 72px;
  padding: 0 12px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: #64748b;
  font-size: 13px;
  white-space: nowrap;
  cursor: pointer;
  transition: background-color .14s ease, color .14s ease, border-color .14s ease;
}
.segmented-tabs--sm .segmented-tabs__item { height: 28px; }
.segmented-tabs--md .segmented-tabs__item { height: 30px; }
.segmented-tabs__item:hover:not(:disabled) { color: #4338ca; }
.segmented-tabs__item.active {
  background: #fff;
  color: #4338ca;
  font-weight: 600;
  border: 1px solid #c7d2fe;
}
.segmented-tabs__item:disabled { opacity: .55; cursor: default; }
.segmented-tabs__count { color: #94a3b8; font-size: 11px; font-weight: 400; }
.segmented-tabs--pill { height: 38px; padding: 4px; gap: 4px; border: 1px solid #e2e8f0; border-radius: 999px; background: #fff; }
.segmented-tabs--pill .segmented-tabs__item { height: 28px; padding: 0 12px; border-radius: 999px; font-size: 12px; }
.segmented-tabs--pill .segmented-tabs__item.active { border: 0; background: #eef2ff; color: #4338ca; }
.segmented-tabs--pill .segmented-tabs__count { font-size: 10.5px; }
</style>
