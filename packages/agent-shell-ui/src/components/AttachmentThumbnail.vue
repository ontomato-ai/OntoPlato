<script setup lang="ts">
/**
 * Square cover thumbnail shared by the composer attachment tray and sent message attachments so both places always keep
 * the same dimensions, corner radius, and framing.
 */
defineProps<{
  src?: string | null;
  alt: string;
}>();
</script>

<template>
  <span class="attachment-thumbnail">
    <img v-if="src" :src="src" :alt="alt" class="attachment-thumbnail-image" loading="lazy" decoding="async">
    <slot />
  </span>
</template>

<style scoped>
.attachment-thumbnail {
  position: relative;
  display: block;
  box-sizing: border-box;
  width: 96px;
  height: 96px;
  overflow: hidden;
  border: 1px solid var(--attachment-thumbnail-border, var(--el-border-color-light));
  border-radius: var(--radius-md);
  background: var(--el-fill-color-light);
}
.attachment-thumbnail-image {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: cover;
}
</style>
