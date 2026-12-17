<script setup>
/**
 * 数据同步各能力页的**统一空态**（2026-10-11）。
 *
 * 归一化前：命名空间 / 同步数据 / 业务术语 / 业务知识 / 目标端数据 各写各的空态，
 * 视觉是"一个大白框里两行灰字"，与主系统空态（`WorkbenchEmptyGuide`：标题 + 说明 + 动作，
 * 居中、无装饰）不一致。这里按同一口径抽成共享件，颜色走系统变量。
 */
defineProps({
  /** 一句话标题，例如「暂无命名空间」 */
  title: { type: String, required: true },
  /** 一句说明：告诉用户下一步可以做什么 */
  description: { type: String, default: '' },
})
</script>

<template>
  <section
    class="sync-empty-state"
    :aria-label="title"
  >
    <strong class="sync-empty-state__title">{{ title }}</strong>
    <p
      v-if="description"
      class="sync-empty-state__desc"
    >
      {{ description }}
    </p>
    <div
      v-if="$slots.action"
      class="sync-empty-state__action"
    >
      <slot name="action" />
    </div>
  </section>
</template>

<style scoped>
.sync-empty-state {
  width: 100%;
  min-height: 220px;
  display: grid;
  align-content: center;
  justify-items: center;
  gap: 4px;
  padding: 32px 24px;
  text-align: center;
}

.sync-empty-state__title {
  color: #334155;
  font-size: 15px;
  font-weight: 600;
  line-height: 22px;
}

.sync-empty-state__desc {
  max-width: 460px;
  margin: 0;
  color: #94a3b8;
  font-size: 13px;
  line-height: 20px;
}

.sync-empty-state__action {
  margin-top: 12px;
}
</style>
