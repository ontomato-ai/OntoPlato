import { beforeEach, expect, it, vi } from "vitest";
import { TAXIS_PROJECT_AGENT_ID } from "@ontomato/contracts/product-governance";
import { apiPost } from "@ontomato/platform-core/utils/api";
import { askAgent, interpret, isProjectAgent, localReply, type Turn } from "../conversation";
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

it("keeps project cancellation as termination and never turns closing language into a normal close", async () => {
  expect(interpret("这个项目取消了，你关闭吧")).toEqual({
    command: "TerminateProject",
    reason: "项目取消",
  });
  const pending = { command: "TerminateProject" as const, reason: "项目取消" };
  expect(interpret("关闭该项目需要的前置条件都关闭，最后关闭项目", pending)).toEqual(pending);
  expect(interpret("先暂停项目，原因：盘点资源")).toEqual({
    command: "PauseProject",
    reason: "盘点资源",
  });
  expect(interpret("接着做")).toEqual({ command: "ResumeProject" });
  expect(interpret("交付完了，办结项")).toEqual({ command: "CloseProject" });
  expect(interpret("取消刚才的建议")).toBeUndefined();

  const active = { ...project, status: "active" };
  const ambiguous = await localReply(
    active,
    "关闭该项目需要的前置条件都关闭，最后关闭项目",
    [],
    "owner-id",
    signal,
  );
  expect(ambiguous.suggestion).toBeUndefined();
  expect(ambiguous.response).toContain("终止项目");
  const abandoned = await localReply(active, "取消刚才的建议", [], "owner-id", signal);
  expect(abandoned.suggestion).toBeUndefined();
  expect(abandoned.response).toContain("业务状态没有变化");
});

it("keeps explicit lifecycle phrases deterministic and preserves model lifecycle intent for freer wording", async () => {
  const direct = await ask("这个项目取消了，你关闭吧", [], ["TerminateProject"]);
  expect(direct).toEqual({
    response: "请核对下方建议。打开表单后可以修改，确认后才会生效。",
    suggestion: { command: "TerminateProject", reason: "项目取消" },
  });
  expect(post).not.toHaveBeenCalled();

  const messages = platform(
    { intent: "TerminateProject", read: ["progress"] },
    { reply: "核对影响后确认终止", suggestion: { command: "TerminateProject", reason: "试点取消" } },
  );
  const reply = await ask("这项业务不继续了，帮我关掉", [], ["TerminateProject"]);
  expect(reply).toEqual({
    response: "请核对下方建议。打开表单后可以修改，确认后才会生效。",
    suggestion: { command: "TerminateProject", reason: "试点取消" },
  });
  expect(messages[1].available).toEqual(["TerminateProject"]);
  expect(messages[0].instruction).toContain("TerminateProject");

  post.mockReset();
  platform({ intent: "TerminateProject", read: [] }, {});
  const refused = await ask("这个项目取消了，你关闭吧", [], ["CloseProject"]);
  expect(refused.suggestion).toBeUndefined();
  expect(refused.response).toContain("无法办理");
});
