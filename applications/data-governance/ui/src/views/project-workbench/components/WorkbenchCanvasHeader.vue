<script setup>
import { t } from '@/i18n'
defineProps({
  title: { type: String, default: '' },
  wrap: { type: Boolean, default: false },
})
</script>

<template>
  <header
    class="workbench-canvas-header"
    :class="{ 'workbench-canvas-header--no-title': !title, 'workbench-canvas-header--wrap': wrap }"
    data-workbench-canvas-header
    role="toolbar"
    :aria-label="title ? $t('\u007b0\u007d工具栏', [title]) : $t('工具栏')"
  >
    <div class="workbench-canvas-header__identity">
      <strong v-if="title" class="workbench-canvas-header__title">{{ title }}</strong>
      <div
        v-if="$slots.meta"
        class="workbench-canvas-header__meta"
      >
        <slot name="meta" />
      </div>
    </div>

    <div v-if="$slots.primary || !wrap" class="workbench-canvas-header__primary">
      <slot name="primary" />
    </div>

    <div class="workbench-canvas-header__actions">
      <slot name="actions" />
    </div>
  </header>
</template>

<style scoped>
.workbench-canvas-header {
  position: relative;
  z-index: 12;
  box-sizing: border-box;
  flex: 0 0 var(--workbench-title-row-height, 56px);
  width: 100%;
  min-width: 0;
  max-width: 100%;
  height: var(--workbench-title-row-height, 56px);
  display: grid;
  grid-template-columns: minmax(176px, auto) minmax(180px, 1fr) max-content;
  align-items: center;
  gap: 16px;
  padding: 0 16px;
  border-bottom: 1px solid #e2e8f0;
  background: #fff;
  color: #0f172a;
  white-space: nowrap;
}

.workbench-canvas-header--no-title {
  grid-template-columns: max-content minmax(180px, 1fr) max-content;
}

.workbench-canvas-header__identity,
.workbench-canvas-header__meta,
.workbench-canvas-header__primary,
.workbench-canvas-header__actions {
  min-width: 0;
  display: flex;
  align-items: center;
}

.workbench-canvas-header__identity {
  justify-content: flex-start;
  gap: 10px;
  overflow: hidden;
}

.workbench-canvas-header__title {
  flex: 0 0 auto;
  color: #0f172a;
  font-size: 14px;
  font-weight: 650;
  line-height: 20px;
  letter-spacing: 0;
}

.workbench-canvas-header__meta {
  gap: 8px;
  overflow: hidden;
  color: #64748b;
  font-size: 12px;
}

.workbench-canvas-header__primary {
  justify-content: center;
  gap: 8px;
}

.workbench-canvas-header__actions {
  justify-content: flex-end;
  gap: 8px;
}

.workbench-canvas-header--wrap {
  display: flex;
  flex: 0 0 auto;
  flex-wrap: wrap;
  justify-content: space-between;
  height: auto;
  min-height: var(--workbench-title-row-height, 56px);
  gap: 6px 12px;
  padding-block: 6px;
}

.workbench-canvas-header--wrap .workbench-canvas-header__identity,
.workbench-canvas-header--wrap .workbench-canvas-header__meta,
.workbench-canvas-header--wrap .workbench-canvas-header__primary,
.workbench-canvas-header--wrap .workbench-canvas-header__actions {
  flex-wrap: wrap;
  max-width: 100%;
  overflow: visible;
}

.workbench-canvas-header--wrap .workbench-canvas-header__actions {
  margin-inline-start: auto;
}

.workbench-canvas-header :deep(.ant-select-selector),
.workbench-canvas-header :deep(.ant-input-affix-wrapper) {
  min-height: 32px;
  border-radius: 6px;
}

.workbench-canvas-header :deep(.ant-select-single) {
  height: 32px;
  align-self: center;
}

.workbench-canvas-header :deep(.ant-select-single .ant-select-selector) {
  height: 32px !important;
  display: flex;
  align-items: center;
}

.workbench-canvas-header :deep(.ant-select-single .ant-select-selection-search-input) {
  height: 30px;
}

.workbench-canvas-header :deep(.ant-btn) {
  height: 32px;
  border-radius: 6px;
}
</style>
