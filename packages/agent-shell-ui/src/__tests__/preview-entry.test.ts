import { afterEach, expect, it, vi } from "vitest";
import { createApp, defineComponent, h, nextTick, ref, type App } from "vue";
import { EXECUTION_CONTEXT_HEADER, previewExecutionContextHeader } from "@ontomato/contracts/execution-context";
import type { AgentReferencedSkills } from "@ontomato/contracts/agent-runtime-skills";
import { createAttachmentTray } from "../composer-attachments";
import { createAgentHostClient } from "../host";
import AgentShell from "../components/AgentShell.vue";
import { pageCounterKey } from "../page-counter";
import { servePageComposerKey, type PageComposerExpand } from "../page-composer-entry";
import { testDisplay } from "./display";
import { useAgentNav } from "../useAgentNav";
import type { ShellLabels, ShellWorkbenchDeclaration } from "../types";

/*
 * A preview's conversation entry never goes on in the conversation the reader has open: it opens one of its own, as the
 * preview's, so every run in it runs as the preview whichever composer took the entry.
 */
const agentId = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const openSessionId = "99999999-9999-4999-8999-999999999999";
const createdSessionId = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
const workbench: ShellWorkbenchDeclaration = { id: "agents", label: "Agent platform", features: [] };
const labels = { placeholder: "Message", send: "Send", stop: "Stop" } as unknown as ShellLabels;
const created = { id: createdSessionId, agentId, title: "", origin: "user", createdAt: new Date(0).toISOString(), latestRun: null };

let app: App | null = null;
afterEach(() => { app?.unmount(); app = null; document.body.innerHTML = ""; });

async function settle() {
  for (let index = 0; index < 4; index += 1) {
    await nextTick();
    await new Promise((resolve) => setTimeout(resolve, 0));
  }
}

it("opens a preview's entry as a new conversation of the preview's own, even beside an open conversation with the same agent", async () => {
  const ask = vi.fn(async () => {});
  const send = vi.fn();
  const agent = { id: agentId, name: "Assistant", description: "", icon: null, enabled: true, applicationId: "agents", attachments: { files: true, images: true } };
  const request = vi.fn(async (path: string) => {
    if (path === "/agents") return Response.json({ agents: [agent] });
    if (path.startsWith("/sessions?")) return Response.json({ sessions: [], nextCursor: null });
    throw new Error(`Unexpected preview shell request: ${path}`);
  });
  const client = createAgentHostClient({ request });
  const sessionId = ref<string | null>(openSessionId);
  const shownAgent = ref<string | null>(agentId);
  const served: PageComposerExpand[] = [];
  const display = testDisplay(workbench, {});
  const Host = defineComponent({
    setup() {
      const nav = useAgentNav({
        client: () => client, agentId: () => shownAgent.value, setAgentId: (id) => (shownAgent.value = id),
        sessionId: () => sessionId.value, setSessionId: (id) => (sessionId.value = id),
      });
      void nav.loadAgents();
      return () => h(AgentShell, {
        workbench, client, labels, nav, agentId: shownAgent.value, display,
        "onUpdate:agentId": (id: string | null) => (shownAgent.value = id),
        sessionId: sessionId.value, "onUpdate:sessionId": (id: string | null) => (sessionId.value = id),
        onSend: send,
      });
    },
  });
  const root = document.createElement("div");
  document.body.appendChild(root);
  app = createApp(Host);
  app.provide(pageCounterKey, {
    ask, agents: async () => [agent], pageAgents: async () => ({ agents: [agent] }),
    preferredAgentId: shownAgent,
  });
  app.provide(servePageComposerKey, (expand: PageComposerExpand) => {
    served.push(expand);
    return () => void served.splice(served.indexOf(expand), 1);
  });
  app.mount(root);
  await settle();

  await served.at(-1)!({ target: { kind: "id", id: agentId }, prefill: "Which orders are late?", submit: true, preview: true });
  await settle();
  expect(ask).toHaveBeenCalledTimes(1);
  expect(ask).toHaveBeenCalledWith(agentId, "Which orders are late?", undefined, {
    submit: true, newSession: true, preview: true, pageSkill: undefined,
  });
  expect(send).not.toHaveBeenCalled();
  expect(sessionId.value).toBe(openSessionId);
  expect(request.mock.calls.every(([path]) => path === "/agents" || path.startsWith("/sessions?"))).toBe(true);

  await served.at(-1)!({ target: { kind: "id", id: agentId }, prefill: "And on the live page?", submit: true, newSession: true });
  await settle();
  expect(ask).toHaveBeenCalledTimes(1);
  expect(sessionId.value).toBeNull();
  expect(send).toHaveBeenCalledTimes(1);
  expect(send).toHaveBeenCalledWith("And on the live page?", undefined, { programmatic: true });
});

