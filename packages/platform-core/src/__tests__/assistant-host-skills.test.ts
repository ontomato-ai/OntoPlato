import { expect, it, vi } from "vitest";
import { createAssistantClient } from "../assistant-host";

it("reads an agent's available skills through the assistant host endpoint", async () => {
  const skill = {
    skill: { namespace: { kind: "provider", provider: "platform" }, name: "deep-analysis" },
    title: "Deep analysis",
    description: "Analyze deeply",
    preload: false,
    surface: "intent",
  };
  const request = vi.fn(async () => ({ json: async () => ({ skills: [skill] }) }) as Response);
  const client = createAssistantClient(request);

  await expect(client.listAvailableSkills("agent 1")).resolves.toEqual([skill]);
  expect(request).toHaveBeenCalledWith("/assistant/agents/agent%201/available-skills", {});
});
