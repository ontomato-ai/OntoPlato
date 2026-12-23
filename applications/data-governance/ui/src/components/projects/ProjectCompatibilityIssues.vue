<script setup>
defineProps({
  issues: { type: Array, default: () => [] },
})
</script>

<template>
  <details v-if="issues.length" class="project-compatibility-issues">
    <summary>{{ $t('查看兼容性问题') }}</summary>
    <ul>
      <li v-for="(issue, index) in issues" :key="index">
        {{ issue.reason || issue.code }}
        <small v-if="issue.locator?.mapping_definition_id != null">
          {{ $t('映射定义 ID {0}', [issue.locator.mapping_definition_id]) }}
        </small>
        <small v-if="issue.locator?.datasource_id != null">
          {{ $t('数据来源 ID {0}', [issue.locator.datasource_id]) }}
        </small>
      </li>
    </ul>
  </details>
</template>

<style scoped>
.project-compatibility-issues summary { cursor: pointer; }
.project-compatibility-issues ul {
  margin: 4px 0 0;
  padding-inline-start: 22px;
  max-height: 160px;
  overflow: auto;
}
.project-compatibility-issues small {
  display: block;
  color: #475569;
}
</style>
