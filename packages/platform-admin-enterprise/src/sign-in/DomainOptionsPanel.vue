<template>
  <fieldset class="domain-options" :disabled="loading">
    <legend>{{ t("signIn.chooseDomain") }}</legend>
    <button
      v-for="domain in domains"
      :key="domain.id"
      type="button"
      @click="emit('select', domain)"
    >
      {{ domain.name }}
    </button>
  </fieldset>
  <button type="button" class="link-button" :disabled="loading" @click="emit('back')">
    {{ t("signIn.back") }}
  </button>
</template>

<script setup lang="ts">
import type { LoginDomain } from "@enterprise/platform-auth-enterprise";
import { useI18n } from "vue-i18n";

defineProps<{
  domains: LoginDomain[];
  loading?: boolean;
}>();

const emit = defineEmits<{
  select: [domain: LoginDomain];
  back: [];
}>();

const { t } = useI18n();
</script>

<style scoped>
.domain-options {
  min-width: 0;
  margin: 0;
  padding: 0;
  border: none;
  color: var(--el-text-color-primary);
  max-height: 180px;
  overflow: auto;
}

.domain-options legend {
  padding: 0;
  margin: 0 0 var(--spacing-sm);
  color: var(--el-text-color-secondary);
  font-size: var(--text-sm);
  line-height: var(--leading-sm);
}

.domain-options button {
  display: block;
  width: 100%;
  min-height: var(--control-height-lg);
  padding: var(--spacing-sm) var(--spacing-md);
  border: 1px solid var(--el-border-color);
  border-radius: var(--radius-md);
  background: var(--el-bg-color);
  color: var(--el-text-color-primary);
  font: inherit;
  text-align: left;
  cursor: pointer;
  overflow-wrap: anywhere;
}

.domain-options button + button {
  margin-top: 8px;
}

.domain-options:not(:disabled) button:hover {
  border-color: var(--el-color-primary);
  background: var(--el-color-primary-light-9);
}

.domain-options button:focus-visible {
  outline: 2px solid var(--el-color-primary);
  outline-offset: -3px;
}

.domain-options:disabled button {
  opacity: 0.5;
  cursor: not-allowed;
}

.link-button {
  align-self: flex-start;
  padding: 0;
  border: none;
  background: none;
  color: var(--brand-link);
  font: inherit;
  cursor: pointer;
}

.link-button:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}
</style>
