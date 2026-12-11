<script setup lang="ts">
import { inject, onBeforeUnmount, reactive, watch } from "vue";
import { isUserAttachmentImage } from "@ontomato/contracts/user-attachments";
import { fileName, formatSize } from "../artifacts";
import { artifactReferenceKey, openArtifactForReference } from "../artifact-trail";
import { shellContextKey } from "../context";
import { artifactIcon } from "../icons";
import { ATTACHMENT_THUMBNAIL_SIZE, renderImageThumbnail } from "../image-thumbnail";
import type { SentAttachment } from "../view";
import AttachmentThumbnail from "./AttachmentThumbnail.vue";

/**
 * The files a message of the reader's carried, above its text: an image as its thumbnail, any other file as a card with
 * its name and size. Each opens in the conversation's file preview, read from the conversation, so it is there after a
 * reload and on any device.
 */
const props = defineProps<{ files: SentAttachment[] }>();
const shell = inject(shellContextKey)!;
/** Thumbnails by path, read once each and released with the message. */
const thumbnails = reactive<Record<string, string>>({});

watch(() => props.files, (files) => {
  for (const { artifact } of files) {
    if (!isUserAttachmentImage(artifact.mediaType) || artifact.path in thumbnails) continue;
    thumbnails[artifact.path] = "";
    void shell.readArtifact(artifact).then(async (blob) => {
      try {
        thumbnails[artifact.path] = URL.createObjectURL(await renderImageThumbnail(blob, ATTACHMENT_THUMBNAIL_SIZE));
      } catch {
        delete thumbnails[artifact.path];
      }
    });
  }
}, { immediate: true });
onBeforeUnmount(() => Object.values(thumbnails).forEach((url) => url && URL.revokeObjectURL(url)));

const key = (file: SentAttachment) => artifactReferenceKey(file.artifact.runId, file.artifact.path);
function open(file: SentAttachment) {
  shell.openArtifact(openArtifactForReference({ artifact: file.artifact, referenceRunId: file.artifact.runId, title: file.name }));
}
</script>

<template>
  <ul class="message-attachments">
    <li v-for="file in files" :key="file.artifact.path">
      <button
        type="button"
        class="message-attachment"
        :class="{ image: isUserAttachmentImage(file.artifact.mediaType), active: shell.openArtifactKey.value === key(file) }"
        :title="file.name"
        :aria-pressed="shell.openArtifactKey.value === key(file)"
        @click="open(file)"
      >
        <AttachmentThumbnail
          v-if="isUserAttachmentImage(file.artifact.mediaType)"
          :src="thumbnails[file.artifact.path]"
          :alt="file.name"
        />
        <template v-else>
          <span class="message-attachment-icon"><component :is="artifactIcon(file.artifact.path)" :size="18" aria-hidden="true" /></span>
          <span class="message-attachment-text">
            <span class="message-attachment-name">{{ file.name || fileName(file.artifact.path) }}</span>
            <span class="message-attachment-meta">{{ formatSize(file.artifact.size) }}</span>
          </span>
        </template>
      </button>
    </li>
  </ul>
</template>

<style scoped>
.message-attachments {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: var(--spacing-xs);
  max-width: min(85%, 620px);
  margin: 0 0 var(--spacing-xs);
  padding: 0;
  list-style: none;
}
.message-attachment {
  display: flex;
  align-items: center;
  gap: var(--spacing-xs);
  max-width: 240px;
  min-width: 0;
  padding: 6px 10px 6px 6px;
  border: 1px solid var(--el-border-color-light);
  border-radius: var(--radius-md);
  background: var(--el-bg-color);
  color: inherit;
  font: inherit;
  text-align: start;
  cursor: pointer;
}
.message-attachment:hover,
.message-attachment.active {
  border-color: var(--el-color-primary);
}
.message-attachment:focus-visible {
  outline: 2px solid var(--el-color-primary);
  outline-offset: 2px;
}
.message-attachment.image {
  padding: 0;
  border: 0;
  background: transparent;
  line-height: 0;
}
.message-attachment.image:hover,
.message-attachment.image.active {
  --attachment-thumbnail-border: var(--el-color-primary);
}
.message-attachment-icon {
  display: grid;
  flex-shrink: 0;
  place-items: center;
  width: 32px;
  height: 32px;
  border-radius: var(--radius-sm);
  background: var(--el-fill-color);
  color: var(--el-text-color-secondary);
}
.message-attachment-text {
  display: flex;
  flex-direction: column;
  min-width: 0;
}
.message-attachment-name {
  overflow: hidden;
  color: var(--el-text-color-primary);
  font-size: var(--text-sm);
  text-overflow: ellipsis;
  white-space: nowrap;
}
.message-attachment-meta {
  color: var(--el-text-color-secondary);
  font-size: var(--text-xs);
}
</style>
