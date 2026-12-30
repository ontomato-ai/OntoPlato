import { flushPromises, mount } from "@vue/test-utils";
import { beforeEach, it, expect, vi } from "vitest";
import { apiPost } from "@ontomato/platform-core/utils/api";
import DeliveryFields from "../DeliveryFields.vue";
import RecordDetail from "../RecordDetail.vue";
import { presentation } from "../presentation";
import { projectActions, nextStep } from "../guidance";
import { interpret, askAgent } from "../conversation";
import { predecessors, prerequisiteInputs } from "../execution";
import { commandSender, returnedAssignments } from "../projects";

vi.mock("@ontomato/platform-core/utils/api", () => ({ apiPost: vi.fn() }));
vi.mock("@ontomato/platform-core/i18n", () => ({ currentWorkbenchLocale: () => "zh-CN" }));
const api = vi.mocked(apiPost);
const project = { id: "case", rev: 4, title: "Store", status: "active", owner_id: "owner" };
const assignment = { id: "work", round: 2, actor_id: "worker", status: "in_progress" };
const names = new Map([
  ["worker", "Alex"],
  ["reviewer", "Pat"],
]);
const display = presentation({}, [project], names);
const row = {
  id: "second",
  assignment_id: "work",
  item_key: "report",
  revision_no: 2,
  content: "Revised",
  reviewer: "reviewer",
};
beforeEach(() => {
  api.mockReset();
});

