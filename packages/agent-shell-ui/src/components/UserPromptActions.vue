<script setup lang="ts">
import { computed, inject, onBeforeUnmount, ref } from "vue";
import { Check, Copy, Pencil } from "lucide-vue-next";
import { copyText } from "@ontomato/foundation-ui/clipboard";
import { shellContextKey } from "../context";
import type { AgentReferencedSkills } from "@ontomato/contracts/agent-runtime-skills";

const props = defineProps<{ text: string; referencedSkills?: AgentReferencedSkills }>();
const emit = defineEmits<{ refill: [text: string, referencedSkills?: AgentReferencedSkills] }>();
const shell = inject(shellContextKey)!;
const labels = computed(() => shell.labels.value);

const copied = ref(false);
const copyFailed = ref(false);
let copyTimer: ReturnType<typeof setTimeout> | null = null;
let copySequence = 0;
let unmounted = false;

async function copy() {
  const sequence = ++copySequence;
  const succeeded = await copyText(props.text);
  if (unmounted || sequence !== copySequence) return;
  copied.value = succeeded;
  copyFailed.value = !succeeded;
  if (copyTimer) clearTimeout(copyTimer);
  copyTimer = setTimeout(() => {
    copied.value = false;
    copyFailed.value = false;
    copyTimer = null;
  }, 1800);
}

onBeforeUnmount(() => {
  unmounted = true;
  copySequence++;
  if (copyTimer) clearTimeout(copyTimer);
});
</script>

<template>
  <div class="prompt-actions" :class="{ feedback: copied || copyFailed }">
    <span class="prompt-copy-feedback" :class="{ copied, failed: copyFailed, inactive: !copied && !copyFailed }" role="status" aria-atomic="true">{{ copied ? labels.copied : copyFailed ? labels.copyFailedManual : "" }}</span>
    <button
      type="button"
      class="prompt-action"
      :data-tooltip="labels.copyPrompt"
      :aria-label="labels.copyPrompt"
      @click="copy"
    >
      <Check v-if="copied" :size="15" aria-hidden="true" />
      <Copy v-else :size="15" aria-hidden="true" />
    </button>
    <button
      type="button"
      class="prompt-action"
      :data-tooltip="labels.editPrompt"
      :aria-label="labels.editPrompt"
      @click="emit('refill', text, props.referencedSkills)"
    >
      <Pencil :size="15" aria-hidden="true" />
    </button>
  </div>
</template>

<style scoped>
.prompt-action {
  appearance: none;
  display: grid;
  place-items: center;
  width: 28px;
  height: 28px;
  padding: 0;
  border: 0;
  border-radius: calc(var(--radius-md) - 2px);
  background: transparent;
  color: var(--el-text-color-secondary);
  cursor: pointer;
  transition: color var(--transition-fast), background-color var(--transition-fast);
}
.prompt-action:hover {
  background: var(--el-fill-color);
  color: var(--el-text-color-primary);
}
.prompt-action:focus-visible {
  outline: 2px solid var(--el-color-primary);
  outline-offset: 1px;
}
.prompt-copy-feedback {
  padding: 0 4px;
  font-size: var(--text-xs);
  line-height: 20px;
  white-space: nowrap;
}
.prompt-copy-feedback.inactive {
  padding: 0;
}
.prompt-copy-feedback.copied {
  color: var(--el-color-success);
}
.prompt-copy-feedback.failed {
  color: var(--el-color-warning);
}
</style>
