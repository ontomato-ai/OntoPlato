<script setup lang="ts">
import { GewuModelingWorkbench as BuiltinWorkbench } from "../generated/gewu-modeling.js";

import { inject, provide, watch } from "vue";
import { pageSessionStream, usePanelChatHost } from "@ontomato/agent-shell-ui";
import { conversationStreamShell } from "../../../agent-shell-ui/src/session-run-notices";
import { useMemberParam } from "@ontomato/panel-runtime/core/member";
import { usePanelContext } from "@ontomato/panel-runtime/core/context";

defineOptions({ inheritAttrs: false });

// Use the same view and session guards as AgentChat. A hidden or replaced
// conversation must never answer an earlier run's live page requests.
const host = usePanelChatHost();
const stream = inject(pageSessionStream, null);
const session = useMemberParam("sessionTarget");
const panel = usePanelContext();
const display = () => host?.display?.() ?? null;
watch(display, (current, _, cleanup) => {
  if (!current || !stream) return;
  const release = panel.instance.registerSessionStateKeys?.(["sessionTarget"]);
  const shell = conversationStreamShell(current, () => {
    const target = session.value.value;
    return target && typeof target === "object" && "primaryKey" in target
      ? String(target.primaryKey) : null;
  });
  const detach = stream.attach(shell);
  cleanup(() => { detach(); release?.(); });
}, { immediate: true });

provide("gewu.presentation", () => {
  const current = display();
  if (!stream || !current) return {};
  const observed = current.snapshot();
  const page = observed.known && observed.target?.kind === "page" ? observed.target : null;
  return { presentationBinding: { viewId: stream.binding.viewId, ...(page && { initialPage: page }) } };
});
</script>

<template>
  <BuiltinWorkbench v-bind="$attrs">
    <template v-if="$slots.sync" #sync><slot name="sync" /></template>
  </BuiltinWorkbench>
</template>
