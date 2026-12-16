<script setup lang="ts">
import { inject } from "vue";
import type { SentAttachment } from "../view";
import { promptRefillKey } from "../context";
import MessageAttachments from "./MessageAttachments.vue";
import QuestionAnswer from "./QuestionAnswer.vue";
import UserPromptActions from "./UserPromptActions.vue";

/**
 * A message the reader sent while the reply was running, in the process where the run took it in: on the right like the
 * reader's own messages, quieter than a new question. An answer to one of the agent's questions says that it is one.
 */
const props = defineProps<{ text: string; answer: boolean; question?: string; attachments?: SentAttachment[] }>();
const refill = inject(promptRefillKey, null);
</script>

<template>
  <div class="process-input">
    <MessageAttachments v-if="props.attachments" :files="props.attachments" />
    <div class="process-bubble">
      <QuestionAnswer v-if="props.answer" :text="props.text" :question="props.question" />
      <template v-else>{{ props.text }}</template>
    </div>
    <UserPromptActions v-if="refill && !props.answer" :text="props.text" @refill="refill" />
  </div>
</template>

<style scoped>
.process-input {
  position: relative;
  display: flex;
  flex-direction: column;
  align-items: flex-end;
}
.process-input .prompt-actions {
  position: absolute;
  top: calc(100% - 2px);
  inset-inline-end: 0;
  z-index: 2;
  display: flex;
  align-items: center;
  gap: 2px;
  opacity: 0;
  pointer-events: none;
  transition: opacity var(--transition-fast);
}
.process-input:hover .prompt-actions,
.process-input:focus-within .prompt-actions,
.process-input .prompt-actions.feedback {
  opacity: 1;
  pointer-events: auto;
}
@media (hover: none) {
  .process-input {
    padding-bottom: 28px;
  }
  .process-input .prompt-actions {
    top: auto;
    bottom: 0;
    opacity: 1;
    pointer-events: auto;
  }
}
.process-bubble {
  max-width: min(85%, 620px);
  margin: 0;
  padding: 6px 12px;
  border-radius: var(--radius-lg);
  background: var(--el-fill-color);
  color: var(--el-text-color-primary);
  font-size: var(--text-sm);
  line-height: var(--leading-sm);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
</style>
