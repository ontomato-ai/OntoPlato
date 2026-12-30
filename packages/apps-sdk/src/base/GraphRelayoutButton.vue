<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import { sanitizeSavedPositions } from "./graph-positions";

const props = withDefaults(defineProps<{
  positions: unknown;
  disabled?: boolean;
}>(), { disabled: false });

const emit = defineEmits<{
  click: [];
}>();

const { t } = useI18n();
const unavailable = computed(() => props.disabled || sanitizeSavedPositions(props.positions).size === 0);
const label = computed(() => t("platform.graphRelayout"));
const hint = computed(() => `${label.value}\n${t("platform.graphRelayoutHint")}`);
</script>

<template>
  <button
    type="button"
    data-graph-action="relayout"
    :disabled="unavailable"
    :data-tooltip="hint"
    :aria-label="label"
    @click="emit('click')"
  >
    <svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true">
      <rect x="6" y="1.5" width="4" height="3.5" rx="0.8" />
      <rect x="1.5" y="11" width="4" height="3.5" rx="0.8" />
      <rect x="10.5" y="11" width="4" height="3.5" rx="0.8" />
      <path d="M8 5v3M3.5 11V8h9v3" />
    </svg>
  </button>
</template>