it("keeps a failed preview entry's text in the draft, reports a structured error, and retries through the preview counter", async () => {
  const ask = vi.fn(async () => {});
  const send = vi.fn();
  const previewErrors: unknown[] = [];
  const agent = { id: agentId, name: "Assistant", description: "", icon: null, enabled: true, applicationId: "agents", attachments: { files: true, images: true } };
  const request = vi.fn(async (path: string) => {
    if (path === "/agents") return Response.json({ agents: [agent] });
    if (path.startsWith("/sessions?")) return Response.json({ sessions: [], nextCursor: null });
    throw new Error(`Unexpected preview shell request: ${path}`);
  });
  const client = createAgentHostClient({ request });
  const sessionId = ref<string | null>(openSessionId);
  const shownAgent = ref<string | null>(agentId);
  const draft = ref("Existing live note");
  const shellRef = ref<InstanceType<typeof AgentShell> | null>(null);
  const served: PageComposerExpand[] = [];
  const display = testDisplay(workbench, {});
  const Host = defineComponent({
    setup() {
      const nav = useAgentNav({
        client: () => client, agentId: () => shownAgent.value, setAgentId: (id) => (shownAgent.value = id),
        sessionId: () => sessionId.value, setSessionId: (id) => (sessionId.value = id),
      });
      void nav.loadAgents();
      return () => h(AgentShell, {
        ref: shellRef,
        workbench, client, labels, nav, agentId: shownAgent.value, display,
        "onUpdate:agentId": (id: string | null) => (shownAgent.value = id),
        sessionId: sessionId.value, "onUpdate:sessionId": (id: string | null) => (sessionId.value = id),
        draft: draft.value, "onUpdate:draft": (value: string | undefined) => (draft.value = value ?? ""),
        onSend: send,
        onPreviewSendError: (error: unknown) => previewErrors.push(error),
      });
    },
  });
  const root = document.createElement("div");
  document.body.appendChild(root);
  app = createApp(Host);
  app.provide(pageCounterKey, {
    ask, agents: async () => [agent], pageAgents: async () => ({ agents: [agent] }),
    preferredAgentId: shownAgent,
  });
  app.provide(servePageComposerKey, (expand: PageComposerExpand) => {
    served.push(expand);
    return () => void served.splice(served.indexOf(expand), 1);
  });
  app.mount(root);
  await settle();

  ask.mockRejectedValueOnce(new TypeError("Failed to fetch"));
  await expect(served.at(-1)!({
    target: { kind: "id", id: agentId }, prefill: "Which orders are late?", submit: true, preview: true,
  })).resolves.toBeUndefined();
  await settle();

  expect(sessionId.value).toBe(openSessionId);
  expect(send).not.toHaveBeenCalled();
  expect(draft.value).toBe("Existing live note\n\nWhich orders are late?");
  expect(previewErrors.at(-1)).toMatchObject({ code: "NETWORK_UNREACHABLE", detail: "Failed to fetch" });

  // Retrying the preserved draft (even after adding an attachment) still routes through the preview counter
  // instead of leaking into the open live session.
  const tray = createAttachmentTray(() => ({ files: true, images: false }));
  await tray.add([new File(["a,b"], "orders.csv", { type: "text/csv" })]);
  ask.mockResolvedValueOnce(undefined);
  await expect(shellRef.value!.retryPreviewSend(draft.value, tray)).resolves.toBe("handled");
  expect(ask).toHaveBeenCalledTimes(2);
  expect(ask).toHaveBeenLastCalledWith(agentId, "Existing live note\n\nWhich orders are late?", undefined, {
    submit: true, newSession: true, preview: true, pageSkill: undefined,
  }, tray);
  expect(draft.value).toBe("");
  expect(previewErrors.at(-1)).toBeNull();
  expect(send).not.toHaveBeenCalled();
  expect(sessionId.value).toBe(openSessionId);

  // Editing the restored preview text away (even if it still contains the original substring) drops the preview binding.
  ask.mockRejectedValueOnce(new TypeError("Failed to fetch"));
  await served.at(-1)!({
    target: { kind: "id", id: agentId }, prefill: "Which orders are late?", submit: true, preview: true,
  });
  await settle();
  await expect(shellRef.value!.retryPreviewSend("Do not Which orders are late?")).resolves.toBe("pass");
  await expect(shellRef.value!.retryPreviewSend("Which orders are late?")).resolves.toBe("pass");

  // Rule 1: user-written text matching a failed preview prompt is never deleted when switching to a live entry.
  draft.value = "Which orders are late?";
  await nextTick();
  ask.mockRejectedValueOnce(new TypeError("Failed to fetch"));
  await served.at(-1)!({
    target: { kind: "id", id: agentId }, prefill: "Which orders are late?", submit: true, preview: true,
  });
  await settle();
  await served.at(-1)!({ target: { kind: "id", id: agentId } });
  await settle();
  expect(draft.value).toBe("Which orders are late?");
  expect(previewErrors.at(-1)).toBeNull();

  // Rule 2: after a failed preview auto-submit, switching to a same-agent live entry without prefill drops the
  // hidden preview binding while keeping the text in the box, so sending delivers it as a normal live message.
  draft.value = "";
  await nextTick();
  ask.mockRejectedValueOnce(new TypeError("Failed to fetch"));
  await served.at(-1)!({
    target: { kind: "id", id: agentId }, prefill: "Preview only question", submit: true, preview: true,
  });
  await settle();
  expect(draft.value).toBe("Preview only question");

  await served.at(-1)!({ target: { kind: "id", id: agentId } });
  await settle();
  expect(draft.value).toBe("Preview only question");
  expect(previewErrors.at(-1)).toBeNull();
  await expect(shellRef.value!.retryPreviewSend(draft.value)).resolves.toBe("pass");
});

