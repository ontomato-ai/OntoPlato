<script setup lang="ts">
import { ElButton, ElDialog } from "element-plus";
import { ArrowLeft } from "lucide-vue-next";
import { text } from "./text";

defineProps<{ title: string; project: string; back?: string }>();
defineEmits<{ close: [] }>();
</script>
<template>
  <el-dialog
    :model-value="true"
    fullscreen
    append-to-body
    :show-close="false"
    class="taxis-reader"
    :title="title"
    @close="$emit('close')"
  >
    <template #header="{ titleId }">
      <div class="reading-header">
        <el-button link type="primary" @click="$emit('close')"
          ><ArrowLeft :size="16" />{{ back || text("返回列表") }}</el-button
        >
        <span>{{ project }}</span>
      </div>
      <h1 :id="titleId">{{ title }}</h1>
    </template>
    <div class="reading-body"><slot /></div>
  </el-dialog>
</template>
<style scoped>
:global(.el-dialog.taxis-reader) {
  padding: 0;
}
:global(.taxis-reader .el-dialog__header) {
  padding: 20px 24px 0;
}
:global(.taxis-reader .el-dialog__body) {
  padding: 0 24px 48px;
}
.reading-header,
h1,
.reading-body {
  max-width: 780px;
  margin-inline: auto;
  overflow-wrap: anywhere;
  color: var(--el-text-color-primary);
}
.reading-header {
  display: flex;
  align-items: center;
  gap: 22px;
  color: var(--el-text-color-regular);
  font-size: 14px;
}
.reading-header svg {
  margin-inline-end: 6px;
}
h1 {
  font-size: 24px;
  font-weight: 600;
  margin-block: 28px 16px;
}
.reading-body {
  line-height: 1.8;
  font-size: 16px;
}
.reading-body :deep(dl) {
  margin: 0;
}
.reading-body :deep(dt) {
  font-size: 14px;
  color: var(--el-text-color-secondary);
  margin-top: 14px;
}
.reading-body :deep(dd) {
  margin: 2px 0;
  white-space: pre-wrap;
}
</style>
