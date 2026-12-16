import { expect, it, vi } from "vitest";
import { createApp, defineComponent, h, inject } from "vue";
import type { Router } from "vue-router";
import { createAttachmentTray, pageCounterKey, type PageCounter } from "@ontomato/agent-shell-ui";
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
