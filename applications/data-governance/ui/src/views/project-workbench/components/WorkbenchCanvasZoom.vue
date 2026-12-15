<script setup>
import { MinusOutlined, PlusOutlined } from '@ant-design/icons-vue'

defineProps({
  value: { type: Number, default: 1 },
  disabled: { type: Boolean, default: false },
  floating: { type: Boolean, default: false },
  // 嵌入浮动工具栏：去掉外框/背景/阴影，由宿主工具栏统一外观
  embedded: { type: Boolean, default: false },
  top: { type: Number, default: 12 },
  right: { type: Number, default: null },
})

defineEmits(['zoom-out', 'reset', 'zoom-in'])
</script>

<template>
  <div
    class="workbench-canvas-zoom"
    :class="{
      'workbench-canvas-zoom--floating': floating,
      'workbench-canvas-zoom--embedded': embedded,
    }"
    :style="floating ? {
      top: `${top}px`,
      right: right == null ? 'var(--workbench-canvas-overlay-right, 12px)' : `${right}px`,
    } : undefined"
    role="group"
    :aria-label="$t('画布缩放')"
  >
    <a-tooltip :title="$t('缩小')">
      <button
        type="button"
        class="workbench-canvas-zoom__button"
        :disabled="disabled"
        :aria-label="$t('缩小画布')"
        @click="$emit('zoom-out')"
      >
        <MinusOutlined />
      </button>
    </a-tooltip>
    <a-tooltip :title="$t('适配画布')">
      <button
        type="button"
        class="workbench-canvas-zoom__value"
        :disabled="disabled"
        :aria-label="$t('适配画布')"
        @click="$emit('reset')"
      >
        {{ Math.round(value * 100) }}%
      </button>
    </a-tooltip>
    <a-tooltip :title="$t('放大')">
      <button
        type="button"
        class="workbench-canvas-zoom__button"
        :disabled="disabled"
        :aria-label="$t('放大画布')"
        @click="$emit('zoom-in')"
      >
        <PlusOutlined />
      </button>
    </a-tooltip>
  </div>
</template>

<style scoped>
.workbench-canvas-zoom {
  flex: 0 0 auto;
  height: 32px;
  display: inline-grid;
  grid-template-columns: 32px 52px 32px;
  overflow: hidden;
  border: 1px solid #d8e0ec;
  border-radius: 6px;
  background: #fff;
}

.workbench-canvas-zoom--floating {
  position: absolute;
  z-index: 11;
  box-shadow: 0 6px 18px rgba(15, 23, 42, 0.08);
}

.workbench-canvas-zoom--embedded {
  height: 32px;
  border: 0;
  border-radius: 0;
  background: transparent;
}

.workbench-canvas-zoom__button,
.workbench-canvas-zoom__value {
  height: 30px;
  display: inline-grid;
  place-items: center;
  padding: 0;
  border: 0;
  border-right: 1px solid #e8edf4;
  background: transparent;
  color: #475569;
  font-size: 12px;
  font-weight: 600;
  line-height: 30px;
  letter-spacing: 0;
  cursor: pointer;
}

.workbench-canvas-zoom__button:last-child {
  border-right: 0;
}

.workbench-canvas-zoom__button:hover:not(:disabled),
.workbench-canvas-zoom__value:hover:not(:disabled) {
  background: #f1f5f9;
  color: #4f46e5;
}

.workbench-canvas-zoom__button:disabled,
.workbench-canvas-zoom__value:disabled {
  color: #cbd5e1;
  cursor: not-allowed;
}

.workbench-canvas-zoom__button :deep(svg) {
  font-size: 12px;
}
</style>
