<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from "vue";
import type { ArtifactRendererProps } from "../types";
import { useArtifactUrl } from "./useArtifactBlob";

/** Raster and SVG images; SVG loads through <img>, so its scripts never run. */
const props = defineProps<ArtifactRendererProps>();
const element = ref<HTMLElement | null>(null);
const visible = ref(false);
const { url, error } = useArtifactUrl(props, visible);
let observer: IntersectionObserver | null = null;

onMounted(() => {
  if (!element.value) return;
  if (typeof IntersectionObserver === "undefined") {
    visible.value = true;
    return;
  }
  observer = new IntersectionObserver((entries) => {
    if (!entries.some((entry) => entry.isIntersecting)) return;
    visible.value = true;
    observer?.disconnect();
    observer = null;
  }, { rootMargin: "500px 0px" });
  observer.observe(element.value);
});

onBeforeUnmount(() => observer?.disconnect());
</script>

<template>
  <div ref="element" class="image-artifact" :class="presentation">
    <div v-if="error" class="state">{{ error }}</div>
    <img v-else-if="url" :src="url" :alt="title" loading="lazy" decoding="async" />
  </div>
</template>

<style scoped>
.image-artifact {
  display: flex;
  justify-content: center;
  padding: 12px;
  min-height: 80px;
}
img {
  max-width: 100%;
  max-height: 480px;
  border-radius: 8px;
  object-fit: contain;
}
.panel img {
  max-height: none;
}
.state {
  color: var(--el-color-danger);
  font-size: var(--text-sm, 13px);
}
</style>
