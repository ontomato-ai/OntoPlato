import { expect, it, vi } from "vitest";
import { createApp, defineComponent, h, inject } from "vue";
import { createMemoryHistory, createRouter, type Router } from "vue-router";
import { createAttachmentTray, pageCounterKey, type PageCounter } from "@ontomato/agent-shell-ui";
import { platformRoutes } from "@ontomato/platform-shell/routes";
import type { UserAttachment } from "@ontomato/contracts/user-attachments";

const client = vi.hoisted(() => ({
  listAgents: vi.fn(),
  listSessions: vi.fn(),
  createSession: vi.fn(async () => ({ id: "session-1" })),
  uploadInput: vi.fn(),
  send: vi.fn(async () => ({})),
}));
vi.mock("@ontomato/platform-core/assistant-host", () => ({
  createAssistantClient: () => client,
  createPreviewAssistantClient: () => client,
}));
vi.mock("@ontomato/platform-web", () => ({ readRememberedAgent: () => null, readRememberedSession: () => null }));

const { providePlatformPageCounter } = await import("../page-counter");

/*
 * A message written at a page's foot normally travels to the conversation in its address. Files cannot: a message that
 * carries them is sent from the page, in a new conversation, with the files put into it first.
 */
it("sends a message carrying files from the page in a new conversation even when navigation after acceptance fails", async () => {
  const push = vi.fn(async () => undefined);
  let counter: PageCounter | undefined;
  const Child = defineComponent({ setup() { counter = inject(pageCounterKey); return () => null; } });
  const app = createApp({ setup() { providePlatformPageCounter({ push } as unknown as Router); return () => h(Child); } });
  app.mount(document.createElement("div"));

  const tray = createAttachmentTray(() => ({ files: true, images: false }));
  await tray.add([new File(["a,b"], "rows.csv", { type: "text/csv" })]);
  const stored: UserAttachment = { path: "inputs/rows.csv", name: "rows.csv", size: 3, mediaType: "text/csv" };
  client.uploadInput.mockResolvedValue(stored);
  push.mockRejectedValueOnce(new Error("navigation cancelled after acceptance"));

  await expect(counter!.ask("agent-1", "How many rows?", "/reports", undefined, tray)).resolves.toBe(true);

  expect(client.createSession).toHaveBeenCalledWith("agent-1");
  expect(client.uploadInput).toHaveBeenCalledWith("session-1", expect.any(Blob), "rows.csv");
  expect(client.send).toHaveBeenCalledWith("session-1", { message: "How many rows?", attachments: [stored] });
  expect(tray.items).toEqual([]);
  expect(push).toHaveBeenCalledWith(expect.objectContaining({ query: { agentId: "agent-1", sessionId: "session-1", page: "/reports" } }));
  app.unmount();
});

it("re-uploads attachments to the new session when retrying after a failed page send", async () => {
  client.createSession.mockReset();
  client.uploadInput.mockReset();
  client.send.mockReset();
  const push = vi.fn(async () => undefined);
  let counter: PageCounter | undefined;
  const Child = defineComponent({ setup() { counter = inject(pageCounterKey); return () => null; } });
  const app = createApp({ setup() { providePlatformPageCounter({ push } as unknown as Router); return () => h(Child); } });
  app.mount(document.createElement("div"));

  const tray = createAttachmentTray(() => ({ files: true, images: false }));
  await tray.add([new File(["a,b"], "rows.csv", { type: "text/csv" })]);
  const stored1: UserAttachment = { path: "inputs/s1-rows.csv", name: "rows.csv", size: 3, mediaType: "text/csv" };
  const stored2: UserAttachment = { path: "inputs/s2-rows.csv", name: "rows.csv", size: 3, mediaType: "text/csv" };
  client.createSession.mockResolvedValueOnce({ id: "session-1" }).mockResolvedValueOnce({ id: "session-2" });
  client.uploadInput.mockImplementation(async (sessionId: string) => (sessionId === "session-1" ? stored1 : stored2));
  client.send
    .mockRejectedValueOnce(Object.assign(new Error("Bad gateway"), { status: 502 }))
    .mockResolvedValueOnce({});

  await expect(counter!.ask("agent-1", "How many rows?", "/reports", undefined, tray)).rejects.toThrow("Bad gateway");
  expect(tray.items).toHaveLength(1);

  await expect(counter!.ask("agent-1", "How many rows?", "/reports", undefined, tray)).resolves.toBe(true);
  expect(client.uploadInput).toHaveBeenCalledTimes(2);
  expect(client.uploadInput).toHaveBeenNthCalledWith(1, "session-1", expect.any(Blob), "rows.csv");
  expect(client.uploadInput).toHaveBeenNthCalledWith(2, "session-2", expect.any(Blob), "rows.csv");
  expect(client.send).toHaveBeenNthCalledWith(2, "session-2", { message: "How many rows?", attachments: [stored2] });
  expect(tray.items).toEqual([]);
  app.unmount();
});

