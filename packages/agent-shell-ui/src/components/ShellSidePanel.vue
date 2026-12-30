<script setup lang="ts">
import { computed, inject, nextTick, provide, ref, watch } from "vue";
import type { DisplayLoad } from "@ontomato/contracts/agent-presentation";
import { ArrowLeft, Download, Maximize2, Minimize2, X } from "lucide-vue-next";
import { fileName } from "../artifacts";
import { shellContextKey, useDisplayPlacement } from "../context";
import { artifactIcon } from "../icons";
import type { OpenArtifact } from "../types";
import { useArtifactDownload } from "../useArtifactDownload";
import { usePanelWidth } from "../usePanelWidth";
import ArtifactView from "./ArtifactView.vue";
import SlotOutlet from "./SlotOutlet.vue";

/** Right-side outlet. Absent when nothing is open, so it never reserves width. */
const props = withDefaults(
  defineProps<{ open: OpenArtifact; inline?: boolean; back?: boolean; showHeader?: boolean; active?: boolean }>(),
  { showHeader: true, active: true },
);
/** `loaded` passes on what the artifact's loader knows. */
const emit = defineEmits<{ close: []; loaded: [load: DisplayLoad] }>();
const root = ref<HTMLElement | null>(null);
if (!props.inline) useDisplayPlacement(root);
const shell = inject(shellContextKey)!;
provide(shellContextKey, {
  ...shell,
  get workspaceId() { return shell.workspaceId; },
  openArtifact: (next) => shell.openArtifact(next, props.open.key),
});
const { width, resizing, startResize } = usePanelWidth();
const icon = computed(() => artifactIcon(props.open.artifact.path));
const title = computed(() => props.open.title || fileName(props.open.artifact.path));
const expanded = ref(false);
const previewRevision = ref(0);
function reloadPreview() { previewRevision.value++; }
const previewDialog = ref<HTMLDialogElement | null>(null);
watch(expanded, async (value) => {
  await nextTick();
  if (value !== expanded.value) return;
  if (value) {
    previewDialog.value?.showModal();
    previewDialog.value?.querySelector<HTMLButtonElement>(".panel-expand-button")?.focus();
  } else {
    previewDialog.value?.close();
    if (props.active) root.value?.querySelector<HTMLButtonElement>(".panel-expand-button")?.focus();
  }
});
watch(() => props.active, (active) => { if (!active) expanded.value = false; });
watch(() => props.open.key, () => { expanded.value = false; });

function close() {
  if (expanded.value) expanded.value = false;
  else emit("close");
}

const { saving, failed, download } = useArtifactDownload(shell.readArtifact);
</script>

<template>
  <aside ref="root" class="side-panel" :class="{ resizing, inline }" :style="{ '--panel-width': `${width}px` }" @keydown.escape.stop="close">
    <div v-if="!inline" class="panel-resize" role="separator" aria-orientation="vertical" @pointerdown.prevent="startResize" />
    <dialog ref="previewDialog" class="panel-content" :class="{ expanded }" :role="expanded ? 'dialog' : 'region'" :aria-label="title" :aria-modal="expanded || undefined" @keydown.escape.stop.prevent="close" @cancel.prevent="expanded = false" @close="expanded = false">
      <header v-if="showHeader || expanded" class="panel-header">
        <button v-if="back" type="button" class="panel-button" :data-tooltip="shell.labels.value.backToFile" :aria-label="shell.labels.value.backToFile" @click="emit('close')">
          <ArrowLeft :size="17" />
        </button>
        <span class="panel-icon"><component :is="icon" :size="17" /></span>
        <span class="panel-heading">
          <span class="panel-title" :data-tooltip="title">{{ title }}</span>
        </span>
        <SlotOutlet :content="shell.slots.artifactActions" :scope="{ artifact: open.artifact, title, caption: open.caption, reload: reloadPreview }" />
        <button
          type="button"
          class="panel-button panel-download-button"
          :data-tooltip="shell.labels.value.download"
          :aria-label="shell.labels.value.download"
          :disabled="saving"
          :aria-busy="saving"
          @click="download(open.artifact)"
        >
          <Download :size="16" />
          <span class="panel-download-label">{{ shell.labels.value.download }}</span>
        </button>
        <button type="button" class="panel-button panel-expand-button" :data-tooltip="expanded ? shell.labels.value.collapse : shell.labels.value.expand" :aria-label="expanded ? shell.labels.value.collapse : shell.labels.value.expand" :aria-expanded="expanded" @click="expanded = !expanded">
          <Minimize2 v-if="expanded" :size="16" />
          <Maximize2 v-else :size="16" />
        </button>
        <button type="button" class="panel-button" :data-tooltip="shell.labels.value.close" :aria-label="shell.labels.value.close" @click="close">
          <X :size="17" />
        </button>
      </header>
      <div v-if="!showHeader && !expanded" class="panel-download-strip">
        <button
          type="button"
          class="panel-download-button panel-strip-download"
          :data-tooltip="shell.labels.value.download"
          :aria-label="shell.labels.value.download"
          :disabled="saving"
          :aria-busy="saving"
          @click="download(open.artifact)"
        >
          <Download :size="16" />
          <span>{{ shell.labels.value.download }}</span>
        </button>
        <button type="button" class="panel-button panel-expand-button" :data-tooltip="shell.labels.value.expand" :aria-label="shell.labels.value.expand" :aria-expanded="expanded" @click="expanded = true">
          <Maximize2 :size="16" />
        </button>
      </div>
      <div class="panel-body">
        <p v-if="failed" class="panel-download-error" role="alert">{{ shell.labels.value.downloadFailed ?? shell.labels.value.loadFailed }}</p>
        <ArtifactView
          :key="`${open.key}:${previewRevision}`"
          :run-id="open.referenceRunId"
          :path="open.artifact.path"
          :title="open.title"
          :caption="open.caption"
          :artifact="open.artifact"
          presentation="panel"
          @loaded="emit('loaded', $event)"
        />
      </div>
    </dialog>
  </aside>
