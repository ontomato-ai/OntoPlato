<template>
  <div class="inspector-history-list">
    <div
      v-for="row in rows"
      :key="row.key"
      class="inspector-history-row"
    >
      <div>
        <strong>{{ row.title }}</strong>
        <span>{{ row.description }}</span>
      </div>
      <em>{{ row.time }}</em>
    </div>
    <p
      v-if="!rows.length"
      class="inspector-note"
    > {{ $t('暂无历史记录') }} </p>
  </div>
</template>

<script setup>
defineProps({
  rows: {
    type: Array,
    default: () => [],
  },
})
</script>

<style scoped>
.inspector-history-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-top: 6px;
}

.inspector-history-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 8px;
  align-items: center;
  padding: 7px 8px;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  background: #fff;
}

.inspector-history-row div {
  min-width: 0;
}

.inspector-history-row strong,
.inspector-history-row span {
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.inspector-history-row strong {
  color: #0f172a;
  font-size: 12px;
  line-height: 18px;
}

.inspector-history-row span,
.inspector-history-row em {
  color: #64748b;
  font-size: 11px;
  font-style: normal;
  line-height: 16px;
}

.inspector-note {
  margin: 0;
  color: #64748b;
  font-size: 12px;
  line-height: 20px;
}
</style>
