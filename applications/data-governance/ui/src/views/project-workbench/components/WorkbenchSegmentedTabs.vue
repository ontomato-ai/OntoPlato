<script setup>
/**
 * 分段切换控件（用户 2026-09-25）：
 * 从「资料库」的来源筛选样式抽出来的共享件 —— 浅灰轨道 + 白色选中胶囊 + 数量角标。
 * 三处复用：资料库来源筛选、知识资产三分 TAB、以及后续同类切换。
 */
defineProps({
  /** [{ key, label, count? }] */
  options: { type: Array, default: () => [] },
  modelValue: { type: [String, Number], default: '' },
  ariaLabel: { type: String, default: '分段切换' },
  /** 尺寸：sm 用于面板内（28px 药丸），md 用于画布顶栏（30px） */
  size: { type: String, default: 'sm' },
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
    :class="`segmented-tabs--${size}`"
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
      <component
        :is="option.icon"
        v-if="option.icon"
      />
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
  max-width: 100%;
  min-width: 0;
  overflow-x: auto;
  align-items: center;
  gap: 4px;
  padding: 3px;
  border-radius: 8px;
  background: #f1f5f9;
}
.segmented-tabs--sm { height: 36px; }
.segmented-tabs--md { height: 38px; }

.segmented-tabs__item {
  display: inline-flex;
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
</style>