it("marks the request that opens a preview's conversation, and only that one", async () => {
  const request = vi.fn(async (_path: string, _init: RequestInit) => Response.json({ session: created }));
  const client = createAgentHostClient({ request });
  await client.createSession(agentId, { preview: true });
  await client.createSession(agentId);
  const markers = request.mock.calls.map(([, init]) => new Headers(init.headers).get(EXECUTION_CONTEXT_HEADER));
  expect(markers).toEqual([previewExecutionContextHeader, null]);
});

it("does not write a failed preview retry over a draft the reader began while it was on its way", async () => {
  let rejectRetry!: (reason: unknown) => void;
  const ask = vi.fn(async () => {});
  const agent = { id: agentId, name: "Assistant", description: "", icon: null, enabled: true, applicationId: "agents", attachments: { files: true, images: true } };
  const request = vi.fn(async (path: string) => {
    if (path === "/agents") return Response.json({ agents: [agent] });
    if (path.startsWith("/sessions?")) return Response.json({ sessions: [], nextCursor: null });
    throw new Error(`Unexpected preview shell request: ${path}`);
  });
  const client = createAgentHostClient({ request });
  const sessionId = ref<string | null>(openSessionId);
  const shownAgent = ref<string | null>(agentId);
  const draft = ref("");
  const skill = { skill: { namespace: { kind: "provider" as const, provider: "platform" }, name: "report-writer" }, title: "Report writer" };
  const newer = { skill: { namespace: { kind: "provider" as const, provider: "platform" }, name: "data-retrieval" }, title: "Data retrieval" };
  const referencedSkills = ref<AgentReferencedSkills>([]);
  const shellRef = ref<InstanceType<typeof AgentShell> | null>(null);
  const served: PageComposerExpand[] = [];
  const display = testDisplay(workbench, {});
  const Host = defineComponent({
    setup() {
      const nav = useAgentNav({
        client: () => client, agentId: () => shownAgent.value, setAgentId: (id) => (shownAgent.value = id),
        sessionId: () => sessionId.value, setSessionId: (id) => (sessionId.value = id),
      });
      void nav.loadAgents();
      return () => h(AgentShell, {
        ref: shellRef,
        workbench, client, labels, nav, agentId: shownAgent.value, display,
        "onUpdate:agentId": (id: string | null) => (shownAgent.value = id),
        sessionId: sessionId.value, "onUpdate:sessionId": (id: string | null) => (sessionId.value = id),
        draft: draft.value, "onUpdate:draft": (value: string | undefined) => (draft.value = value ?? ""),
        referencedSkills: referencedSkills.value,
        "onUpdate:referencedSkills": (value: AgentReferencedSkills | undefined) => (referencedSkills.value = value ?? []),
      });
    },
  });
  const root = document.createElement("div");
  document.body.appendChild(root);
  app = createApp(Host);
  app.provide(pageCounterKey, {
    ask, agents: async () => [agent], pageAgents: async () => ({ agents: [agent] }),
    preferredAgentId: shownAgent,
  });
  app.provide(servePageComposerKey, (expand: PageComposerExpand) => {
    served.push(expand);
    return () => void served.splice(served.indexOf(expand), 1);
  });
  app.mount(root);
  await settle();

  ask.mockRejectedValueOnce(new TypeError("Failed to fetch"));
  await served.at(-1)!({ target: { kind: "id", id: agentId }, prefill: "Which orders are late?", submit: true, preview: true });
  await settle();
  expect(draft.value).toBe("Which orders are late?");

  // The reader retries with a chip; the composer clears its chips as the message leaves.
  referencedSkills.value = [skill];
  ask.mockImplementationOnce(() => new Promise<void>((_resolve, reject) => { rejectRetry = reject; }));
  const retry = shellRef.value!.retryPreviewSend("Which orders are late?", undefined, [skill.skill]);
  referencedSkills.value = [];
  await settle();
  // While it is on its way the reader starts another message.
  draft.value = "A different question";
  referencedSkills.value = [newer];
  await settle();
  rejectRetry(new TypeError("Failed to fetch"));
  await expect(retry).resolves.toBe("handled");
  await settle();

  expect(draft.value).toBe("A different question");
  expect(referencedSkills.value).toEqual([newer]);
});
