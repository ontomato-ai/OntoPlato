import { configureI18n } from "../../../i18n";
import { en,enLocaleMeta } from "../../../i18n/locales/en";
import { beforeEach,expect,it,vi } from "vitest";
import { DIAGNOSIS_AGENT_ID } from "@ontomato/contracts/ops-diagnosis";
import { agentChannelService } from "../channel";
import { restoreAgentCaller } from "../caller";
import { assistantStore } from "../../assistant/store";
import { diagnosisService } from "../../ops-diagnosis/service";
const assertManagement = vi.hoisted(() => vi.fn());
const allowedAgents = vi.hoisted(() => vi.fn(async (agents: unknown[]) => agents));
vi.mock("../../assistant/skills",()=>({skillsDeclareCallback:async()=>false}));
vi.mock("../caller",() => ({ restoreAgentCaller: vi.fn() }));
vi.mock("../../assistant/authorization",() => ({ allowedAgents }));
vi.mock("../../assistant/store",() => ({ assistantStore: { channelAgents: vi.fn(), opsDiagnosis: vi.fn() } }));
vi.mock("../../ops-diagnosis/service",() => ({ diagnosisService: { agents: vi.fn() },createDiagnosis: vi.fn(),prepareDiagnosis: vi.fn() }));
vi.mock("../../../identity/management", () => ({ assertManagement }));
configureI18n({defaultLocale:"en",appTextLocale:"en",languageSwitchEnabled:true,packs:{
  en:{messages:en,...enLocaleMeta},
  "zh-CN":{messages:{...en,"assistant.default.regular.name":"智能助手","assistant.default.regular.description":"业务数据助手","agentChannel.useDenied":"当前账号没有{agent}的使用权，请联系管理员","panels.simplePages.diagnosisAgent":"运维诊断"},...enLocaleMeta},
}});
const actor = { id: "11111111-1111-4111-8111-111111111111",domainId: "a" };
beforeEach(() => {
  vi.clearAllMocks();
  assertManagement.mockReset();
  allowedAgents.mockReset();
  allowedAgents.mockImplementation(async (agents: unknown[]) => agents);
  vi.mocked(restoreAgentCaller).mockResolvedValue({ owner: { userId: "user",domainId: "a" },credentials: { apiKey: "initiating-key" },expiresAt: 1000 });
  vi.mocked(assistantStore.channelAgents).mockResolvedValue([{ id: actor.id,name: "Assistant",description: "Help",enabled: true,kind: "regular" } as Awaited<ReturnType<typeof assistantStore.channelAgents>>[number]]);
  vi.mocked(assistantStore.opsDiagnosis).mockResolvedValue(undefined);
  vi.mocked(diagnosisService.agents).mockResolvedValue({ agents: [{ id: actor.id,name: "Diagnosis",description: "Inspect",icon: null,enabled: true, applicationId: "agents" }] });
});
it("the workbench provider lists only its own agents",async () => {
  const result = await agentChannelService.list({ providerId: "workbench",actor,language:"en" },"a");
  expect(result.agents.map(agent => agent.ref.providerId)).toEqual(["workbench"]);
  expect(assertManagement).not.toHaveBeenCalled();
  expect(diagnosisService.agents).not.toHaveBeenCalled();
});
it("the diagnosis provider lists only its own agents",async () => {
  const result = await agentChannelService.list({ providerId: "observe",actor,language:"en" },"a");
  expect(result.agents.map(agent => agent.ref.providerId)).toEqual(["observe"]);
  expect(assistantStore.channelAgents).not.toHaveBeenCalled();
  expect(assertManagement).not.toHaveBeenCalled();
});
it("lists authorized diagnosis agents without a management grant",async () => {
  assertManagement.mockRejectedValue(new Error("Management denied"));
  const result = await agentChannelService.list({ providerId: "observe",actor,language:"en" },"a");
  expect(result.agents.map(agent => agent.ref.providerId)).toEqual(["observe"]);
  expect(diagnosisService.agents).toHaveBeenCalledOnce();
  expect(assertManagement).not.toHaveBeenCalled();
});

it("uses the caller locale with the workbench's existing default label owner",async()=>{
  vi.mocked(assistantStore.channelAgents).mockResolvedValue([{id:actor.id,kind:"regular",name:"Assistant",description:"Ask questions about your data",enabled:true} as Awaited<ReturnType<typeof assistantStore.channelAgents>>[number]]);
  const result=await agentChannelService.list({providerId:"workbench",actor,language:"zh-CN"},"a");
  expect(result.agents[0]).toMatchObject({name:"智能助手",description:"业务数据助手"});
});
it("passes the caller locale to the diagnosis provider's own labels",async()=>{
  await agentChannelService.list({providerId:"observe",actor,language:"zh-CN"},"a");
  expect(diagnosisService.agents).toHaveBeenCalledWith({userId:"user",domainId:"a"},{apiKey:"initiating-key",locale:"zh-CN"});
});

it("keeps the observe directory empty when the caller lacks the diagnosis grant", async () => {
  vi.mocked(diagnosisService.agents).mockResolvedValue({ agents: [] });
  await expect(agentChannelService.list({ providerId: "observe", actor, language: "en" }, "a"))
    .resolves.toEqual({ agents: [] });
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
  const disabledId = "22222222-2222-4222-8222-222222222222";
  allowedAgents.mockResolvedValue([]);
  vi.mocked(assistantStore.channelAgents).mockResolvedValue([
    { id: actor.id, kind: "regular", name: "Assistant", description: "Ask questions about your data", enabled: true } as Awaited<ReturnType<typeof assistantStore.channelAgents>>[number],
    { id: disabledId, kind: "analysis", name: "Analyst", description: "Disabled", enabled: false } as Awaited<ReturnType<typeof assistantStore.channelAgents>>[number],
  ]);
  const result = await agentChannelService.list({
    providerId: "workbench", actor, language: "zh-CN", listedAgentIds: [actor.id, disabledId],
  }, "a");
  expect(result.agents).toHaveLength(1);
  expect(result.agents[0]).toMatchObject({ ref: { providerId: "workbench", agentId: actor.id }, name: "智能助手" });
  expect(allowedAgents).not.toHaveBeenCalled();

  vi.mocked(assistantStore.opsDiagnosis).mockResolvedValue({
    id: actor.id, kind: "ops-diagnosis", name: "Operations diagnosis", description: "Read evidence", enabled: true,
  } as Awaited<ReturnType<typeof assistantStore.opsDiagnosis>>);
  const observe = await agentChannelService.list({
    providerId: "observe", actor, language: "zh-CN", listedAgentIds: [DIAGNOSIS_AGENT_ID],
  }, "a");
  expect(observe.agents).toHaveLength(1);
  expect(observe.agents[0]?.ref).toEqual({ providerId: "observe", agentId: DIAGNOSIS_AGENT_ID });
  expect(diagnosisService.agents).not.toHaveBeenCalled();
});

it("rejects delegationGrant target-list on prepare when requestedBy is null", async () => {
  const runId = "33333333-3333-4333-8333-333333333333";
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
