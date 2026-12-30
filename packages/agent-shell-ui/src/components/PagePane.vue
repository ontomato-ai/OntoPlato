<script setup lang="ts">
import { computed, provide, ref, useSlots } from "vue";
import { Columns2, Maximize, Menu, X } from "lucide-vue-next";
import { ActionTooltip } from "@ontomato/foundation-ui/overlay";
import { pagePaneElementKey, useDisplayPlacement } from "../context";
import type { ShellLabels } from "../types";
import { usePanelWidth } from "../usePanelWidth";

/** Shared page geometry for the agent shell and standalone evidence readers. */
const props = defineProps<{
  title?: string;
  view: "full" | "side";
  paired?: boolean;
  scrollsItself?: boolean;
  labels: Pick<ShellLabels, "close" | "expand" | "collapse" | "menu">;
}>();
const emit = defineEmits<{ expand: []; collapse: []; close: []; menu: [] }>();
const slots = useSlots();
const layoutLabel = computed(() => props.view === "full" ? props.labels.collapse : props.labels.expand);
function toggleLayout() {
  if (props.view === "full") emit("collapse");
  else emit("expand");
}
const { width, resizing, beyond, startResize } = usePanelWidth((edge) => {
  if (edge === "expand") emit("expand");
  else emit("close");
});
const root = ref<HTMLElement | null>(null);
useDisplayPlacement(root);
provide(pagePaneElementKey, root);
const paneStyle = computed(() => props.view === "side" ? { "--panel-width": `${width.value}px` } : undefined);
</script>

<template>
  <section
    ref="root"
    class="page-pane"
    :class="[view, beyond && `beyond-${beyond}`, { paired, resizing, 'scrolls-itself': scrollsItself }]"
    :style="paneStyle"
    :aria-label="title"
  >
    <div v-if="view === 'side'" class="pane-resize" role="separator" aria-orientation="vertical" @pointerdown.prevent="startResize" />
    <header v-if="paired" class="pane-header platform-page-gutter" :class="{ custom: slots.header, compact: !slots.header }">
      <button v-if="view === 'full'" type="button" class="pane-button pane-menu" :aria-label="labels.menu" @click="emit('menu')">
        <Menu :size="18" />
      </button>
      <slot name="header"><span class="pane-title">{{ title }}</span></slot>
      <ActionTooltip :content="layoutLabel">
        <button type="button" class="pane-button pane-layout" :aria-label="layoutLabel" @click="toggleLayout">
          <Columns2 v-if="view === 'full'" :size="16" aria-hidden="true" />
          <Maximize v-else :size="16" aria-hidden="true" />
        </button>
      </ActionTooltip>
      <button type="button" class="pane-button" :data-tooltip="labels.close" :aria-label="labels.close" @click="emit('close')">
        <X :size="17" />
      </button>
    </header>
    <div class="pane-body"><slot /></div>
    <slot name="dock" />
  </section>
</template>

<style scoped>
/*
 * Full pages are continuous workspaces, not conversation cards: flat on the application's own area like the
 * conversation they replace, with no surface, line, radius or shadow of their own, so in dark mode the area stays the
 * darkest band. Docked side pages share that continuous surface with one separator; only mobile overlays own a
 * rounded boundary. Keep the same page geometry in both modes; the header uses the data density.
 */
.page-pane {
  position: relative;
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  height: 100%;
  overflow: hidden;
  contain: layout;
  container-type: inline-size;
  container-name: page;
}
.page-pane > :deep(.el-message) {
  max-width: calc(100% - 32px);
}
.page-pane.full {
  flex: 1;
}
.page-pane.side {
  width: var(--panel-width);
  flex-shrink: 0;
  box-sizing: border-box;
  border: 0;
  border-inline-start: 1px solid var(--el-border-color);
  border-radius: 0;
  background: var(--el-bg-color);
  box-shadow: none;
}
.pane-resize {
  position: absolute;
  z-index: 2;
  top: 0;
  bottom: 0;
  left: 0;
  width: 6px;
  cursor: col-resize;
}
.pane-resize:hover {
  background: var(--el-color-primary-light-7);
}
/* Dragged past a bound: releasing now expands the page, or closes it (which the page fading says). */
.beyond-expand .pane-resize,
.beyond-close .pane-resize {
  background: var(--el-color-primary);
}
.beyond-close .pane-body {
  opacity: 0.5;
}
.pane-header {
  display: flex;
  align-items: center;
  gap: 8px;
  min-height: var(--page-header-height);
  padding-block: var(--spacing-md);
  flex-shrink: 0;
  border-bottom: 1px solid var(--el-border-color);
}
/* A page's own header row (tabs and their tools) runs the full height, so a tab's underline meets the line under it. */
.pane-header.custom {
  padding-block: 0;
  align-items: stretch;
}
.pane-header.custom > .pane-button {
  align-self: center;
}
.pane-header.compact {
  min-height: 36px;
  padding-block: var(--spacing-xs);
  border-bottom-color: var(--ui-divider);
}
.pane-title {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  color: var(--el-text-color-primary);
  font-weight: var(--font-semibold);
  text-overflow: ellipsis;
  white-space: nowrap;
}
.pane-button {
  display: grid;
  place-items: center;
  width: var(--control-height);
  height: var(--control-height);
  flex-shrink: 0;
  border: 0;
  border-radius: var(--radius-sm);
  background: transparent;
  color: var(--el-text-color-secondary);
  cursor: pointer;
}
.pane-button:hover {
  background: var(--el-fill-color);
  color: var(--el-text-color-primary);
}
.pane-button:focus-visible {
  outline: 2px solid var(--el-color-primary);
}
/* The menu opens the navigation drawer, which only exists below 760px. */
.pane-button.pane-menu {
  display: none;
}
.pane-body {
  flex: 1;
  min-height: 0;
  overflow: auto;
}
.scrolls-itself .pane-body {
  display: flex;
  flex-direction: column;
}
/* While the edge is dragged, a frame in the page (an app's preview) must not take the pointer from it. */
.resizing .pane-body {
  pointer-events: none;
}
@media (max-width: 1100px) {
  .page-pane.side {
    position: fixed;
    z-index: 40;
    top: var(--shell-conversation-gutter);
    right: var(--shell-conversation-gutter);
    bottom: var(--shell-conversation-gutter);
    height: auto;
    width: min(var(--panel-width), calc(100vw - 2 * var(--shell-conversation-gutter)));
    border: 1px solid var(--el-border-color);
    border-radius: var(--radius-md);
    box-shadow: var(--elevation-modal);
  }
  .pane-resize {
    display: none;
  }
}
@media (max-width: 760px) {
  .pane-button.pane-menu {
    display: grid;
  }
}
</style>
