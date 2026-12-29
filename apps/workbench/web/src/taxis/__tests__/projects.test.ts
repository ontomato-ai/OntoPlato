import { beforeEach, describe, expect, it, vi } from "vitest";
import { apiPost } from "@ontomato/platform-core/utils/api";
import { commandSender, payloadFor, rows, workGraph } from "../projects";

vi.mock("@ontomato/platform-core/utils/api", () => ({ apiPost: vi.fn() }));
vi.mock("@ontomato/platform-core/i18n", () => ({ currentWorkbenchLocale: () => "en" }));
const post = vi.mocked(apiPost);
const signal = new AbortController().signal;
const project = { id: "p", rev: 2 };
beforeEach(() => {
  post.mockReset();
});

describe("Taxis built-in project view", () => {
  it("scopes work and edges by plan before paging, and goals by project", async () => {
    post.mockResolvedValue({ data: [{ answer: [] }] });
    await rows("work", "", signal);
    expect(post).not.toHaveBeenCalled();
    for (const [key, field, value] of [
      ["work", "plan_version_id", "v"],
      ["edges", "plan_version_id", "v"],
      ["goals", "project_id", "p"],
    ]) {
      await rows(key, value, signal);
      const [path, body, options] = post.mock.calls.at(-1)!;
      expect(path).toBe("/ontology/query/execute-dsl");
      expect(body.dsl.answer.steps[0].graph.patterns[0].objects[0].conditions.properties).toEqual({
        field,
        operator: "=",
        value,
      });
      expect(options.signal).toBe(signal);
    }
  });
  it("reads beyond the first page and rejects incomplete or redacted identifiers", async () => {
    const page = Array.from({ length: 200 }, (_, i) => ({ id: String(i) }));
    post
      .mockResolvedValueOnce({ data: [{ answer: page }] })
      .mockResolvedValueOnce({ data: [{ answer: [{ id: "200" }] }] });
    expect(await rows("projects", "", signal)).toHaveLength(201);
    expect(post.mock.calls[1][1].dsl.answer.steps[0].output.limit.offset).toBe(200);
    post.mockResolvedValueOnce({ data: [{ answer: [{ title: "hidden" }] }] });
    await expect(rows("projects", "", signal)).rejects.toThrow("Incomplete");
  });
  it("scopes operation reviews to their project without exposing executor payloads", async () => {
    post.mockResolvedValue({ data: [{ answer: [] }] });
    await rows("effects", "p", signal);
    const step = post.mock.calls[0][1].dsl.answer.steps[0];
    expect(step.graph.patterns[0].objects[0]).toMatchObject({
      class: "taxis_effect_review_v1",
      conditions: { properties: { field: "project_id", operator: "=", value: "p" } },
    });
    const fields = step.output.fields.map(({ field }: { field: string }) => field);
    expect(fields).toEqual(expect.arrayContaining(["effect_key", "title", "owner_id", "review_due_at"]));
    expect(fields).not.toContain("external_ref");
    expect(fields).not.toContain("context");
  });
  it("can still read the original fields when a label reference is restricted", async () => {
    post
      .mockRejectedValueOnce(Object.assign(new Error("field denied"), { status: 403 }))
      .mockResolvedValueOnce({ data: [{ answer: [{ id: "a", status: "in_progress" }] }] });
    expect(await rows("assignments", "p", signal)).toHaveLength(1);
    const steps = post.mock.calls.map(([, body]) => body.dsl.answer.steps[0]);
    expect(steps[1].graph).toEqual(steps[0].graph);
    expect(steps[1].output.fields.map((f: { field: string }) => f.field)).not.toContain("work_id");
  });
  it.each([false, true])("keeps goal criteria visible when review reason access is %s", async (canReadReason) => {
    const goal = { id: "g", criterion: "evidence", evidence_key: "signature", follow_up_at: "2027-01-01T12:00:00Z" };
    post.mockImplementation(async (_path, { dsl }) => {
      const { graph, output } = dsl.answer.steps[0];
      expect(graph.patterns[0].objects[0]).toMatchObject({
        class: "taxis_goal_control_v1",
        conditions: { properties: { field: "project_id", operator: "=", value: "p" } },
      });
      const fields = output.fields.map(({ field }: { field: string }) => field);
      if (fields.includes("review_reason") && !canReadReason) {
        throw Object.assign(new Error("field denied"), { status: 403, code: "FIELD_FORBIDDEN" });
      }
      const values = { ...goal, review_reason: "Awaiting legal review" };
      const row = Object.fromEntries(Object.entries(values).filter(([key]) => fields.includes(key)));
      return { data: [{ answer: [row] }] };
    });
    const [row] = await rows("control", "p", signal);
    expect(row).toMatchObject(goal);
    expect(row.review_reason).toBe(canReadReason ? "Awaiting legal review" : undefined);
  });
  it("reuses the command id only when retrying the same unconfirmed write", async () => {
    const send = commandSender();
    post.mockRejectedValueOnce(new Error("timeout")).mockImplementation(async (_path, { param }) => ({
      data: { result: JSON.stringify({ answer: { projectId: "p", commandId: param.command_id } }) },
    }));
    await expect(send("", "EvaluateGoal", {}, project)).rejects.toThrow("permission");
    await expect(send("action", "EvaluateGoal", {}, project)).rejects.toThrow("timeout");
    await expect(send("action", "EvaluateGoal", {}, project)).resolves.toBe("p");
    await send("action", "EvaluateGoal", {}, project);
    const [first, retry, next] = post.mock.calls.map(([, body]) => body.param);
    expect(first).toMatchObject({ project_id: "p", expected_revision: "2" });
    expect(retry).toEqual(first);
    expect(next.command_id).not.toBe(first.command_id);
  });
  it("separates evidence from retry authorization and keeps ordinary issue resolution compatible", () => {
    const resolution = { issueId: "i", resolution: "Checked the provider's audit log" };
    expect(payloadFor("ResolveIssue", resolution)).toEqual(resolution);
    const verified = { ...resolution, outcome: "not_occurred", evidenceRef: " log-7 " };
    expect(payloadFor("ResolveIssue", verified)).toEqual({
      ...resolution,
      effect: { outcome: "not_occurred", evidenceRef: "log-7" },
    });
    expect(() => payloadFor("ResolveIssue", { ...verified, evidenceRef: "  " })).toThrow();
    expect(() => payloadFor("ResolveIssue", { ...verified, outcome: "unknown" })).toThrow();
    const retry = { executionId: "run-7", reason: "Expired request", confirmedNoEffect: true };
    expect(payloadFor("RetryExecution", retry)).toEqual(retry);
    expect(() => payloadFor("RetryExecution", { ...retry, confirmedNoEffect: false })).toThrow();
  });
  it("binds the project goal and parses nested plan and member inputs", () => {
    expect(payloadFor("CreateProject", { projectKey: "demo", title: "A", objective: "Ship", evidenceKey: "" })).toEqual(
      { projectKey: "demo", title: "A", goal: { objective: "Ship" } },
    );
    expect(payloadFor("SavePlanDraft", { "plan:json": '{"tasks":[]}' })).toEqual({ plan: { tasks: [] } });
    expect(payloadFor("SetMemberProfile", { "skills:list": "a，b", "capacity:number": "2" })).toEqual({
      skills: ["a", "b"],
      capacity: 2,
    });
  });
  it("requires a criterion and discards hidden fields when switching goal types", () => {
    const form = {
      projectKey: "crm",
      title: "Renew",
      objective: "Sign",
      kind: "deadline",
      criterion: "evidence",
      evidenceKey: "signature",
      latePolicy: "strict",
      dueAt: "2027-01-01T00:00:00+08:00",
      targetQuantity: "9",
      unit: "pcs",
    };
    expect(() => payloadFor("CreateProject", { ...form, criterion: "" })).toThrow("required");
    expect(() => payloadFor("CreateProject", { ...form, evidenceKey: "" })).toThrow("required");
    expect(payloadFor("CreateProject", form)).toEqual({
      projectKey: "crm",
      title: "Renew",
      goal: {
        objective: "Sign",
        kind: "deadline",
        criterion: "evidence",
        evidenceKey: "signature",
        latePolicy: "strict",
        dueAt: form.dueAt,
      },
    });
    expect(
      payloadFor("ReviseGoal", { ...form, kind: "continuous", criterion: "combined", reason: "Quarterly" }),
    ).toEqual({
      goal: { objective: "Sign", kind: "continuous", criterion: "combined", targetQuantity: "9", unit: "pcs" },
      reason: "Quarterly",
    });
    expect(payloadFor("CreateProject", { ...form, kind: "delivery", criterion: "delivery" })).toEqual({
      projectKey: "crm",
      title: "Renew",
      goal: { objective: "Sign", kind: "delivery", criterion: "delivery" },
    });
    expect(payloadFor("EvaluateGoal", { periodKey: " Q1 " })).toEqual({ periodKey: "Q1" });
    expect(payloadFor("EvaluateGoal", { periodKey: "" })).toEqual({});
  });
  it("lays out joins and cyclic drafts without pulling in absent work", () => {
    const work = ["a", "b", "c", "d", "e"].map((id) => ({ id, title: id }));
    const links = [
      ["a", "c"],
      ["b", "c"],
      ["d", "e"],
      ["e", "d"],
      ["f", "a"],
    ].map(([from, to]) => ({ id: from + to, producer_plan_work_id: from, consumer_plan_work_id: to }));
    const { nodes, edges } = workGraph(work, links);
    expect(edges).toHaveLength(4);
    expect(nodes[2].x).toBeGreaterThan(nodes[1].x);
    expect(nodes[3].x).toBe(nodes[4].x);
    expect(nodes[3].y).not.toBe(nodes[4].y);
  });
});
