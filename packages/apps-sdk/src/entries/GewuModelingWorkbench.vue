<script setup lang="ts">
import { GewuModelingWorkbench as BuiltinWorkbench } from "../generated/gewu-modeling.js";

import { inject, onScopeDispose, provide, ref, watch } from "vue";
import { displayQuestions, shellQuestions, type ShellQuestions } from "../../../agent-shell-ui/src/context";
import type { PanelQuestionSettlement } from "@ontomato/contracts/panel-agent";
import { pageSessionStream, sessionRunNotices, usePanelChatHost, useSessionRunFeed } from "@ontomato/agent-shell-ui";
import { useDocumentVisible } from "@ontomato/foundation-ui/visibility";
import { createAssistantClient } from "@ontomato/platform-core/assistant-host";
import { nodeApiFetch } from "@ontomato/platform-core/utils/api";
import { gewuSessionPort } from "./gewu/modeling-session-feed";
import { conversationStreamShell } from "../../../agent-shell-ui/src/session-run-notices";
import { useMemberParam } from "@ontomato/panel-runtime/core/member";
import { usePanelContext } from "@ontomato/panel-runtime/core/context";

defineOptions({ inheritAttrs: false });

// Use the same view and session guards as AgentChat. A hidden or replaced
// conversation must never answer an earlier run's live page requests.
const host = usePanelChatHost();
const stream = inject(pageSessionStream, null);
const notices = inject(sessionRunNotices, null);
const visible = useDocumentVisible();
const sharedReady = ref(false);
const localReady = ref(false);
const localEnabled = ref(false);
let disposed = false;
onScopeDispose(() => { disposed = true; });
// A session list notification is not a presentation connection. After
// losing the view, only a new ready frame can arm the shared binding again.
if (notices) watch(notices, frame => {
  if (visible.value && frame?.type === "ready")
    sharedReady.value = "connectionId" in frame && !!frame.connectionId;
}, { immediate: true, flush: "sync" });
function viewDisconnected() {
  sharedReady.value = localReady.value = false;
}
if (typeof window !== "undefined") {
  window.addEventListener("offline", viewDisconnected);
  onScopeDispose(() => window.removeEventListener("offline", viewDisconnected));
}
watch(visible, shown => {
  if (!shown) viewDisconnected();
}, { flush: "sync" });
const session = useMemberParam("sessionTarget");
const panel = usePanelContext();
const display = () => host?.display?.() ?? null;
// Do not create a second subscription on a working platform feed. If a send
// needs the foreground fallback, keep its own view stable across reconnects.
const foreground = useSessionRunFeed({
  enabled: () => localEnabled.value && !!display() && !!stream,
  port: () => gewuSessionPort(createAssistantClient().sessionRuns, nodeApiFetch, () => { localReady.value = false; }),
  sessions: () => [],
  presentation: true,
  onError: () => { localReady.value = false; },
});
// The rest of this panel still sees the host feed, not the scoped fallback.
if (stream) provide(pageSessionStream, stream);
if (notices) provide(sessionRunNotices, notices);
const viewedSession = () => {
  const target = session.value.value;
  return target && typeof target === "object" && "primaryKey" in target
    ? String(target.primaryKey) : null;
};
// The same owner-scoped preference as AgentShell. Never expose dispatch to
// the settings control, or change a different conversation on navigation.
const settings = host?.panelOperations;
if (settings) provide("gewu.panelSettings", {
  read: (key: string) => !disposed && key && key === viewedSession() ? settings.read(key) : null,
  write(key: string, confirm: boolean) {
    if (disposed || !key || key !== viewedSession() || typeof confirm !== "boolean")
      throw Error("会话已切换，未修改执行设置。");
    return settings.write(key, confirm);
  },
});
// Reuse the platform's authenticated host operations. The workbench never
// talks to governance APIs directly and never discovers records from chat text.
if (settings?.readUnsettledWrites && settings.reconcileUnsettledWrite) {
  const readUnsettledWrites = settings.readUnsettledWrites.bind(settings);
  const reconcileUnsettledWrite = settings.reconcileUnsettledWrite.bind(settings);
  provide("gewu.unsettledWrites", {
    read: () => {
      if (disposed) throw Error("工作台已关闭，未读取未结算写入。");
      return readUnsettledWrites();
    },
    reconcile: (intentId: string) => {
      if (disposed) throw Error("会话已关闭，未核对未结算写入。");
      if (typeof intentId !== "string" || !intentId.trim()) throw Error("未结算记录无效。");
      return reconcileUnsettledWrite(intentId);
    },
  });
}
watch(display, (current, _, cleanup) => {
  if (!current || !stream) return;
  const release = panel.instance.registerSessionStateKeys?.(["sessionTarget"]);
  const shell = conversationStreamShell(current, viewedSession);
  const detach = stream.attach(shell);
  const detachLocal = foreground.stream?.attach({
    ...shell,
    ready() { localReady.value = visible.value; shell.ready(); },
  });
  cleanup(() => { detachLocal?.(); detach(); release?.(); });
}, { immediate: true });

// Keep platform confirmations on the native dispatch path. Only the index of an
// actual user selection may authorize a prepared action; free text never does.
provide("gewu.answer", (
  deliver: ShellQuestions["answer"],
  settled: (message?: string, settlement?: PanelQuestionSettlement) => void,
) => displayQuestions(shellQuestions(ref([]), ref(false), deliver), display, viewedSession,
  host?.panelOperations, { onSettled: settled }).answer);

function liveStream() {
  return localReady.value ? foreground.stream : sharedReady.value ? stream : null;
}
function waitForView(ms: number) {
  if (liveStream() || !visible.value || disposed) return;
  return new Promise<void>(resolve => {
    const done = () => { stop(); clearTimeout(timer); resolve(); };
    const timer = setTimeout(done, ms);
    const stop = watch([sharedReady, localReady, visible], done);
  });
}
provide("gewu.presentation", async (key: string) => {
  if (!key || viewedSession() !== key) throw Error("会话已切换，未发送。");
  if (typeof navigator !== "undefined" && navigator.onLine === false) throw Error("网络已断开，请恢复连接后再发送。");
  if (!stream || !display()) return {};
  await waitForView(800);
  if (!disposed && visible.value && !liveStream() && viewedSession() === key) {
    localEnabled.value = true;
    await waitForView(5000);
  }
  const connected = liveStream();
  const current = display();
  if (disposed || !visible.value || viewedSession() !== key || !current) throw Error("建模页面已切换，未发送。");
  if (!connected) return {};
  const observed = current.snapshot();
  const page = observed.known && observed.target?.kind === "page" ? observed.target : null;
  return { presentationBinding: { viewId: connected.binding.viewId, ...(page && { initialPage: page }) } };
});
</script>

<template>
  <BuiltinWorkbench v-bind="$attrs">
    <template v-for="(_, name) in $slots" #[name]="scope"><slot :name="name" v-bind="scope ?? {}" /></template>
  </BuiltinWorkbench>
</template>
