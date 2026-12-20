<script setup lang="ts">
import { computed, inject, useSlots } from "vue";
import { shellContextKey } from "../context";
import type { PlatformErrorBody } from "@ontomato/contracts/error-body";
import { ErrorDisplay } from "@ontomato/foundation-ui/data-state";
import PagePane from "./PagePane.vue";
import type { ShellFeatureDeclaration } from "../types";
import ShellComposer from "./ShellComposer.vue";
import type { AttachmentTray } from "../composer-attachments";
import type { ComposerEntry } from "../page-composer-entry";
import type { AgentReferencedSkills, RuntimeSkillRef } from "@ontomato/contracts/agent-runtime-skills";
import type { AvailableSkillsState } from "../referenced-skills";
import { conversationSendErrorDisplayLabels } from "../conversation-send-error";

/**
 * One host page, rendered once and kept mounted while it moves between the two places it can sit (DESIGN "Agent
 * apps"): `full` fills the workspace with a composer floating at its foot; `side` sits beside the conversation at a
 * draggable width. Dragged on past its widest, released, the page expands; past its narrowest, it closes. Pages that
 * are not declared `withConversation` only ever show full, without composer or controls.
 *
 * The page may put its own controls in the header row (`header`, in place of its title). Full, the composer floats over
 * the bottom of the page, the host's `composer-context` inside it before the input and the conversation's questions over
 * it. The page and what floats over it do not touch: the page keeps no room for them, and the reader folds or drags the
 * composer away from whatever it covers (the user's decision, 2026-12-09). A page that scrolls itself (`scrollsItself`)
 * gets the pane's whole height.
 */
const props = defineProps<{
  feature: ShellFeatureDeclaration | null;
  view: "full" | "side";
  busy: boolean;
  /** A panel's conversation entry for the composer here; see ShellComposer. */
  entry?: ComposerEntry | null;
  draftScope?: string;
  sending: boolean;
  sendError?: PlatformErrorBody | null;
  disabled: boolean;
  /** The files the message carries, kept by the shell across the composer's redraws. */
  tray: AttachmentTray;
  /** The current agent's available skills; undefined while the host has not answered yet, null when its read failed. */
  availableSkills?: AvailableSkillsState;
}>();
const emit = defineEmits<{ send: [text: string, attachments: AttachmentTray, referencedSkills?: RuntimeSkillRef[]]; stop: []; expand: []; collapse: []; close: []; menu: [] }>();
const draft = defineModel<string>("draft");
const referencedSkills = defineModel<AgentReferencedSkills>("referencedSkills", { default: () => [] });
const shell = inject(shellContextKey)!;
const labels = computed(() => shell.labels.value);
const sendErrorLabels = computed(() => props.sendError
  ? conversationSendErrorDisplayLabels(props.sendError, labels.value)
  : labels.value.errorDetails ?? {});
const slots = useSlots();
const paired = computed(() => props.feature?.withConversation === true);
</script>

<template>
  <PagePane :title="feature?.label" :view="view" :paired="paired" :scrolls-itself="feature?.scrollsItself" :labels="labels" @expand="emit('expand')" @collapse="emit('collapse')" @close="emit('close')" @menu="emit('menu')">
    <template v-if="slots.header" #header><slot name="header" /></template>
    <slot />
    <template v-if="paired && view === 'full'" #dock>
      <div class="pane-dock">
        <slot name="questions-dock" />
        <ShellComposer :key="draftScope" v-model:draft="draft" v-model:referenced-skills="referencedSkills" :available-skills="availableSkills" floating :busy="busy" :sending="sending" :disabled="disabled" :labels="labels" :tray="tray" :entry="entry" @send="(text, skills) => skills?.length ? emit('send', text, tray, skills) : emit('send', text, tray)" @stop="emit('stop')">
          <template v-if="slots['composer-context']" #context><slot name="composer-context" /></template>
        </ShellComposer>
        <ErrorDisplay v-if="sendError" class="pane-send-error" :error="sendError" :labels="sendErrorLabels" />
      </div>
    </template>
  </PagePane>
</template>

<style scoped>
/*
 * Full, the composer floats over the page, the platform's one row with what a message carries inside it, the questions
 * over it; only they take the pointer, the page shows around them.
 */
.pane-dock {
  position: absolute;
  z-index: 3;
  left: 0;
  right: 0;
  bottom: 0;
  display: flex;
  flex-direction: column;
  width: 100%;
  padding: 0 var(--spacing-lg) var(--shell-composer-foot);
  box-sizing: border-box;
  pointer-events: none;
}
.pane-dock > * {
  pointer-events: auto;
}
.pane-dock > :deep(.composer-placement) {
  pointer-events: none;
}
.pane-dock > .shell-questions,
.pane-dock > .pane-send-error {
  width: min(760px, 100%);
  margin-inline: auto;
}
.pane-dock > .pane-send-error {
  margin-top: var(--spacing-sm);
}
.pane-dock > :deep(.composer-unfold) {
  position: absolute;
  right: var(--spacing-lg);
  pointer-events: auto;
}
</style>
