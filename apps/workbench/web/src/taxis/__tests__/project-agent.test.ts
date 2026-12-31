import { beforeEach, expect, it, vi } from "vitest";
import { TAXIS_PROJECT_AGENT_ID } from "@ontomato/contracts/product-governance";
import { apiPost } from "@ontomato/platform-core/utils/api";
import { askAgent, isProjectAgent, type Turn } from "../conversation";
import { discoverResources } from "../execution";
import { validateAssignment } from "../project-tools";

vi.mock("@ontomato/platform-core/utils/api", () => ({ apiPost: vi.fn() }));
vi.mock("@ontomato/platform-core/i18n", () => ({ currentWorkbenchLocale: () => "zh-CN" }));
const post = vi.mocked(apiPost);
const agent = { ref: { providerId: "workbench", agentId: TAXIS_PROJECT_AGENT_ID }, name: "Renamed" };
const project = { id: "current-project", title: "Energy", rev: 2, status: "planning", owner_id: "owner-id" };
const signal = new AbortController().signal;
const members = [
  { id: "1", actor_id: "owner-id", role: "owner" },
  { id: "2", actor_id: "worker-id", role: "worker" },
];
const names = new Map([["owner-id", "Pat"], ["worker-id", "Alex"]]);
const suggestion = {
  command: "SavePlanDraft" as const,
  assignee: "Alex",
  reviewer: "@me",
  title: "本月用电分析",
  criteria: "分时段、用途、部门对比",
};
const prompt = "需要让Alex写一份本月用电分析报告，分时段、用途、部门对比。我是验收人。";
const ask = (input: string, turns: Turn[] = [], available = ["SavePlanDraft"]) =>
  askAgent(agent, project, input, turns, available, signal, "owner-id");

beforeEach(() => {
  post.mockReset();
});

function platform(selection: object, answer: object) {
  const messages: Record<string, unknown>[] = [];
  const results = [selection, answer];
  post.mockImplementation(async (path, body, options) => {
    if (path === "/platform/agent-channel/commands") {
      expect(options.headers["X-Ontomato-Execution-Context"]).toBe("preview");
      if (body.op === "start") {
        expect(body.agent).toEqual(agent.ref);
        messages.push(JSON.parse(body.message));
        return { taskId: "run" };
      }
      expect(body.op).toBe("read");
      return { taskId: "run", status: "completed", settled: true, content: JSON.stringify(results.shift()) };
    }
    if (path === "/platform/identity/principals")
      return { options: [...names].map(([id, name]) => ({ id, name, kind: "member" })) };
    if (path === "/taxis/executors") return { resources: [] };
    if (path === "/ontology/query/execute-dsl") {
      const target = body.dsl.answer.steps[0].graph.patterns[0].objects[0];
      const rows = target.class === "taxis_member_profile_v1" ? members : [];
      return { data: [{ answer: rows }] };
    }
    throw Error("Unexpected request");
  });
  return messages;
}

it("uses the stable workbench reference, even after a rename, and excludes it from execution resources", async () => {
  const other = { ...agent, ref: { ...agent.ref, agentId: "another" } };
  expect(isProjectAgent(agent)).toBe(true);
  expect(isProjectAgent(other)).toBe(false);
  post.mockResolvedValue({ agents: [agent, other] });
  expect(await discoverResources({ adapter: "native", builtin: true, protocol: "ontoplato" })).toEqual([other]);
});

