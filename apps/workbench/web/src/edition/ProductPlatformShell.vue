<script setup lang="ts">
import IngestionNotifications from "../episteme/IngestionNotifications.vue";
import { PlatformShellLayout } from "@ontomato/platform-web";
import { useExternalApps } from "./external";
import { citationPages } from "../episteme/citation-pages";
import ProductApplicationIdentity from "./ProductApplicationIdentity.vue";

/**
 * The product platform shell: the shared platform layout plus product external applications (the data governance platform).
 * Permission administration is driven by catalog declarations and generic frame panels. Brand assets live in public/,
 * use page-relative paths so they follow the deployment prefix, and include a dark-theme variant.
 */
const brand = { name: "OntoPlato", logo: "./ontoplato-mark.svg" };

const external = useExternalApps();
</script>

<template>
  <IngestionNotifications />
  <PlatformShellLayout class="product-branded-shell" :brand="brand" :renderers="external" :conversation-pages="citationPages">
    <template #application-identity="{ application }">
      <ProductApplicationIdentity :application="application" />
    </template>
  </PlatformShellLayout>
</template>
<style scoped>
.product-branded-shell :deep(.rail-brand .brand-logo) {
  max-inline-size: 22px;
  max-block-size: 22px;
}

.product-branded-shell :deep(.brand-name) {
  color: transparent;
  background: var(--el-text-color-primary);
  mask: url('../../public/ontoplato-wordmark.svg') left center / contain no-repeat;
  flex: 0 0 88px;
  width: 88px;
  height: 20px;
  overflow: hidden;
}
</style>
<style>
.el-button--success.is-plain,.el-button--success.is-text,.el-button--success.is-link{color:var(--el-color-success-text)}
.el-button--success:not(.is-plain, .is-text, .is-link) {
  --el-button-text-color: var(--el-color-black);
  --el-button-hover-text-color: var(--el-color-black);
  --el-button-active-text-color: var(--el-color-black);
}
</style>
