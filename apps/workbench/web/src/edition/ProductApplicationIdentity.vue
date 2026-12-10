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
const inlineHeading = computed(() => ["menu", "picker", "compact", "compact-menu"].includes(target.value?.dataset.applicationIdentityHost ?? ""));
let observer: MutationObserver | undefined;
let workspace: HTMLElement | null = null;

// Cached pages and responsive drawers keep their anchors mounted while hidden.
function visibleHost(host: HTMLElement) {
  for (let parent = host.parentElement; parent && parent !== workspace; parent = parent.parentElement) {
    const style = getComputedStyle(parent);
    if (parent.hidden || parent.inert || parent.getAttribute("aria-hidden") === "true"
      || style.display === "none" || style.visibility === "hidden" || style.visibility === "collapse") return false;
  }
  return true;
}

// Prefer the visible application menu, then the compact bar, then the current page.
function locateHeading() {
  const hosts = [...(workspace?.querySelectorAll<HTMLElement>("[data-application-identity-host]") ?? [])].filter(visibleHost);
  target.value = hosts.find(host => ["menu", "picker", "compact-menu"].includes(host.dataset.applicationIdentityHost!))
    ?? hosts.find(host => host.dataset.applicationIdentityHost === "compact") ?? hosts[0] ?? null;
}
onMounted(() => {
  workspace = origin.value?.closest<HTMLElement>(".platform-app-body") ?? null;
  if (!workspace) return;
  observer = new MutationObserver(locateHeading);
  observer.observe(workspace, { childList: true, subtree: true, attributes: true, attributeFilter: ["style", "class", "hidden", "inert", "aria-hidden"] });
  window.addEventListener("resize", locateHeading);
  locateHeading();
});
watch(() => props.application.id, async () => {
  target.value = null;
  await nextTick();
  locateHeading();
});
onBeforeUnmount(() => {
  observer?.disconnect();
  window.removeEventListener("resize", locateHeading);
});
</script>

<template>
  <span ref="origin" hidden />
  <Teleport v-if="identity && target" :to="target">
    <span class="product-application-identity" :class="{ bilingual: showChinese, 'inline-heading': inlineHeading }" :data-application="application.id">
      <span class="product-identity-name">
        <span v-if="showChinese" class="product-identity-chinese">{{ chineseName }}</span>
        <span class="product-identity-english" lang="en">{{ identity.english }}</span>
      </span>
      <template v-if="inlineHeading">
        <span class="product-identity-divider" aria-hidden="true" />
        <span class="product-identity-caption" :title="application.label">{{ application.label }}</span>
      </template>
    </span>
  </Teleport>
</template>

<style scoped>
.product-application-identity {
  display: inline-flex;
  flex-direction: column;
  gap: var(--spacing-xs);
  color: var(--el-text-color-primary);
  font-size: var(--text-xl);
  font-weight: var(--font-semibold);
  line-height: var(--leading-xl);
}
.product-identity-name {
  display: flex;
  align-items: baseline;
  gap: var(--spacing-sm);
  white-space: nowrap;
  flex: none;
}
.inline-heading {
  display: flex;
  flex-direction: row;
  align-items: center;
  min-inline-size: 0;
  max-inline-size: 100%;
  gap: var(--spacing-sm);
}
.product-identity-divider {
  flex: none;
  inline-size: 1px;
  block-size: 14px;
  background: var(--el-border-color);
}
.product-identity-caption {
  min-inline-size: 0;
  overflow: hidden;
  text-overflow: ellipsis;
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
  align-items: center;
  padding-inline: var(--spacing-sm);
  padding-block: var(--spacing-sm);
  padding-block-end: var(--spacing-md);
  margin-block-end: var(--spacing-sm);
  border-block-end: 1px solid var(--el-border-color);
}
.product-branded-shell .app-menu-title:has(.product-application-identity) > .app-menu-label,
.product-branded-shell .ab-rail-head:has(.product-application-identity) > .ab-rail-label,
.product-branded-shell .nav-head:has(.product-application-identity) > .column-head {
  display: none;
}
.product-branded-shell :is(.app-menu-title, .ab-rail-head):has(.product-application-identity) > [data-application-identity-host] {
  display: block;
  min-inline-size: 0;
  max-inline-size: 100%;
}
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

