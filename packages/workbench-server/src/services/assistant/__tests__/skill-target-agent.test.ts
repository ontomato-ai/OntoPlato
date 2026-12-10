import { beforeEach, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ agent: vi.fn() }));
vi.mock("../store", () => ({ assistantStore: { agent: mocks.agent } }));

const { readSkillTargetAgent } = await import("../definitions");
const owner = { domainId: "domain", userId: "reader" };

beforeEach(() => mocks.agent.mockReset());

it("reads skills for agents on the agent pages and for system agents, which hold reserved skills as their own", async () => {
  for (const [row, systemAgent] of [
    [{ id: "custom", kind: "custom", application_id: "agents" }, false],
    [{ id: "builder", kind: "app-builder", application_id: "app-builder" }, true],
    [{ id: "diagnosis", kind: "ops-diagnosis", application_id: "operations" }, true],
  ] as const) {
    mocks.agent.mockResolvedValueOnce(row);
    await expect(readSkillTargetAgent(row.id, owner)).resolves.toEqual({ agent: row, systemAgent });
  }
});

it("still refuses an agent that belongs to another application and is not a system agent", async () => {
  mocks.agent.mockResolvedValueOnce({ id: "app-agent", kind: "custom", application_id: "some-app" });
  await expect(readSkillTargetAgent("app-agent", owner)).rejects.toMatchObject({ status: 404 });
});