it("loads only the current round, keeps edits separate by item and shows upstream and rework feedback", async () => {
  api.mockResolvedValue({
    title: "Task",
    criteria: "Count",
    revision: 4,
    inputs: [{ slot: "proof", content: "Validated input", revision_no: 2 }],
    outputs: [{ item: "report", revision: 1, previous: "Base report", rework: "Include dates" }, { item: "summary" }],
  });
  const view = mount(DeliveryFields, { props: { project, assignment, checked: false } });
  await flushPromises();
  expect(api).toHaveBeenCalledWith(
    "/taxis/executors",
    { purpose: "delivery", projectId: "case", assignmentId: "work", round: 2 },
    expect.objectContaining({ signal: expect.anything() }),
  );
  expect(view.text()).toContain("Validated input");
  expect(view.text()).toContain("Include dates");
  expect(view.get("textarea").element.value).toBe("Base report");
  await view.get("textarea").setValue("New dates");
  const picker = view.getComponent({ name: "ElSelect" });
  picker.vm.$emit("change", "summary");
  await flushPromises();
  expect(view.get("textarea").element.value).toBe("");
  picker.vm.$emit("change", "report");
  await flushPromises();
  expect(view.emitted("edit")?.at(-1)).toEqual(["report", "New dates"]);
  view.unmount();
});
it("rejects stale delivery data without replacing the user's text", async () => {
  api.mockResolvedValue({ revision: 5, outputs: [{ item: "result", previous: "Old" }] });
  const view = mount(DeliveryFields, { props: { project, assignment, checked: false } });
  await flushPromises();
  expect(view.emitted("edit")).toBeUndefined();
  expect(view.text()).not.toContain("Old");
  view.unmount();
});
it("uses governed review text, and separately authorizes only the preceding version of the same assignment and item", async () => {
  const records = {
    deliveries: [
      { ...row, id: "other", assignment_id: "previous", revision_no: 1 },
      { ...row, id: "first", revision_no: 1 },
    ],
  };
  api.mockResolvedValueOnce({ ...row, title: "Task", content: "Raw", submitted_by: "worker" }).mockResolvedValueOnce({
    id: "first",
    content: "Original",
    reason: "Missing dates",
    verdict: "rework",
    revision_no: 1,
  });
  const view = mount(RecordDetail, {
    props: { kind: "review", projectId: project.id, row, records, display, accepting: true },
  });
  await flushPromises();
  expect(api.mock.calls.map(([, request]) => request)).toEqual([
    { projectId: "case", id: "second", kind: "review" },
    { projectId: "case", id: "first", kind: "delivery" },
  ]);
  expect(view.text()).toContain("Revised");
  expect(view.text()).not.toContain("Raw");
  expect(view.text()).toContain("Missing dates");
  expect(view.text()).toContain("Original");
  expect(view.emitted("ready")?.at(-1)?.[0]).toMatchObject({ id: "second" });
  api.mockRejectedValueOnce(new Error("403"));
  await view.setProps({ row: { ...row, id: "denied" } });
  await flushPromises();
  expect(view.text()).not.toContain("Revised");
  expect(view.emitted("ready")?.at(-1)).toEqual([undefined]);
  view.unmount();
});
it("requires manual verification of an external artifact and prevents blind approval", async () => {
  const external = { ...row, revision_no: 1, content: null, digest: "checksum" };
  api.mockResolvedValueOnce({ ...external, content_ref: "asset-27" });
  const view = mount(RecordDetail, {
    props: { kind: "review", projectId: project.id, row: external, records: {}, display, accepting: true },
  });
  await flushPromises();
  expect(view.text()).toContain("asset-27");
  expect(view.emitted("ready")?.at(-1)).toEqual([undefined]);
  await view.get("input").setValue(true);
  expect(view.emitted("ready")?.at(-1)?.[0]).toMatchObject({ id: "second" });
  api.mockResolvedValueOnce({ id: "hidden" });
  await view.setProps({ row: { ...external, id: "hidden" } });
  await flushPromises();
  expect(view.emitted("ready")?.at(-1)).toEqual([undefined]);
  await view.setProps({ accepting: false });
  expect(view.emitted("ready")?.at(-1)?.[0]).toMatchObject({ id: "hidden" });
  view.unmount();
});
it("labels only outputs whose latest revision was returned, regardless of row order", () => {
  const records = {
    deliveries: [row, { ...row, id: "first", revision_no: 1 }],
    decisions: [{ id: "feedback", kind: "acceptance", subject_id: "first", verdict: "rework" }],
  };
  expect(returnedAssignments(records).size).toBe(0);
  records.deliveries.push({ ...row, id: "extra", item_key: "other" });
  records.decisions.push({ id: "change", kind: "acceptance", subject_id: "extra", verdict: "rework" });
  expect(returnedAssignments(records).has("work")).toBe(true);
});
it("matches domain actions with project duties, including mixed roles", () => {
  const actions = {
    StartWork: "start",
    SubmitDeliverable: "submit",
    AcceptWork: "review",
    SavePlanDraft: "edit",
    RecordObservation: "record",
    CloseProject: "close",
  };
  expect(projectActions(actions, false, ["observer"])).toEqual({});
  expect(projectActions(actions, false, ["worker", "reviewer"])).toEqual({
    StartWork: "start",
    SubmitDeliverable: "submit",
    AcceptWork: "review",
  });
  expect(projectActions(actions, false, ["coordinator"])).toEqual({ RecordObservation: "record" });
  expect(projectActions(actions, false, ["pm"])).not.toHaveProperty("CloseProject");
  expect(nextStep(project, "goals", { assignments: [assignment] }, actions, "worker")).toMatchObject({
    section: "tasks",
  });
  expect(nextStep(project, "goals", { reviews: [row] }, actions, "reviewer")).toMatchObject({ section: "review" });
  expect(
    nextStep(
      project,
      "goals",
      { issues: [{ id: "i", status: "open", owner_id: "coord" }] },
      { ResolveIssue: "resolve" },
      "coord",
    ),
  ).toMatchObject({ section: "coordination" });
});
it("keeps a multi-part criterion on follow-up and never converts a negation into an approval", () => {
  const hint = interpret("把用电核查交给小陈，由小林验收，验收标准：交付清单，注明口径。");
  expect(interpret("责任人改为小周", hint)).toEqual({
    command: "SavePlanDraft",
    title: "用电核查",
    assignee: "小周",
    reviewer: "小林",
    criteria: "交付清单，注明口径。",
  });
  expect(interpret("先不要批准计划")).toBeUndefined();
  expect(interpret("不要验收通过")).toBeUndefined();
});
it("treats model output as a suggestion and keeps action execution behind the confirmed form", async () => {
  api.mockResolvedValueOnce({ taskId: "id" }).mockResolvedValueOnce({
    taskId: "id",
    status: "completed",
    settled: true,
    content: JSON.stringify({ reply: "Draft", suggestion: { command: "RevokeRole", actor: "bad" } }),
  });
  const reply = await askAgent(
    { ref: { providerId: "one", agentId: "bot" }, name: "Bot" },
    project,
    "Plan",
    [],
    ["SavePlanDraft"],
    new AbortController().signal,
  );
  expect(reply).toEqual({ response: "Draft" });
  expect(api.mock.calls.map(([path]) => path)).toEqual([
    "/platform/agent-channel/commands",
    "/platform/agent-channel/commands",
  ]);
  api.mockResolvedValueOnce({ data: { result: JSON.stringify({ answer: { commandId: "turn", projectId: "case" } }) } });
  await commandSender()("approve", "ApprovePlan", { planId: "plan", contentDigest: "digest" }, project, "turn");
  expect(api.mock.calls.at(-1)?.[1].param.command_id).toBe("turn");
});
it("excludes indirect cycles while retaining custom mappings and evidence slots", () => {
  const task = (key: string) => ({ key, title: key, assignee: "worker", reviewer: "reviewer" });
  const first = task("one");
  const second = { ...task("two"), inputs: [{ slot: "value", from: "one", item: "value" }] };
  const third = { ...task("three"), inputs: [{ slot: "two", from: "two" }] };
  const fourth = { ...task("four"), inputs: [{ slot: "two", evidenceKey: "proof" }] };
  const tasks = [first, second, third, fourth];
  expect(predecessors(tasks, first)).toEqual([fourth]);
  expect(prerequisiteInputs(tasks, second, ["one"])).toEqual(second.inputs);
  expect(prerequisiteInputs(tasks, fourth, ["two"])).toMatchObject([
    { slot: "two", evidenceKey: "proof" },
    { slot: "two-1", from: "two" },
  ]);
});
