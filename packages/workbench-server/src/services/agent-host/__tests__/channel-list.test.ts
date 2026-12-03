import { beforeEach, expect, it, vi } from "vitest";
import { agentChannelService } from "../channel";
import { restoreAgentCaller } from "../caller";
import { assistantStore } from "../../assistant/store";
const assertManagement = vi.hoisted(() => vi.fn());
const allowedAgents = vi.hoisted(() => vi.fn(async (agents: unknown[]) => agents));
vi.mock("../../assistant/skills", () => ({ skillsDeclareCallback: async () => false }));
vi.mock("../caller", () => ({ restoreAgentCaller: vi.fn() }));
vi.mock("../../assistant/authorization", () => ({ allowedAgents }));
vi.mock("../../assistant/store", () => ({ assistantStore: { channelAgents: vi.fn() } }));
vi.mock("../../../identity/management", () => ({ assertManagement }));
const actor = { id: "11111111-1111-4111-8111-111111111111", domainId: "a" };
const diagnosisId = "22222222-2222-4222-8222-222222222222";
beforeEach(() => {
  vi.clearAllMocks();
  assertManagement.mockReset();
  allowedAgents.mockReset();
  allowedAgents.mockImplementation(async (agents: unknown[]) => agents);
  vi.mocked(restoreAgentCaller).mockResolvedValue({ owner: { userId: "user", domainId: "a" }, credentials: { apiKey: "initiating-key" }, expiresAt: 1000 });
  vi.mocked(assistantStore.channelAgents).mockResolvedValue([
    { id: actor.id, name: "Assistant", description: "Help", enabled: true, kind: "regular" } as Awaited<ReturnType<typeof assistantStore.channelAgents>>[number],
    { id: diagnosisId, name: "Operations diagnosis", description: "Inspect", enabled: true, kind: "ops-diagnosis" } as Awaited<ReturnType<typeof assistantStore.channelAgents>>[number],
  ]);
});
it("the workbench provider lists its own agents including ops-diagnosis without requiring a management grant", async () => {
  assertManagement.mockRejectedValue(new Error("Management denied"));
  const result = await agentChannelService.list({ providerId: "workbench", actor, language: "en" }, "a");
  expect(result.agents.map(agent => agent.ref)).toEqual([
    { providerId: "workbench", agentId: actor.id },
    { providerId: "workbench", agentId: diagnosisId },
  ]);
  expect(assertManagement).not.toHaveBeenCalled();
});
it("rejects the retired observe provider with 404 NOT_FOUND", async () => {
  await expect(agentChannelService.list({ providerId: "observe", actor, language: "en" }, "a"))
    .rejects.toMatchObject({ status: 404, code: "NOT_FOUND" });
});
it("uses the caller locale with the workbench's existing default label owner", async () => {
  vi.mocked(assistantStore.channelAgents).mockResolvedValue([
    { id: actor.id, kind: "regular", name: "Assistant", description: "Ask questions about your data", enabled: true } as Awaited<ReturnType<typeof assistantStore.channelAgents>>[number],
  ]);
  const result = await agentChannelService.list({ providerId: "workbench", actor, language: "zh-CN" }, "a");
  expect(result.agents[0]).toMatchObject({ name: "智能助手", description: "查询业务数据，解答你的问题" });
});

it("throws 403 AGENT_USE_DENIED with localized message when targeted workbench agent exists without USE permission", async () => {
  allowedAgents.mockResolvedValue([]);
  vi.mocked(assistantStore.channelAgents).mockResolvedValue([
    { id: actor.id, kind: "regular", name: "Assistant", description: "Ask questions about your data", enabled: true } as Awaited<ReturnType<typeof assistantStore.channelAgents>>[number],
  ]);
  await expect(agentChannelService.list({ providerId: "workbench", actor, language: "zh-CN", agentId: actor.id }, "a"))
    .rejects.toMatchObject({ status: 403, code: "AGENT_USE_DENIED", message: "当前账号没有智能助手的使用权，请联系管理员" });
  // Unknown agent stays 200 empty so runtime distinguishes AGENT_NOT_FOUND.
  await expect(agentChannelService.list({ providerId: "workbench", actor, language: "zh-CN", agentId: "missing-agent" }, "a"))
    .resolves.toEqual({ agents: [] });
});

it("skips USE checks for enabled agents in listedAgentIds while still hiding disabled agents", async () => {
  const disabledId = "33333333-3333-4333-8333-333333333333";
  allowedAgents.mockResolvedValue([]);
  vi.mocked(assistantStore.channelAgents).mockResolvedValue([
    { id: actor.id, kind: "regular", name: "Assistant", description: "Ask questions about your data", enabled: true } as Awaited<ReturnType<typeof assistantStore.channelAgents>>[number],
    { id: diagnosisId, kind: "ops-diagnosis", name: "Operations diagnosis", description: "Read evidence", enabled: true } as Awaited<ReturnType<typeof assistantStore.channelAgents>>[number],
    { id: disabledId, kind: "analysis", name: "Analyst", description: "Disabled", enabled: false } as Awaited<ReturnType<typeof assistantStore.channelAgents>>[number],
  ]);
  const result = await agentChannelService.list({
    providerId: "workbench", actor, language: "zh-CN", listedAgentIds: [actor.id, diagnosisId, disabledId],
  }, "a");
  expect(result.agents).toHaveLength(2);
  expect(result.agents[0]).toMatchObject({ ref: { providerId: "workbench", agentId: actor.id }, name: "智能助手" });
  expect(result.agents[1]).toMatchObject({ ref: { providerId: "workbench", agentId: diagnosisId } });
  expect(allowedAgents).not.toHaveBeenCalled();
});

it("rejects delegationGrant target-list on prepare when requestedBy is null", async () => {
  const runId = "44444444-4444-4444-8444-444444444444";
  await expect(agentChannelService.prepare({
    mode: "run",
    language: "zh-CN",
    agent: { providerId: "workbench", agentId: actor.id },
    sessionId: actor.id,
    runId,
    actor,
    inputId: runId,
    input: { role: "user", content: "Hello", timestamp: 1 },
    authority: { classNames: [], executionKind: "live" },
    requestedBy: null,
    root: { session: { providerId: "workbench", sessionId: actor.id }, runId },
    delegationGrant: "target-list",
  }, "a")).rejects.toMatchObject({ status: 400, code: "INVALID_REQUEST" });
});
