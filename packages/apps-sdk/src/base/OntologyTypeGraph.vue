<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import type { GraphCanvasStyleOverrides } from "@ontomato/foundation-ui/graph/g6";
import type { EdgeEndsConfig } from "./object-graph-data";
import type { ObjectListRef } from "@ontomato/panel-runtime/core/object-list-types";
import ObjectGraphCanvas from "./ObjectGraphCanvas.vue";

defineOptions({ inheritAttrs: false });

const { t } = useI18n();
const frame = ref<HTMLElement>();
const nativeFullscreen = ref(false);
const expanded = ref(false);
const fullscreen = computed(() => nativeFullscreen.value || expanded.value);
const fullscreenError = ref(false);
const fullscreenLabel = computed(() => t(fullscreen.value ? "platform.graphExitFullscreen" : "platform.graphFullscreen"));
let ownerDocument: Document | undefined;

function syncFullscreen() {
  nativeFullscreen.value = Boolean(frame.value && ownerDocument?.fullscreenElement === frame.value);
  fullscreenError.value = false;
}

async function toggleFullscreen() {
  const element = frame.value;
  if (!element) return;
  fullscreenError.value = false;
  if (expanded.value) { expanded.value = false; return; }
  try {
    if (element.ownerDocument.fullscreenElement === element) {
      await element.ownerDocument.exitFullscreen();
    } else {
      await element.requestFullscreen();
    }
    syncFullscreen();
  } catch {
    // Embedded browsers may deny the Fullscreen API; retain the same canvas in a viewport overlay.
    expanded.value = true;
  }
}

function exitExpanded(event: KeyboardEvent) {
  if (event.key === "Escape" && expanded.value) { expanded.value = false; event.preventDefault(); }
}

onMounted(() => {
  ownerDocument = frame.value?.ownerDocument;
  ownerDocument?.addEventListener("fullscreenchange", syncFullscreen);
  ownerDocument?.addEventListener("keydown", exitExpanded);
  syncFullscreen();
});
onBeforeUnmount(() => {
  ownerDocument?.removeEventListener("fullscreenchange", syncFullscreen);
  ownerDocument?.removeEventListener("keydown", exitExpanded);
  if (ownerDocument && ownerDocument.fullscreenElement === frame.value) {
    void ownerDocument.exitFullscreen().catch(() => {});
  }
});

/**
 * Ontology model graph canvas.
 *
 * Wraps the shared `ObjectGraphCanvas` / `G6GraphCanvas` engine with the ontology graph's fixed visual language:
 * 62px nodes with 5px strokes and subtle shadow, stronger highlighted/selected strokes (6px selected, 7px path/neighbor
 * nodes, 4px path/selected edges), exact non-matching dimming (`0.16` nodes / `0.12` edges), radial force layout,
 * and PNG export composited onto a solid page background with a dated `ontology-graph-YYYY-MM-DD.png` filename.
 * The toolbar can put this same canvas into browser fullscreen; exiting preserves selection, layout and zoom.
 */
defineProps<{
  /** JSON Pointers into each edge record's `fields` naming its source and target node keys. */
  edgeEnds?: EdgeEndsConfig;
  /** Categories in a fixed order: the n-th takes the platform palette's n-th colour. */
  categories?: readonly string[];
  /** JSON Pointer into each node record's `fields` naming its category; one colour when absent. */
  nodeCategory?: string;
  /** The names the legend gives the categories, by category; any other category is named by its own value. */
  categoryLabels?: Readonly<Record<string, string>>;
  /** JSON Pointer into each edge record's `fields` naming the one that draws the edge dashed when it holds `true`. */
  edgeDashedField?: string;
  /** Offers the categories as a legend the reader clicks to hide and show them. */
  showCategoryLegend?: boolean;
  /** Optional subtle operation hint shown at the bottom-right corner of the canvas. */
  hint?: string;
}>();

const emit = defineEmits<{
  /** Emitted when the reader explicitly activates a node or edge by double-clicking it. */
  choose: [value: ObjectListRef];
}>();

