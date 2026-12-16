import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ channelAgents: vi.fn() }));

vi.mock("../store", () => ({ assistantStore: { channelAgents: mocks.channelAgents } }));
vi.mock("../../../infrastructure/agent-runtime/client", () => ({
  RuntimeClient: class {
    async modelOptions() {
      return { models: [], defaultModel: null };
    }
  },
}));
vi.mock("../../skills/registry-manager", () => ({
  skillRegistryManager: { forDomain: vi.fn(async () => ({ getSkillByRef: () => undefined })) },
}));
vi.mock("../skills", () => ({
  effectiveAssistantSkills: () => [],
  hasDeclaredSkillCallback: () => false,
  hasReportSkill: () => false,
}));

import { listAssistantAgentsInRange } from "../agents";

const owner = { domainId: "domain-a", userId: "user-a" };
const ids = {
  platform: "11111111-1111-4111-8111-111111111111",
  builder: "22222222-2222-4222-8222-222222222222",
  denied: "33333333-3333-4333-8333-333333333333",
  disabled: "44444444-4444-4444-8444-444444444444",
  system: "55555555-5555-4555-8555-555555555555",
  foreign: "66666666-6666-4666-8666-666666666666",
};
const credentials = { token: "tok", locale: "en" };
const agent = (id: string, applicationId: string | null, overrides: Record<string, unknown> = {}) => ({
  id,
  domain_id: "domain-a",
  owner_id: "author",
  kind: "custom",
  name: id,
  description: "",
  icon: null,
  enabled: true,
  application_id: applicationId,
  model_selection: { modelId: null },
  skills: [],
  ...overrides,
});

describe("agent range reads", () => {
  beforeEach(() => {
    mocks.channelAgents.mockResolvedValue([
      agent(ids.platform, "agents"),
      agent(ids.builder, "app-builder"),
      agent(ids.denied, "app-builder"),
      agent(ids.disabled, "app-builder", { enabled: false }),
      agent(ids.system, null),
      agent(ids.foreign, "app-builder", { domain_id: "domain-b" }),
    ]);
  });

  it("lists app agents in the existing usage range only when all applications are requested", async () => {
    const range = {
      all: false,
      authorId: null,
      objectIds: [ids.platform, ids.builder, ids.disabled, ids.system, ids.foreign],
    };

    const platform = await listAssistantAgentsInRange(owner, credentials, range);
    expect(platform.agents.map(item => item.id)).toEqual([ids.platform]);

    const all = await listAssistantAgentsInRange(owner, credentials, range, undefined, { allApplications: true });
    expect(all.agents.map(item => item.id)).toEqual([ids.platform, ids.builder, ids.system]);
  });
});