it("checks project-scoped team and resources before offering the editable draft, never an action", async () => {
  const messages = platform({ intent: "SavePlanDraft", read: ["team"], projectId: "other" },
    { intent: "SavePlanDraft", read: ["team"], suggestion });
  const reply = await ask(prompt);
  expect(reply.suggestion).toEqual({ ...suggestion, reviewer: "我" });
  expect(reply.response).toContain("获批后才会派发");
  expect(reply.response).toContain("未查到");
  expect(JSON.stringify(messages[1])).not.toMatch(/worker-id|owner-id|current-project/);
  expect(messages[1].observations).toMatchObject({ team: { total: 2 }, execution: { total: 0 } });
  for (const [path, body] of post.mock.calls) {
    expect(path).not.toBe("/action/execute");
    if (path === "/ontology/query/execute-dsl")
      expect(body.dsl.answer.steps[0].graph.patterns[0].objects[0].conditions.properties.value).toBe(project.id);
    if (path === "/taxis/executors") expect(body.projectId).toBe(project.id);
  }
});

it("keeps progress questions read-only even when the final answer adds an unsolicited proposal", async () => {
  const messages = platform({ intent: "query", read: ["progress"] },
    { reply: "草稿尚未派发", suggestion: { command: "ProposePlan" } });
  const turn = { id: "t", position: 1, prompt, response: "草稿", suggestion, revision: 1, confirmed: true };
  expect(await ask("他收到工作了吗？", [turn], ["ProposePlan"])).toEqual({ response: "草稿尚未派发" });
  expect(messages[1].available).toEqual([]);
  expect(JSON.stringify(messages[1].history)).not.toContain("pending");
});

it("passes the editable proposal on a follow-up but refuses a role without the requested command", async () => {
  const messages = platform({ intent: "SavePlanDraft", read: ["team"] }, { reply: "draft", suggestion });
  const turn = { id: "t", position: 1, prompt, response: "草稿", suggestion, revision: 2 };
  const result = await ask("改成上个月", [turn], []);
  expect(result.suggestion).toBeUndefined();
  expect(messages[0].history).toMatchObject([{ pending: suggestion }]);
  expect(post).toHaveBeenCalledTimes(2);
});

it("rejects arbitrary read names and prevents ambiguous, missing or self-reviewed assignments", async () => {
  platform({ intent: "query", read: ["__proto__"] }, {});
  await expect(ask("progress")).rejects.toThrow();
  expect(post).toHaveBeenCalledTimes(2);
  const context = { observations: {}, names, members };
  expect(validateAssignment(suggestion, "owner-id", { observations: {} }).suggestion).toBeUndefined();
  const duplicate = new Map(names).set("other-id", "Alex");
  expect(validateAssignment(suggestion, "owner-id", { ...context, names: duplicate }).suggestion).toBeUndefined();
  expect(validateAssignment({ ...suggestion, assignee: "@me" }, "owner-id", context).response).toContain("独立验收人");
});

it.each([
  "项目取消了吗？",
  "我们先不要取消项目",
  "不要这个项目停下来",
  "取消项目经理的授权",
  "如果终止项目，会有什么影响？",
  "取消刚才的建议",
  "先不要批准计划",
  "不要验收通过",
  "Close the project window",
  "Don't terminate the project",
  "暂停项目需要谁批准？",
  "关闭该项目需要的前置条件都关闭，最后关闭项目",
])("routes the full utterance to the project agent and keeps query results read-only: %s", async (input) => {
  const messages = platform(
    { intent: "query", read: [] },
    { reply: "只读答复", suggestion: { command: "TerminateProject" } },
  );
  const result = await ask(input, [], ["TerminateProject", "ApprovePlan", "AcceptWork", "PauseProject"]);
  expect(result).toEqual({ response: "只读答复" });
  expect(messages[0]).toMatchObject({ stage: "select", prompt: input });
  expect(messages[1]).toMatchObject({ stage: "answer", available: [], prompt: input });
  expect(post.mock.calls.every(([path]) => path === "/platform/agent-channel/commands")).toBe(true);
});

