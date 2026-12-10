<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from "vue";
import { useI18n } from "vue-i18n";
import type { PlatformAppDeclaration } from "@ontomato/platform-web";

const props = defineProps<{ application: PlatformAppDeclaration }>();
const { locale } = useI18n();

// Product names belong to the edition, while navigation keeps the catalog's functional labels.
const identities: Record<string, { name: string; traditional: string; english: string }> = {
  agents: { name: "探微", traditional: "探微", english: "Analysis" },
  episteme: { name: "致知", traditional: "致知", english: "Episteme" },
  "application-gallery": { name: "南溟", traditional: "南溟", english: "Pelagos" },
  "app-builder": { name: "开物", traditional: "開物", english: "Forma" },
  "agent-builder": { name: "点睛", traditional: "點睛", english: "Nous" },
  permissions: { name: "知止", traditional: "知止", english: "Polis" },
};
const identity = computed(() => identities[props.application.id]);
const chineseName = computed(() => locale.value === "zh-TW" ? identity.value?.traditional : identity.value?.name);
const showChinese = computed(() => locale.value.startsWith("zh"));
const origin = ref<HTMLElement>();
const target = shallowRef<HTMLElement | null>(null);
let observer: MutationObserver | undefined;
let workspace: HTMLElement | null = null;

// Prefer the application's menu, including one mounted after its page header.
function locateHeading() {
  target.value = workspace?.querySelector<HTMLElement>('[data-application-identity-host="menu"], [data-application-identity-host="picker"]')
    ?? workspace?.querySelector<HTMLElement>("[data-application-identity-host]") ?? null;
}
onMounted(() => {
  workspace = origin.value?.closest<HTMLElement>(".platform-app-body") ?? null;
  if (!workspace) return;
  observer = new MutationObserver(locateHeading);
  observer.observe(workspace, { childList: true, subtree: true });
  locateHeading();
});
watch(() => props.application.id, async () => {
  target.value = null;
  await nextTick();
  locateHeading();
});
onBeforeUnmount(() => observer?.disconnect());
</script>

<template>
  <span ref="origin" hidden />
  <Teleport v-if="identity && target" :to="target">
    <span class="product-application-identity" :class="{ bilingual: showChinese }" :data-application="application.id">
      <span class="product-identity-name">
        <span v-if="showChinese" class="product-identity-chinese">{{ chineseName }}</span>
        <span class="product-identity-english" lang="en">{{ identity.english }}</span>
      </span>
      <span v-if="target.dataset.applicationIdentityHost === 'picker'" class="product-identity-caption">{{ application.label }}</span>
    </span>
  </Teleport>
</template>

<style scoped>
.product-application-identity {
  display: inline-flex;
  flex-direction: column;
  gap: var(--spacing-xs);
  color: var(--el-text-color-primary);
  font-size: var(--text-title);
  font-weight: var(--font-semibold);
  line-height: var(--leading-title);
}
.product-identity-name {
  display: flex;
  align-items: baseline;
  gap: var(--spacing-sm);
  white-space: nowrap;
}
.bilingual .product-identity-english,
.product-identity-caption {
  color: var(--el-text-color-secondary);
  font-size: var(--text-xs);
  font-weight: var(--font-normal);
  line-height: var(--leading-xs);
}
@media (max-width: 600px) {
  .bilingual .product-identity-english { display: none; }
}
</style>
<style>
.product-branded-shell [data-application-identity-host]:empty { display: none; }
.product-branded-shell .app-menu-title:has(.product-application-identity),
.product-branded-shell .ab-rail-head:has(.product-application-identity) {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  justify-content: center;
  gap: var(--spacing-xs);
  padding-block: var(--spacing-sm);
}
.product-branded-shell .app-menu-title:has(.product-application-identity) > .app-menu-label,
.product-branded-shell .ab-rail-head:has(.product-application-identity) > .ab-rail-label,
.product-branded-shell .nav-head:has(.product-application-identity) > .column-head,
.product-branded-shell .header-text:has(> [data-application-identity-host="page"] .product-application-identity) > .page-title,
.product-branded-shell .sdk-page-header-heading:has(> [data-application-identity-host="page"] .product-application-identity) > .sdk-page-header-title,
.product-branded-shell .sdk-page-header-heading:has(> [data-application-identity-host="page"] .product-application-identity) > .sdk-page-header-title-slot {
  color: var(--el-text-color-secondary);
  font-size: var(--text-xs);
  font-weight: var(--font-normal);
  line-height: var(--leading-xs);
}
.product-branded-shell .nav-head:has(.product-application-identity) > [data-application-identity-host] {
  display: block;
  padding: var(--spacing-sm) var(--spacing-sm) var(--spacing-xs);
}
.product-branded-shell .nav-head:has(.product-application-identity) > .column-head {
  min-height: 0;
  padding-block-end: var(--spacing-sm);
}
</style>