</template>

<style scoped>
/* Keep the renderer in place: reparenting an iframe reloads its document. */
.panel-content {
  display: flex;
  position: relative;
  inset: auto;
  box-sizing: border-box;
  width: 100%;
  max-width: none;
  height: 100%;
  max-height: none;
  margin: 0;
  padding: 0;
  border: 0;
  background: inherit;
  color: inherit;
  flex-direction: column;
  flex: 1;
  min-height: 0;
  min-width: 0;
  overflow: hidden;
}
.panel-content.expanded {
  position: fixed;
  inset: 0;
  box-sizing: border-box;
  width: 94vw;
  max-width: none;
  height: 94vh;
  height: 94dvh;
  max-height: none;
  margin: auto;
  padding: 0;
  border: 1px solid var(--el-border-color-light);
  border-radius: var(--radius-lg);
  background: var(--el-bg-color-overlay);
  color: var(--el-text-color-primary);
  box-shadow: var(--elevation-modal);
  overflow: hidden;
}
.panel-content::backdrop { background: var(--el-overlay-color-lighter); }
.side-panel {
  position: relative;
  display: flex;
  flex-direction: column;
  width: var(--panel-width);
  height: 100%;
  min-height: 0;
  border-left: 1px solid var(--el-border-color);
  border-radius: 0;
  background: var(--el-bg-color);
  overflow: hidden;
  animation: slide-in var(--transition-slow);
}
.panel-resize {
  position: absolute;
  z-index: 2;
  top: 0;
  bottom: 0;
  left: 0;
  width: 6px;
  cursor: col-resize;
}
.panel-resize:hover {
  background: var(--el-color-primary-light-7);
}
.panel-header {
  container: artifact-header / inline-size;
  display: flex;
  align-items: center;
  gap: 10px;
  min-height: var(--panel-header-height);
  padding: 6px 8px 6px 16px;
  box-sizing: border-box;
  border-bottom: 1px solid var(--el-border-color);
}
.panel-icon {
  display: grid;
  place-items: center;
  width: 28px;
  height: 28px;
  flex-shrink: 0;
  border-radius: var(--radius-sm);
  background: var(--el-fill-color);
  color: var(--el-text-color-secondary);
}
.panel-heading {
  display: flex;
  flex-direction: column;
  gap: 1px;
  flex: 1;
  min-width: 0;
}
.panel-title {
  font-size: var(--text-base);
  line-height: var(--leading-sm);
  font-weight: 600;
  color: var(--el-text-color-primary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.panel-button {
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
.panel-download-label { display: none; }
.panel-download-strip {
  display: flex;
  justify-content: flex-end;
  align-items: center;
  gap: 4px;
  padding: 6px 8px;
  border-bottom: 1px solid var(--el-border-color);
}
.panel-strip-download {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-height: var(--control-height);
  padding: 0 10px;
  border: 1px solid var(--el-border-color);
  border-radius: 999px;
  background: transparent;
  color: var(--el-text-color-secondary);
  font: inherit;
  font-size: var(--text-sm, 13px);
  cursor: pointer;
}
.panel-strip-download:hover {
  color: var(--el-text-color-primary);
  background: var(--el-fill-color-light);
}
.panel-download-button:disabled {
  opacity: .65;
  cursor: wait;
}
.panel-download-error {
  margin: 0 0 10px;
  color: var(--el-color-danger);
  font-size: var(--text-sm, 13px);
}
.panel-button:hover {
  background: var(--el-fill-color);
  color: var(--el-text-color-primary);
}
.panel-button:focus-visible,
.panel-strip-download:focus-visible {
  outline: 2px solid var(--el-color-primary);
}
.panel-body {
  flex: 1;
  min-height: 0;
  overflow: auto;
  padding: 16px;
}
/* While the edge is dragged, an HTML card's frame must not take the pointer from it. */
.resizing .panel-body {
  pointer-events: none;
}
@keyframes slide-in {
  from {
    opacity: 0;
    transform: translateX(24px);
  }
}
@media (prefers-reduced-motion: reduce) {
  .side-panel {
    animation: none;
  }
}
@media (max-width: 1100px) {
  .side-panel {
    position: fixed;
    z-index: 40;
    top: var(--shell-conversation-gutter);
    right: var(--shell-conversation-gutter);
    bottom: var(--shell-conversation-gutter);
    height: auto;
    width: min(var(--panel-width), calc(100vw - 2 * var(--shell-conversation-gutter)));
    box-shadow: var(--elevation-modal);
  }
  .panel-resize {
    display: none;
  }
}
.side-panel.inline {
  position: static;
  flex: 1;
  width: 100%;
  min-width: 0;
  height: auto;
  border: 0;
  box-shadow: none;
  animation: none;
}
@media (max-width: 700px) {
  .inline .panel-header { gap: 4px; padding-inline: 4px; }
  .inline .panel-icon { display: none; }
}
</style>
