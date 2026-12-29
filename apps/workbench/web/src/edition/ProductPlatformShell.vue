<script setup lang="ts">
import { computed } from "vue";
import IngestionNotifications from "../episteme/IngestionNotifications.vue";
import { PlatformShellLayout } from "@ontomato/platform-web";
import { siteTabAppearance, useSiteBrand } from "@ontomato/platform-admin";
import { useExternalApps } from "./external";
import { citationPages } from "../episteme/citation-pages";
import ProductApplicationIdentity from "./ProductApplicationIdentity.vue";

/**
 * The product platform shell: the shared platform layout plus product external applications.
 * Permission administration is driven by catalog declarations and generic frame panels. The visible brand follows
 * the deployment-wide site appearance; the public brand assets remain the default when no custom brand is saved.
 */
const brand = useSiteBrand();
const usesDefaultBrand = computed(() => !siteTabAppearance.value.title.trim());

const external = useExternalApps();
</script>

<template>
  <IngestionNotifications />
  <PlatformShellLayout
    class="product-branded-shell"
    :class="{ 'brand-default-wordmark': usesDefaultBrand }"
    :brand="brand"
    :renderers="external"
    :conversation-pages="citationPages"
  >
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

.product-branded-shell.brand-default-wordmark :deep(.brand-name) {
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
