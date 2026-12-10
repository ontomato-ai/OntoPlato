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

// Native pages and asynchronously loaded panels declare the same inline heading anchor.
function locateHeading() {
  if (target.value?.isConnected && workspace?.contains(target.value)) return;
  target.value = workspace?.querySelector<HTMLElement>("[data-application-identity-host]") ?? null;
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
    <span class="product-application-identity" :data-application="application.id">
      <span v-if="showChinese" class="product-identity-chinese">{{ chineseName }}</span>
      <span class="product-identity-english" lang="en">{{ identity.english }}</span>
    </span>
  </Teleport>
</template>

<style scoped>
.product-application-identity {
  display: inline-flex;
  align-items: baseline;
  gap: var(--spacing-xs);
  padding-inline-start: var(--spacing-sm);
  border-inline-start: 1px solid var(--el-border-color);
  color: var(--el-text-color-secondary);
  font-size: var(--text-xs);
  font-weight: var(--font-normal);
  line-height: var(--leading-xs);
  vertical-align: baseline;
  white-space: nowrap;
}
.product-identity-chinese { font-weight: var(--font-medium); }
@media (max-width: 600px) {
  .product-identity-english { display: none; }
  .product-application-identity:not(:has(.product-identity-chinese)) .product-identity-english { display: inline; }
}
</style>
<style>
.product-branded-shell .nav-head:has(> .product-application-identity) {
  display: flex;
  align-items: center;
  gap: var(--spacing-sm);
}
.product-branded-shell .nav-head:has(> .product-application-identity) > :first-child {
  min-inline-size: 0;
}
.product-branded-shell .ab-rail-head > .product-application-identity {
  margin-inline-start: var(--spacing-sm);
}
</style>
