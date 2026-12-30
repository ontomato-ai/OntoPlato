<script setup lang="ts">
import { inject, onBeforeUnmount, reactive } from "vue";
import { isUserAttachmentImage } from "@ontomato/contracts/user-attachments";
import { fileName, formatSize } from "../artifacts";
import { artifactReferenceKey, openArtifactForReference } from "../artifact-trail";
import { shellContextKey } from "../context";
import { artifactIcon } from "../icons";
import {
  ATTACHMENT_THUMBNAIL_SIZE,
  cacheAttachmentThumbnail,
  getAttachmentThumbnail,
  renderImageThumbnail,
} from "../image-thumbnail";
import type { SentAttachment } from "../view";
import AttachmentThumbnail from "./AttachmentThumbnail.vue";

/**
 * The files a message of the reader's carried, above its text: an image as its thumbnail, any other file as a card with
 * its name and size. Each opens in the conversation's file preview, read from the conversation, so it is there after a
 * reload and on any device.
 */
defineProps<{ files: SentAttachment[] }>();
const shell = inject(shellContextKey)!;
/** Object URLs by path; reusable thumbnail blobs live in the bounded page cache. */
const thumbnails = reactive<Record<string, string>>({});
const observed = new Map<Element, SentAttachment>();
const loading = new Set<string>();
let observer: IntersectionObserver | null = null;
let mounted = true;

async function loadThumbnail(file: SentAttachment) {
  const { artifact } = file;
  if (artifact.path in thumbnails || loading.has(artifact.path)) return;
  loading.add(artifact.path);

  try {
    let thumbnail = getAttachmentThumbnail(artifact.sessionId, artifact.path);
    if (!thumbnail) {
      thumbnail = await renderImageThumbnail(await shell.readArtifact(artifact), ATTACHMENT_THUMBNAIL_SIZE);
      cacheAttachmentThumbnail(artifact.sessionId, artifact.path, thumbnail);
    }
    if (mounted) thumbnails[artifact.path] = URL.createObjectURL(thumbnail);
  } catch {
    // The user can still open the attachment even if the preview could not be decoded.
  } finally {
    loading.delete(artifact.path);
  }
}

function observeThumbnail(element: Element | null, file: SentAttachment) {
  if (!element || !isUserAttachmentImage(file.artifact.mediaType) || file.artifact.path in thumbnails) return;
  if (typeof IntersectionObserver === "undefined") {
    void loadThumbnail(file);
    return;
  }

  if (!observer) {
    observer = new IntersectionObserver((entries) => {
      for (const entry of entries) {
        if (!entry.isIntersecting) continue;
        const visibleFile = observed.get(entry.target);
        observer?.unobserve(entry.target);
        observed.delete(entry.target);
        if (visibleFile) void loadThumbnail(visibleFile);
      }
    }, { rootMargin: "400px 0px" });
  }
  observed.set(element, file);
  observer.observe(element);
}

onBeforeUnmount(() => {
  mounted = false;
  observer?.disconnect();
  Object.values(thumbnails).forEach((url) => URL.revokeObjectURL(url));
});

const key = (file: SentAttachment) => artifactReferenceKey(file.artifact.runId, file.artifact.path);
function open(file: SentAttachment) {
  shell.openArtifact(openArtifactForReference({ artifact: file.artifact, referenceRunId: file.artifact.runId, title: file.name }));
}
</script>

<template>
  <ul class="message-attachments">
    <li v-for="file in files" :key="file.artifact.path" :ref="element => observeThumbnail(element as Element | null, file)">
      <button
        type="button"
        class="message-attachment"
        :class="{ image: isUserAttachmentImage(file.artifact.mediaType), active: shell.openArtifactKey.value === key(file) }"
        :data-tooltip="file.name"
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