/* Keep identity separate from the page's two-line functional context. */
.product-branded-shell :is(.header-text, .sdk-page-header-text):has([data-application-identity-host="page"] > .product-application-identity) {
  display: grid;
  grid-template-columns: max-content minmax(0, 1fr);
  grid-template-rows: auto auto;
  align-items: center;
  gap: 2px var(--spacing-lg);
}
.product-branded-shell .sdk-page-header-heading:has(> [data-application-identity-host="page"] > .product-application-identity) {
  display: contents;
}
.product-branded-shell :is([data-application-identity-host="page"], [data-application-identity-host="detail"]):has(> .product-application-identity) {
  position: relative;
  display: flex;
  grid-column: 1;
  grid-row: 1 / 3;
  align-items: center;
  align-self: stretch;
  min-block-size: var(--control-height);
  padding-inline-end: var(--spacing-lg);
}
.product-branded-shell :is([data-application-identity-host="page"], [data-application-identity-host="detail"]):has(> .product-application-identity)::after {
  content: "";
  position: absolute;
  inset-inline-end: 0;
  inset-block-start: 50%;
  inline-size: 1px;
  block-size: var(--spacing-xl);
  transform: translateY(-50%);
  background: var(--el-border-color);
}
.product-branded-shell .header-text:has(> [data-application-identity-host="page"] > .product-application-identity) > .page-title,
.product-branded-shell .sdk-page-header-heading:has(> [data-application-identity-host="page"] > .product-application-identity) > :is(.sdk-page-header-title, .sdk-page-header-title-slot) {
  grid-column: 2;
  grid-row: 1;
  align-self: end;
  margin: 0;
  color: var(--el-text-color-regular);
  font-size: var(--text-sm);
  font-weight: var(--font-medium);
  line-height: var(--leading-sm);
}
.product-branded-shell .header-text:has(> [data-application-identity-host="page"] > .product-application-identity) > .page-description,
.product-branded-shell .sdk-page-header-text:has([data-application-identity-host="page"] > .product-application-identity) > .sdk-page-header-description {
  grid-column: 2;
  grid-row: 2;
  align-self: start;
  min-inline-size: 0;
  margin: 0;
  color: var(--el-text-color-secondary);
  font-size: var(--text-xs);
  line-height: var(--leading-xs);
}
/* A leading subject remains beside the functional title, after the product identity. */
.product-branded-shell :is(.header-text, .sdk-page-header-text):has([data-application-identity-host="page"] > .product-application-identity):has(:is(.header-leading, .sdk-page-header-leading)) {
  grid-template-columns: max-content max-content minmax(0, 1fr);
}
.product-branded-shell .header-text:has(> [data-application-identity-host="page"] > .product-application-identity) > .header-leading,
.product-branded-shell .sdk-page-header-heading:has(> [data-application-identity-host="page"] > .product-application-identity) > .sdk-page-header-leading {
  grid-column: 2;
  grid-row: 1 / 3;
}
.product-branded-shell .header-text:has(> [data-application-identity-host="page"] > .product-application-identity):has(> .header-leading) > :is(.page-title, .page-description),
.product-branded-shell .sdk-page-header-text:has([data-application-identity-host="page"] > .product-application-identity):has(.sdk-page-header-leading) :is(.sdk-page-header-title, .sdk-page-header-title-slot, .sdk-page-header-description) {
  grid-column: 3;
}
/* The agent selector is an input beneath the shared inline application heading. */
.product-branded-shell .agent-shell:has([data-application="agents"]) .nav-head .agent-switch.head {
  min-height: 0;
  padding-inline: 0;
  margin-block-start: var(--spacing-sm);
}
.product-branded-shell .agent-shell:has([data-application="agents"]) .nav-head .agent-switch.head .switch-trigger {
  width: 100%;
  height: var(--control-height);
  justify-content: space-between;
  border: 1px solid var(--el-border-color);
  border-radius: var(--radius-sm);
  background: var(--el-fill-color-blank);
  font-size: var(--text-sm);
  font-weight: var(--font-medium);
  line-height: var(--leading-sm);
}
.product-branded-shell .agent-shell:has([data-application="agents"]) .nav-head .agent-switch.head .switch-trigger:is(:hover, [aria-expanded="true"]) {
  background: var(--shell-panel-hover);
  border-color: var(--el-border-color-dark);
}
.product-branded-shell :is(.compact-nav-toggle, .compact-nav-heading):has(.product-application-identity) > .compact-nav-title {
  display: none;
}
.product-branded-shell [data-application-identity-host="detail"]:has(> .product-application-identity) {
  flex: none;
  margin-inline-end: var(--spacing-sm);
}
@container (max-width: 600px) {
  .product-branded-shell .ab-rail:has(.product-application-identity) {
    padding-block-start: var(--spacing-sm);
    padding-inline: var(--page-gutter);
  }
  .product-branded-shell :is(.app-menu-title, .ab-rail-head):has(.product-application-identity) { padding-inline: 0; }
}
@media (max-width: 600px) {
  .product-branded-shell .ab-rail:has(.product-application-identity) {
    padding-block-start: var(--spacing-sm);
    padding-inline: var(--page-gutter);
  }
  .product-branded-shell :is(.app-menu-title, .ab-rail-head):has(.product-application-identity) { padding-inline: 0; }
}
</style>
