<script setup lang="ts">
import { computed, inject, ref, watch } from "vue";
import { ChevronRight, Download } from "lucide-vue-next";
import type { RuntimeArtifact } from "@ontomato/contracts/agent-runtime-artifacts";
import { fileKind, fileName, formatSize } from "../artifacts";
import { artifactReferenceKey, openArtifactForReference } from "../artifact-trail";
import { panelArtifactContentKey, shellContextKey } from "../context";
import { artifactIcon } from "../icons";
import { useArtifactDownload } from "../useArtifactDownload";

/** A Markdown link to an outputs/ file with preview and direct download actions. */
const props = defineProps<{ runId: string; path: string; title: string }>();
const shell = inject(shellContextKey)!;
const panelContent = inject(panelArtifactContentKey, null);
const selfDownload = computed(() => panelContent?.value !== true);
const { saving, failed, download } = useArtifactDownload((file) => shell.readArtifact(file));
const artifact = ref<RuntimeArtifact | null>(null);
const missing = ref(false);
const key = computed(() => artifactReferenceKey(props.runId, props.path));
const active = computed(() => shell.openArtifactKey.value === key.value);
const icon = computed(() => artifactIcon(props.path));

async function resolve() {
  try {
    artifact.value = await shell.resolveArtifact(props.runId, props.path);
    missing.value = artifact.value === null;
  } catch {
    missing.value = true;
  }
}
watch(key, resolve, { immediate: true });
// Every registration the run makes can be a new version of the same path, so the revision
// re-resolves regardless of whether an older version is already shown.
watch(shell.artifactRevision, resolve);

// The file this link points to may already be open beside the conversation under its file name.
watch([active, () => props.title], ([shown, title]) => {
  if (shown && title) shell.nameOpenArtifact(key.value, title);
}, { immediate: true });

function open() {
  if (artifact.value)
    shell.openArtifact(openArtifactForReference({ artifact: artifact.value, referenceRunId: props.runId, title: props.title }));
}
</script>

<template>
  <span class="artifact-card-group" :class="{ active, missing }">
    <button
      type="button"
      class="artifact-card"
      :class="{ active, missing }"
      :disabled="!artifact"
      :aria-pressed="active"
      @click="open"
    >
      <span class="artifact-card__icon" :data-kind="fileKind(path)"><component :is="icon" :size="18" /></span>
      <span class="artifact-card__text">
        <span class="artifact-card__title" :data-tooltip="title || fileName(path)">{{ title || fileName(path) }}</span>
        <span class="artifact-card__meta">
          <template v-if="missing">{{ shell.labels.value.artifactMissing }}</template>
          <template v-else>
            {{ fileKind(path).toUpperCase() }}<template v-if="artifact"> · {{ formatSize(artifact.size) }}</template>
          </template>
        </span>
      </span>
      <ChevronRight v-if="artifact" :size="16" class="artifact-card__chevron" />
    </button>
    <button
      v-if="selfDownload"
      type="button"
      class="artifact-card__download"
      :disabled="!artifact || saving"
      :aria-busy="saving"
      :data-tooltip="shell.labels.value.download"
      @click="artifact && download(artifact)"
    >
      <Download :size="16" aria-hidden="true" />
      <span>{{ shell.labels.value.download }}</span>
    </button>
    <span v-if="failed" class="artifact-card__error" role="alert">{{ shell.labels.value.downloadFailed ?? shell.labels.value.loadFailed }}</span>
  </span>
</template>

<style scoped>
.artifact-card-group {
  display: flex;
  box-sizing: border-box;
  flex-wrap: wrap;
  align-items: stretch;
  width: min(100%, 380px);
  margin: 2px 0;
  border: 1px solid var(--el-border-color-light);
  border-radius: var(--radius-md);
  background: var(--el-bg-color);
  white-space: normal;
  line-height: 1.4;
  overflow: hidden;
  transition: background-color var(--transition-fast, 150ms);
}
.artifact-card-group:hover:not(.active, .missing) {
  background: var(--el-fill-color-light);
}
.artifact-card-group:active:not(.active, .missing) {
  background: var(--el-fill-color);
}
.artifact-card {
  display: flex;
  align-items: center;
  gap: 12px;
  flex: 1;
  min-width: 0;
  padding: 10px;
  border: 0;
  background: transparent;
  color: inherit;
  font: inherit;
  text-align: left;
  cursor: pointer;
  /* Rendered inside Markdown paragraphs, which preserve whitespace. */
  white-space: normal;
  line-height: 1.4;
}
.artifact-card-group.active {
  border-color: var(--el-color-primary-light-5);
  background: var(--el-color-primary-light-9);
}
.artifact-card-group.active:hover {
  background: var(--el-color-primary-light-9);
}
.artifact-card:hover:not(:disabled) .artifact-card__chevron { color: var(--el-text-color-primary); }
.artifact-card:disabled {
  cursor: default;
}
.artifact-card:focus-visible {
  outline: 2px solid var(--el-color-primary);
  outline-offset: -2px;
}
.artifact-card__icon {
  display: grid;
  place-items: center;
  width: 36px;
  height: 36px;
  flex-shrink: 0;
  border-radius: var(--radius-md);
  background: var(--el-fill-color);
  color: var(--el-color-primary);
}
.missing .artifact-card__icon {
  color: var(--el-text-color-tertiary);
}
.artifact-card__text {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
  flex: 1;
}
.artifact-card__title {
  font-size: var(--text-sm, 13px);
  font-weight: 600;
  color: var(--el-text-color-primary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.artifact-card__meta {
  font-size: var(--text-xs, 11px);
  color: var(--el-text-color-secondary);
  letter-spacing: 0.02em;
}
.artifact-card__chevron {
  color: var(--el-text-color-tertiary);
  flex-shrink: 0;
}
.artifact-card__download {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 4px;
  flex-shrink: 0;
  align-self: center;
  min-height: var(--control-height, 32px);
  margin-inline-end: 8px;
  padding: 0 8px;
  border: 0;
  border-radius: var(--radius-sm, 6px);
  background: transparent;
  color: var(--el-text-color-secondary);
  font: inherit;
  font-size: var(--text-xs, 12px);
  cursor: pointer;
}
.artifact-card__download:hover:not(:disabled) { background: var(--el-fill-color); color: var(--el-text-color-primary); }
.artifact-card__download:disabled { opacity: .5; cursor: default; }
.artifact-card__download:focus-visible { outline: 2px solid var(--el-color-primary); outline-offset: -2px; }
.artifact-card__error { flex-basis: 100%; padding: 0 10px 8px; color: var(--el-color-danger); font-size: var(--text-xs, 12px); }
@media (prefers-reduced-motion: reduce) {
  .artifact-card-group { transition: none; }
}
</style>
