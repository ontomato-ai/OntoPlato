<script setup>
/**
 * 面板折叠/展开图标，与 deepseek-harness 的 `IconPanelLeftOutlineRegular` **同一个图形**
 * （16×16 / viewBox 0 0 16 16 / stroke-width 1 / 圆角面板 + 左侧竖分隔线）。
 *
 * 用法约定（对齐 DSH 的语义）：
 * - 左侧栏与「右栏展开态」的收起按钮用**不镜像**的图形；
 * - 「右栏收起态」的展开按钮用 **scaleX(-1) 水平镜像**，让分隔线落到右边，
 *   表达"把面板从右侧拉出来"（DSH 的 ExpandButton 就是这么做的）。
 */
defineProps({
  mirrored: { type: Boolean, default: false },
})
</script>

<template>
  <svg
    class="panel-toggle-icon"
    :class="{ 'panel-toggle-icon--mirrored': mirrored }"
    width="16"
    height="16"
    viewBox="0 0 16 16"
    fill="none"
    xmlns="http://www.w3.org/2000/svg"
    aria-hidden="true"
    stroke-width="1"
  >
    <path
      d="M13.5 1.5H2.5C1.94772 1.5 1.5 1.94772 1.5 2.5V13.5C1.5 14.0523 1.94772 14.5 2.5 14.5H13.5C14.0523 14.5 14.5 14.0523 14.5 13.5V2.5C14.5 1.94772 14.0523 1.5 13.5 1.5Z"
      stroke="currentColor"
    />
    <path
      d="M5.5 1.5V14.5"
      stroke="currentColor"
    />
  </svg>
</template>

<style scoped>
.panel-toggle-icon {
  display: block;
  width: 15px;
  height: 15px;
}
.panel-toggle-icon--mirrored { transform: scaleX(-1); }
</style>