it("sends and clears only the attachments that were in the tray when ask() was submitted", async () => {
  client.createSession.mockReset();
  client.uploadInput.mockReset();
  client.send.mockReset();
  const push = vi.fn(async () => undefined);
  let counter: PageCounter | undefined;
  const Child = defineComponent({ setup() { counter = inject(pageCounterKey); return () => null; } });
  const app = createApp({ setup() { providePlatformPageCounter({ push } as unknown as Router); return () => h(Child); } });
  app.mount(document.createElement("div"));

  const tray = createAttachmentTray(() => ({ files: true, images: false }));
  await tray.add([new File(["a"], "a.csv", { type: "text/csv" })]);
  let resolveSession!: (value: { id: string }) => void;
  client.createSession.mockImplementationOnce(() => new Promise((resolve) => { resolveSession = resolve; }));
  const storedA: UserAttachment = { path: "inputs/a.csv", name: "a.csv", size: 1, mediaType: "text/csv" };
  client.uploadInput.mockResolvedValue(storedA);
  client.send.mockResolvedValue({});

  const pending = counter!.ask("agent-1", "Check a", "/reports", { submit: true, newSession: true, preview: true }, tray);
  // Adding b.csv while session creation is still pending must neither ride along nor be cleared by the accepted send.
  await tray.add([new File(["b"], "b.csv", { type: "text/csv" })]);
  resolveSession({ id: "preview-1" });
  await expect(pending).resolves.toBe(true);

  expect(client.uploadInput).toHaveBeenCalledTimes(1);
  expect(client.uploadInput).toHaveBeenCalledWith("preview-1", expect.any(Blob), "a.csv");
  expect(client.send).toHaveBeenCalledWith("preview-1", { message: "Check a", attachments: [storedA] });
  expect(tray.items.map((item) => item.name)).toEqual(["b.csv"]);
  app.unmount();
});

it("does not navigate away when an in-flight ask() is superseded before completion", async () => {
  client.createSession.mockReset();
  client.uploadInput.mockReset();
  client.send.mockReset();
  const push = vi.fn(async () => undefined);
  let counter: PageCounter | undefined;
  const Child = defineComponent({ setup() { counter = inject(pageCounterKey); return () => null; } });
  const app = createApp({ setup() { providePlatformPageCounter({ push } as unknown as Router); return () => h(Child); } });
  app.mount(document.createElement("div"));

  let resolveSend!: (value: Record<string, never>) => void;
  let markSendStarted!: () => void;
  const sendStarted = new Promise<void>((resolve) => { markSendStarted = resolve; });
  client.createSession.mockResolvedValueOnce({ id: "preview-2" });
  client.send.mockImplementationOnce(() => {
    markSendStarted();
    return new Promise((resolve) => { resolveSend = resolve; });
  });

  const pending = counter!.ask("agent-1", "Preview question", "/dashboards", { submit: true, newSession: true, preview: true });
  await sendStarted;
  counter!.supersede!();
  resolveSend({});

  await expect(pending).resolves.toBe(false);
  expect(push).not.toHaveBeenCalled();
  app.unmount();
});

it("aborts a superseded submit navigation right before commit even after router.push enters an async admission guard", async () => {
  client.createSession.mockReset();
  client.uploadInput.mockReset();
  client.send.mockReset();
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: "/dashboards", component: defineComponent({ render: () => h("div", "Dashboard") }) },
      { path: platformRoutes.chat.path, component: defineComponent({ render: () => h("div", "Chat") }) },
    ],
  });
  await router.push("/dashboards");

  let releaseGuard!: () => void;
  let markGuardEntered!: () => void;
  const guardEntered = new Promise<void>((resolve) => { markGuardEntered = resolve; });
  router.beforeEach(async (to) => {
    if (to.path === platformRoutes.chat.path) {
      markGuardEntered();
      await new Promise<void>((resolve) => { releaseGuard = resolve; });
    }
    return true;
  });

  let counter: PageCounter | undefined;
  const Child = defineComponent({ setup() { counter = inject(pageCounterKey); return () => null; } });
  const app = createApp({ setup() { providePlatformPageCounter(router); return () => h(Child); } });
  app.use(router);
  app.mount(document.createElement("div"));

  client.createSession.mockResolvedValueOnce({ id: "preview-3" });
  client.send.mockResolvedValueOnce({});

  const pending = counter!.ask("agent-1", "Preview question", "/dashboards", { submit: true, newSession: true, preview: true });
  await guardEntered;
  counter!.supersede!();
  releaseGuard();

  await expect(pending).resolves.toBe(false);
  expect(router.currentRoute.value.path).toBe("/dashboards");
  app.unmount();
});