defineSlots<{
  /** Extra controls appended to the floating canvas toolbar. */
  toolbar?(props: {
    zoom: unknown;
    zoomIn: () => unknown;
    zoomOut: () => unknown;
    fitView: () => void;
    relayout: () => void;
    exportPng: () => void;
    selectedNodes: readonly string[];
    selectedEdges: readonly string[];
    nodeCount: number;
    edgeCount: number;
  }): unknown;
  /** Floating overlay region rendered over the graph canvas. */
  overlay?(props: {
    selectedNode: unknown;
    selectedEdge: unknown;
    pathResult: unknown;
    nodeCount: number;
    edgeCount: number;
  }): unknown;
}>();

const ONTOLOGY_MODEL_STYLE: GraphCanvasStyleOverrides = {
  nodeLineWidth: 5,
  highlightedNodeLineWidth: 7,
  selectedNodeLineWidth: 6,
  nodeShadowBlur: 12,
  nodeLabelOffsetY: 8,
  mutedNodeOpacity: 0.16,
  edgeLineWidth: 2,
  highlightedEdgeLineWidth: 4,
  selectedEdgeLineWidth: 4,
  mutedEdgeOpacity: 0.12,
  edgeLabelShape: "plain",
  edgeLabelFontSize: 11,
  edgeLabelRadius: 4,
};
</script>

<template>
  <Teleport to="body" :disabled="!expanded">
  <div ref="frame" class="sdk-ontology-type-graph" :class="{ 'is-expanded': expanded }" v-bind="$attrs">
    <ObjectGraphCanvas
      :edge-ends="edgeEnds"
      :categories="categories"
      :node-category="nodeCategory"
      :category-labels="categoryLabels"
      :edge-dashed-field="edgeDashedField"
      :show-category-legend="showCategoryLegend"
      :node-size="62"
      :label-size="13"
      layout="force"
      fit-whole-graph
      :highlight-banner="false"
      :show-focus-button="false"
      :hint="hint"
      export-background="var(--el-bg-color-page)"
      export-filename="ontology-graph-{date}.png"
      :style-overrides="ONTOLOGY_MODEL_STYLE"
      @choose="emit('choose', $event)"
    >
      <template #toolbar="scope">
        <button
          type="button"
          data-graph-action="fullscreen"
          :data-tooltip="fullscreenLabel"
          :aria-label="fullscreenLabel"
          :aria-pressed="fullscreen"
          @click="toggleFullscreen"
        >
          <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <path v-if="fullscreen" d="M4 4l6 6m0-6v6H4m16 10-6-6m0 6v-6h6" />
            <path v-else d="m9 9-6-6m0 6V3h6m6 12 6 6m0-6v6h-6" />
          </svg>
        </button>
        <slot name="toolbar" v-bind="scope"></slot>
      </template>
      <template v-if="$slots.overlay" #overlay="scope">
        <slot name="overlay" v-bind="scope"></slot>
      </template>
    </ObjectGraphCanvas>
    <p v-if="fullscreenError" class="sdk-ontology-type-graph-error" role="alert">{{ t("platform.graphFullscreenFailed") }}</p>
  </div>
  </Teleport>
</template>

<style scoped>
.sdk-ontology-type-graph {
  position: relative;
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  width: 100%;
  height: 100%;
  min-width: 0;
  min-height: 0;
}
.sdk-ontology-type-graph.is-expanded {
  position: fixed;
  inset: 0;
  z-index: 2000;
}
.sdk-ontology-type-graph:fullscreen,
.sdk-ontology-type-graph.is-expanded {
  background: var(--el-bg-color-page);
}
.sdk-ontology-type-graph-error {
  position: absolute;
  inset-inline: var(--spacing-md);
  inset-block-end: var(--spacing-md);
  margin: 0;
  padding: var(--spacing-sm);
  background: var(--el-bg-color-overlay);
  color: var(--el-color-danger-text);
}
</style>
