import { beforeEach, expect, it, vi } from "vitest";
import { apiPost } from "@ontomato/platform-core/utils/api";
import { choices, planByName, presentation, selectReference, translated } from "../presentation";
import { payloadFor, resolveMembers, type Records } from "../projects";

let locale = "zh-CN";
vi.mock("@ontomato/platform-core/i18n", () => ({ currentWorkbenchLocale: () => locale }));
vi.mock("@ontomato/platform-core/utils/api", () => ({ apiPost: vi.fn() }));
const names = new Map([
  ["aa", "Alex"],
  ["bb", "Bo"],
]);
const data: Records = {
  members: [
    { id: "m1", actor_id: "aa", role: "worker" },
    { id: "m2", actor_id: "bb", role: "reviewer" },
  ],
  history: [
    { id: "n1", work_id: "w", work_key: "A", title: "Earlier scope", plan_no: 1 },
    { id: "n2", work_id: "w", work_key: "A", title: "New scope", plan_no: 2 },
  ],
  assignments: [{ id: "a", actor_id: "aa", work_id: "w", origin_plan_work_id: "n1", status: "in_progress", round: 3 }],
  deliveries: [{ id: "d", assignment_id: "a", revision_no: 2, submitted_by: "aa" }],
  reviews: [{ id: "d", title: "Earlier scope", reviewer: "bb", submitted_by: "aa", revision_no: 2 }],
  plans: [{ id: "p", plan_no: 2, status: "proposed", content_digest: "digest" }],
  messages: [{ id: "q", sender: "aa", recipient: "bb", body: "hello", pending: 1 }],
  goals: [{ id: "g", objective: "Reduce cost" }],
};
const show = presentation(data, [{ id: "project", title: "Pilot" }], names);
beforeEach(() => {
  locale = "zh-CN";
  vi.clearAllMocks();
});

it("resolves only referenced member identities and never displays an unresolved id", async () => {
  const post = vi.mocked(apiPost);
  post.mockResolvedValueOnce({ options: [{ id: "aa", name: "Alex", kind: "member" }] });
  const signal = new AbortController().signal;
  const members = await resolveMembers({ members: data.members, assignments: data.assignments }, signal);
  expect(post).toHaveBeenCalledWith("/platform/identity/principals", { kind: "member", ids: ["aa", "bb"] }, { signal });
  const view = presentation(data, [], members);
  expect(view.cell(data.assignments[0], "actor_id")).toBe("Alex");
  expect(view.person("bb")).toBe("成员不可用");
  expect(show.cell({ id: "x", kind: "reassign", verdict: "bb" }, "verdict")).toBe("Bo");
});

it("filters periods by the current goal, clears incompatible criteria and translates review codes", () => {
  const records = {
    goals: [{ id: "new", kind: "periodic", active: 1 }],
    periods: [
      { id: "one", goal_id: "old", period_key: "Q4" },
      { id: "two", goal_id: "new", period_key: "Q1" },
    ],
  };
  expect(choices("EvaluateGoal", records, show).periodKey.map((p) => p.value)).toEqual(["Q1"]);
  const form = { kind: "deadline", criterion: "quantity" };
  selectReference(form, "kind", "continuous", records);
  expect(form.criterion).toBe("");
  expect(translated("review_condition", "wait")).toBe("等待复查");
  expect(translated("criterion", "combined")).toBe("业务证据与数量均达标");
  expect(translated("late_policy", "strict")).toBe("逾期视为未达");
  expect(show.cell({ id: "c", review_actor: "aa" }, "review_actor")).toBe("Alex");
});

it("uses the historical assignment when a later plan renames work", () => {
  expect(show.cell(data.assignments[0], "task")).toBe("A · Earlier scope");
  expect(show.cell({ id: "x", subject_id: "d" }, "subject_id")).toBe("A · Earlier scope · 版本 2");
  expect(show.cell({ id: "x", subject_id: "p" }, "subject_id")).toBe("计划 2");
  expect(show.cell({ id: "x", goal_id: "g" }, "goal_id")).toBe("Reduce cost");
  expect(show.cell({ id: "x", project_id: "project" }, "project_id")).toBe("Pilot");
  expect(show.cell({ id: "x", kind: "withdraw", subject_id: "hidden" }, "subject_id")).not.toContain("hidden");
});

it("translates wire values in the current locale and preserves custom content", () => {
  expect(show.cell(data.members[0], "role")).toBe("执行人");
  expect(show.cell(data.messages[0], "pending")).toBe("待回复");
  expect(translated("status", "in_progress")).toBe("进行中");
  expect(translated("verdict", "unknown")).toBe("待核实");
  expect(translated("topic", "question")).toBe("提问");
  expect(translated("kind", "deadline")).toBe("限期型");
  expect(translated("status", "future_code")).toBe("其他");
  expect(show.cell({ id: "x", body: "worker" }, "body")).toBe("worker");
  for (const lang of ["zh-TW", "en", "fr", "it", "ar", "de", "ja"]) {
    locale = lang;
    expect(translated("status", "in_progress")).not.toBe("in_progress");
    expect(translated("role", "worker")).not.toBe("worker");
  }
  locale = "en";
  expect(show.cell(data.members[0], "role")).toBe("Worker");
  expect(translated("verdict", "unknown")).toBe("Unverified");
  expect(data.members[0].role).toBe("worker");
});

it("keeps exact action identities, versions, rounds and enum codes behind selectors", () => {
  const worker = choices("SubmitDeliverable", data, show, "aa");
  expect(worker.assignmentId.map((o) => o.value)).toEqual(["a"]);
  expect(choices("SubmitDeliverable", data, show, "bb").assignmentId).toEqual([]);
  expect(worker.role.find((o) => o.label === "执行人")?.value).toBe("worker");
  expect(worker.verdict.find((o) => o.label === "已达成")?.value).toBe("satisfied");
  expect(worker.messageId).toEqual([]);
  expect(worker.revisionId).toEqual([]);
  const reviewer = choices("AcceptWork", data, show, "bb");
  expect(reviewer.messageId[0].value).toBe("q");
  expect(reviewer.revisionId[0].value).toBe("d");
  const form = {};
  selectReference(form, "assignmentId", "a", data);
  expect(payloadFor("StartWork", form)).toEqual({ assignmentId: "a", round: 3 });
  const plan = {};
  selectReference(plan, "planId", "p", data);
  expect(plan).toEqual({ planId: "p", contentDigest: "digest" });
});

it("resolves explicit names only in plan actor fields and rejects ambiguous names", () => {
  const source = JSON.stringify({ tasks: [{ title: "@Alex", assignee: "@Alex", reviewer: "bb" }] });
  expect(JSON.parse(planByName(source, names, data.members)).tasks[0]).toEqual({
    title: "@Alex",
    assignee: "aa",
    reviewer: "bb",
  });
  expect(() =>
    planByName(
      source,
      new Map([
        ["aa", "Alex"],
        ["bb", "Alex"],
      ]),
      data.members,
    ),
  ).toThrow("不唯一");
  expect(() => planByName(source, names, [])).toThrow("不存在");
});