it("distinguishes continuing, questioning and discarding the same pending proposal", async () => {
  const pending = { command: "TerminateProject" as const, reason: "试点取消" };
  const turn = { id: "t", position: 1, revision: 2, prompt: "这个项目取消了，你关闭吧", response: "核对影响", suggestion: pending };
  const query = platform({ intent: "query", read: [] }, { reply: "项目仍在进行。" });
  const result = await ask("可以先告诉我项目进度吗？", [turn], ["TerminateProject"]);
  expect(result).toEqual({ response: "项目仍在进行。" });
  expect(query[0].history).toMatchObject([{ pending }]);

  const followUp = platform({ intent: "TerminateProject", read: [] }, { reply: "核对影响", suggestion: pending });
  const reply = await ask("关闭该项目需要的前置条件都关闭，最后关闭项目", [turn], ["TerminateProject"]);
  expect(reply.suggestion).toEqual(pending);
  expect(followUp[1].available).toEqual(["TerminateProject"]);

  const discard = platform({ intent: "dismiss", read: [] }, {});
  expect(await ask("撤掉刚才那个建议", [turn], ["TerminateProject"])).toEqual({
    response: "已放弃未确认的建议，业务状态没有变化。",
  });
  expect(discard).toHaveLength(1);
});

it.each([
  ["这个项目取消了，你关闭吧", "TerminateProject", "项目取消"],
  ["先暂停项目，原因：盘点资源", "PauseProject", "盘点资源"],
  ["接着做", "ResumeProject", undefined],
  ["交付完了，办结项", "CloseProject", undefined],
] as const)("previews only the authorized action returned by both agent stages: %s", async (input, command, reason) => {
  const proposal = { command, reason };
  const messages = platform({ intent: command, read: [] }, { reply: "请核对", suggestion: proposal });
  const active = { ...project, status: command === "ResumeProject" ? "paused" : "active" };
  const result = await askAgent(agent, active, input, [], [command], signal, "owner-id");
  expect(result.suggestion).toEqual(proposal);
  expect(messages[0]).toMatchObject({ stage: "select", prompt: input, available: [command] });
  expect(messages[1]).toMatchObject({ stage: "answer", available: [command] });
  expect(post.mock.calls.some(([path]) => path === "/action/execute")).toBe(false);
});

it("shows clarifications without guessing a command or inventing a reason", async () => {
  platform({ intent: "TerminateProject", read: [] }, { reply: "要终止哪个项目？" });
  expect(await ask("项目取消", [], ["TerminateProject"])).toEqual({ response: "要终止哪个项目？" });
  platform({ intent: "PauseProject", read: [] }, { reply: "请核对", suggestion: { command: "PauseProject" } });
  expect((await ask("暂停项目", [], ["PauseProject"])).suggestion?.reason).toBeUndefined();
});

it("rejects unauthorized or conflicting lifecycle suggestions and never falls back to text on failure", async () => {
  const input = "这个项目取消了，你关闭吧";
  platform({ intent: "TerminateProject", read: [] }, {});
  expect((await ask(input, [], ["CloseProject"])).suggestion).toBeUndefined();
  expect(post).toHaveBeenCalledTimes(2);

  platform({ intent: "TerminateProject", read: [] }, { reply: "错误建议", suggestion: { command: "CloseProject" } });
  await expect(ask(input, [], ["TerminateProject", "CloseProject"])).rejects.toThrow();
  post.mockRejectedValueOnce(new Error("offline"));
  await expect(ask(input, [], ["TerminateProject"])).rejects.toThrow("offline");
});

it("keeps the full criteria in a pending assignment when changing the assignee", async () => {
  const original = { ...suggestion, assignee: "Sam", criteria: "交付清单，注明口径。" };
  const turn = { id: "t", position: 1, prompt, response: "草稿", suggestion: original, revision: 2 };
  const messages = platform(
    { intent: "SavePlanDraft", read: [] },
    { reply: "草稿", suggestion: { ...original, assignee: "Alex" } },
  );
  const result = await ask("责任人改为 Alex", [turn]);
  expect(messages[0].history).toMatchObject([{ pending: original }]);
  expect(result.suggestion).toMatchObject({ title: original.title, assignee: "Alex", criteria: original.criteria });
});
