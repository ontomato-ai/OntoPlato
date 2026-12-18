import { expect, it, vi } from "vitest";
import { createApp, defineComponent, h, inject, nextTick } from "vue";
import type { Router } from "vue-router";
import { pageCounterKey, type PageCounter } from "@ontomato/agent-shell-ui";
import type { AgentAvailableSkill } from "@ontomato/contracts/agent-runtime-skills";
import { workbenchI18n } from "@ontomato/platform-core/i18n";

const skill: AgentAvailableSkill = {
  skill: { namespace: { kind: "provider", provider: "platform" }, name: "deep-analysis" },
  title: "Deep analysis",
  description: "Analyze deeply",
  preload: false,
  surface: "intent",
};

const client = vi.hoisted(() => ({
  listAgents: vi.fn(async () => []),
  listAvailableSkills: vi.fn(),
  listSessions: vi.fn(async () => ({ sessions: [], nextCursor: null })),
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

function mountCounter() {
  const push = vi.fn(async () => undefined);
  let counter: PageCounter | undefined;
  const Child = defineComponent({ setup() { counter = inject(pageCounterKey); return () => null; } });
  const currentRoute = { value: { path: "/", query: {} } };
  const app = createApp({ setup() { providePlatformPageCounter({ push, currentRoute } as unknown as Router); return () => h(Child); } });
  app.mount(document.createElement("div"));
  return { counter: counter!, push, app };
}

it("exposes the agent's available skills through the page counter", async () => {
  client.listAvailableSkills.mockReset();
  client.listAvailableSkills.mockResolvedValue([skill]);
  const { counter, app } = mountCounter();

  await expect(counter.availableSkills?.("agent-1")).resolves.toEqual([skill]);
  expect(client.listAvailableSkills).toHaveBeenCalledWith("agent-1");

  const locale = workbenchI18n().global.locale;
  const previousLocale = locale.value;
  const revision = counter.availableSkillsRevision?.value ?? 0;
  locale.value = previousLocale === "en" ? "zh-CN" : "en";
  await nextTick();
  expect(counter.availableSkillsRevision?.value).toBe(revision + 1);
  locale.value = previousLocale;
  app.unmount();
});

it("hands a page-foot question's references to the workbench with its text instead of starting a conversation of their own", async () => {
  client.createSession.mockClear();
  client.send.mockClear();
  const { counter, push, app } = mountCounter();

  await counter.ask("agent-1", "Analyze this page", "/reports", undefined, undefined, [skill.skill]);

  expect(client.createSession).not.toHaveBeenCalled();
  expect(client.send).not.toHaveBeenCalled();
  expect(push).toHaveBeenCalledWith(expect.objectContaining({
    query: { agentId: "agent-1", prompt: "Analyze this page", page: "/reports", skills: JSON.stringify([skill.skill]) },
  }));
  app.unmount();
});

it("sends a question without references through the handoff without a skills parameter", async () => {
  const { counter, push, app } = mountCounter();

  await counter.ask("agent-1", "Analyze this page", "/reports");

  expect(push).toHaveBeenCalledWith(expect.objectContaining({
    query: { agentId: "agent-1", prompt: "Analyze this page", page: "/reports" },
  }));
  app.unmount();
});

it("keeps runtime references on an entry's direct submit", async () => {
  client.createSession.mockClear();
  client.send.mockClear();
  const { counter, push, app } = mountCounter();

  await expect(counter.ask("agent-1", "Analyze this page", "/reports", { submit: true, newSession: true }, undefined, [
    skill.skill,
  ])).resolves.toBe(true);

  expect(client.createSession).toHaveBeenCalledWith("agent-1");
  expect(client.send).toHaveBeenCalledWith("session-1", {
    message: "Analyze this page",
    referencedSkills: [skill.skill],
  });
  expect(push).toHaveBeenCalledWith(expect.objectContaining({
    query: expect.objectContaining({ agentId: "agent-1", sessionId: "session-1", page: "/reports" }),
  }));
  app.unmount();
});
