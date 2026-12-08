<script setup lang="ts">
import { computed } from "vue";
import { TablePreview } from "@ontomato/foundation-ui/preview";
const props = defineProps<{ value: unknown }>();
const table = computed(() => {
  try {
    const data = typeof props.value === "string" ? JSON.parse(props.value) : props.value;
    if (!data || !Array.isArray(data.headers) || !Array.isArray(data.rows)) return null;
    return { columns: data.headers as string[], rows: data.rows as string[][] };
  } catch { return null; }
});
</script>

<template>
  <TablePreview v-if="table" class="structured-table" :table="table" :page-size="20" wrap />
</template>

<style scoped>
.structured-table { margin-block: var(--spacing-sm); }
</style>
