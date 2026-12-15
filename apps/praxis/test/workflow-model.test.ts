import { describe, expect, it } from "vitest";
import {
  WorkflowModelError,
  completionOutcome,
  compileLegacyWorkflowModel,
  evaluateCompletion,
  materializeWorkItems,
  productMultiplicity,
  transitionMatches,
  validateTask,
  validateWorkflowModel,
  type ActorRequirement,
  type TaskNode,
} from "../src/workflow-model.js";
import type { CapabilityDescription, WorkflowDefinition } from "../src/types.js";

const auto = async (_ref: string): Promise<{ approvalMode: CapabilityDescription["approvalMode"] }> => ({
  approvalMode: "auto",
});

const univLocalWorkflows: Record<string, WorkflowDefinition> = {
  title: {
    id: "title",
    version: 6,
    steps: [
      {
        stepNo: 1,
        name: "院系推荐",
        roleCode: "DEPT_LEADER",
        actionId: "11d32da5-1875-4b00-b161-7787b1e44f3e",
        actionType: "approve",
        actorPolicy: { mode: "none" },
        invocationMode: "manual",
      },
      {
        stepNo: 2,
        name: "学术委员会评审",
        roleCode: "ACADEMIC_COMMITTEE",
        actionId: "f12c7d27-019f-4739-ad4a-436100aa84f8",
        actionType: "approve",
        actorPolicy: { mode: "none" },
        invocationMode: "manual",
      },
      {
        stepNo: 3,
        name: "人事处聘任",
        roleCode: "HR_SPECIALIST",
        actionId: "8a016275-dd7e-433b-837e-4f9c587b2b75",
        actionType: "approve",
        actorPolicy: { mode: "none" },
        invocationMode: "manual",
      },
    ],
  },
  grade: {
    id: "grade",
    version: 10,
    steps: [
      {
        stepNo: 1,
        name: "院系推荐",
        roleCode: "DEPT_LEADER",
        actionId: "act_local_grade_apply_submit",
        actionType: "approve",
        actorPolicy: { mode: "none" },
        caseScoped: true,
      },
      {
        stepNo: 2,
        name: "学术委员会评审",
        roleCode: "ACADEMIC_COMMITTEE",
        actionId: "act_local_grade_apply_review",
        actionType: "approve",
        actorPolicy: {
          mode: "rule",
          metricViewId: "22222222-2222-4222-8222-222222222222",
          metricRevision: "4d266164153cf57f891f8fda85dadb30e0e77abee4210a984741f06c9d37ce3d",
          principalField: "rule_key",
          parameterBindings: { position_level: "$business.target_hj_dj" },
        },
        caseScoped: true,
      },
      {
        stepNo: 3,
        name: "人事处聘任",
        roleCode: "HR_SPECIALIST",
        actionId: "act_local_grade_apply_appoint",
        actionType: "approve",
        actorPolicy: { mode: "none" },
        caseScoped: true,
      },
    ],
  },
  appointment: {
    id: "appointment",
    version: 4,
    steps: [
      {
        stepNo: 1,
        name: "院系推荐",
        roleCode: "DEPT_LEADER",
        actionId: "act_local_mgn_recommend",
        actionType: "approve",
        actorPolicy: { mode: "none" },
      },
      {
        stepNo: 2,
        name: "校领导审议",
        roleCode: "UNIVERSITY_LEADER",
        actionId: "act_local_mgn_review",
        actionType: "approve",
        actorPolicy: {
          mode: "agent",
          agentId: "8af4abe0-6912-4aba-b6bd-c8cf437f714d",
          instruction: "从校领导候选人中选择最合适的一位",
        },
      },
      {
        stepNo: 3,
        name: "人事处任命",
        roleCode: "HR_SPECIALIST",
        actionId: "act_local_mgn_appoint",
        actionType: "approve",
        actorPolicy: { mode: "none" },
      },
    ],
  },
  resignation: {
    id: "resignation",
    version: 7,
    steps: [
      {
        stepNo: 1,
        name: "提交或重提离职申请",
        roleCode: "STAFF",
        actionId: "act_local_resign_resubmit_v4",
        actionType: "approve",
        actorPolicy: { mode: "none" },
      },
      {
        stepNo: 2,
        name: "院系负责人审批",
        roleCode: "DEPT_LEADER",
        actionId: "act_local_resign_dept_v4",
        actionType: "approve",
        actorPolicy: { mode: "none" },
      },
      {
        stepNo: 3,
        name: "人事处确认离职",
        roleCode: "HR_SPECIALIST",
        actionId: "act_local_resign_confirm",
        actionType: "approve",
        actorPolicy: { mode: "none" },
      },
    ],
  },
  talent: {
    id: "talent",
    version: 2,
    steps: [
      {
        stepNo: 1,
        name: "院系推荐",
        roleCode: "DEPT_LEADER",
        actionId: "act_local_talent_recommend",
        actionType: "execute",
      },
      {
        stepNo: 2,
        name: "学术委员会评审",
        roleCode: "ACADEMIC_COMMITTEE",
        actionId: "act_local_talent_review",
        actionType: "approve",
      },
      {
        stepNo: 3,
        name: "校领导认定",
        roleCode: "UNIVERSITY_LEADER",
        actionId: "act_local_talent_award",
        actionType: "execute",
      },
    ],
  },
};

describe("univ_local workflow semantics", () => {
  it("normalizes the title workflow into three ordered human pool tasks", async () => {
    const model = await compileLegacyWorkflowModel(univLocalWorkflows.title!, auto);

    expect(model.nodes).toHaveLength(3);
    expect(model.transitions.map((transition) => [transition.from, transition.to])).toEqual([
      ["s1", "s2"],
      ["s2", "s3"],
    ]);
    expect(model.nodes.map((node) => node.performer)).toEqual(["human", "human", "human"]);
    expect(model.nodes.map((node) => node.actor?.dispatch)).toEqual(["claim", "claim", "claim"]);
    expect(model.nodes[1]?.actor?.eligible).toEqual({
      kind: "role",
      roleCode: "ACADEMIC_COMMITTEE",
    });
  });

  it("normalizes the grade workflow's rule selector without treating the rule as an actor", async () => {
    const model = await compileLegacyWorkflowModel(univLocalWorkflows.grade!, auto);
    const review = model.nodes[1]!;

    expect(review.performer).toBe("human");
    expect(review.actor).toMatchObject({
      multiplicity: "single",
      dispatch: "assign",
      selector: {
        kind: "rule",
        metricViewId: "22222222-2222-4222-8222-222222222222",
        principalField: "rule_key",
      },
    });
    expect(review.executionIdentity).toBe("actor");
  });

  it("normalizes the appointment workflow's agent selector separately from execution", async () => {
    const model = await compileLegacyWorkflowModel(univLocalWorkflows.appointment!, auto);
    const review = model.nodes[1]!;

    expect(review.performer).toBe("human");
    expect(review.actor?.selector.kind).toBe("agent");
    expect(review.actor?.selector.agentId).toBe("8af4abe0-6912-4aba-b6bd-c8cf437f714d");
    expect(review.executionIdentity).toBe("actor");
  });

  it("keeps service steps automatic while approval steps wait for humans", async () => {
    const model = await compileLegacyWorkflowModel(univLocalWorkflows.talent!, auto);

    expect(model.nodes.map((node) => node.performer)).toEqual(["service", "human", "service"]);
    expect(model.nodes[0]?.executionIdentity).toBe("requester");
    expect(model.nodes[2]?.executionIdentity).toBe("requester");
    expect(model.nodes[1]?.actor?.dispatch).toBe("claim");
  });

  it("keeps a requestor-controlled resubmission workflow as independent human work", async () => {
    const model = await compileLegacyWorkflowModel(univLocalWorkflows.resignation!, auto);

    expect(model.nodes[0]?.actor?.eligible).toEqual({ kind: "role", roleCode: "STAFF" });
    expect(model.nodes[1]?.actor?.eligible).toEqual({ kind: "role", roleCode: "DEPT_LEADER" });
    expect(model.nodes[2]?.actor?.eligible).toEqual({
      kind: "role",
      roleCode: "HR_SPECIALIST",
    });
  });
});

describe("multiplicity and business combinations", () => {
  const human = (
    id: string,
    actor: ActorRequirement,
  ): TaskNode => ({
    kind: "task",
    id,
    name: id,
    capability: `action:${id}`,
    performer: "human",
    actor,
    invocationMode: "manual",
    executionIdentity: "actor",
    startPolicy: "onEnter",
    completionPolicy: "all",
    authorization: {},
    input: {},
  });

  it("distinguishes one, pool, all, perItem and perOutcome", () => {
    expect(productMultiplicity("one")).toEqual({
      expansion: { kind: "none" },
      multiplicity: "single",
      dispatch: "preset",
    });
    expect(productMultiplicity("pool")).toEqual({
      expansion: { kind: "none" },
      multiplicity: "single",
      dispatch: "claim",
    });
    expect(productMultiplicity("all")).toEqual({
      expansion: { kind: "actors" },
      multiplicity: "perUnit",
      dispatch: "assign",
    });
    expect(productMultiplicity("perItem")).toEqual({
      expansion: { kind: "items", source: "items" },
      multiplicity: "perUnit",
      dispatch: "assign",
    });
    expect(productMultiplicity("perOutcome")).toEqual({
      expansion: { kind: "outcomes", sourceNode: "", selection: "all" },
      multiplicity: "perUnit",
      dispatch: "assign",
    });
  });

  it("materializes one per actor for an all-staff acknowledgement", () => {
    const task = human("ack", {
      expansion: { kind: "actors" },
      multiplicity: "perUnit",
      eligible: { kind: "role", roleCode: "STAFF" },
      dispatch: "assign",
      selector: { kind: "none" },
      timing: "onEnter",
    });

    expect(materializeWorkItems(task, { actors: ["staff01", "staff02", "staff06"] })).toMatchObject([
      { key: "ack:staff01", actor: "staff01", state: "assigned" },
      { key: "ack:staff02", actor: "staff02", state: "assigned" },
      { key: "ack:staff06", actor: "staff06", state: "assigned" },
    ]);
  });

  it("materializes one per employee record and keeps item identity for HR review", () => {
    const task = human("employee-check", {
      expansion: { kind: "items", source: "items" },
      multiplicity: "perUnit",
      eligible: { kind: "itemOwner" },
      dispatch: "assign",
      selector: { kind: "none" },
      timing: "onEnter",
    });

    expect(materializeWorkItems(task, {
      items: [
        { id: "emp-01", owner: "staff01" },
        { id: "emp-02", owner: "staff02" },
      ],
    })).toMatchObject([
      { key: "employee-check:emp-01", actor: "staff01", itemKey: "emp-01" },
      { key: "employee-check:emp-02", actor: "staff02", itemKey: "emp-02" },
    ]);
  });

  it("materializes rework only for rejected outcomes", () => {
    const task = human("employee-rework", {
      expansion: { kind: "outcomes", sourceNode: "employee-check", selection: "rejected" },
      multiplicity: "perUnit",
      eligible: { kind: "outcomeOwner" },
      dispatch: "assign",
      selector: { kind: "none" },
      timing: "onEnter",
    });

    expect(materializeWorkItems(task, {
      outcomes: [
        { id: "reject-01", owner: "staff01" },
        { id: "reject-06", owner: "staff06" },
      ],
    })).toMatchObject([
      { key: "employee-rework:reject-01", actor: "staff01", outcomeKey: "reject-01" },
      { key: "employee-rework:reject-06", actor: "staff06", outcomeKey: "reject-06" },
    ]);
  });

  it("expands outcomes but assigns each card to a fixed HR role", () => {
    const task = human("hr-review", {
      expansion: { kind: "outcomes", sourceNode: "employee-check", selection: "all" },
      multiplicity: "perUnit",
      eligible: { kind: "role", roleCode: "HR_SPECIALIST" },
      dispatch: "assign",
      selector: { kind: "none" },
      timing: "onEnter",
    });

    expect(materializeWorkItems(task, {
      actors: ["hr01"],
      outcomes: [
        { id: "emp-01", owner: "staff01" },
        { id: "emp-02", owner: "staff02" },
      ],
    })).toMatchObject([
      { key: "hr-review:emp-01", actor: "hr01", outcomeKey: "emp-01" },
      { key: "hr-review:emp-02", actor: "hr01", outcomeKey: "emp-02" },
    ]);
  });

  it("keeps completion policy independent from multiplicity", () => {
    expect(evaluateCompletion("all", ["done", "done", "pending"])).toBe(false);
    expect(evaluateCompletion("any", ["pending", "done", "pending"])).toBe(true);
    expect(evaluateCompletion({ kind: "quorum", count: 2 }, ["done", "pending", "done"])).toBe(true);
    expect(evaluateCompletion({ kind: "percentage", percent: 80 }, ["done", "done", "done", "pending", "pending"])).toBe(false);
  });
});

describe("meaningless combinations are rejected", () => {
  it("rejects an actor requirement on a service task", () => {
    expect(() => validateTask({
      kind: "task",
      id: "service",
      name: "service",
      capability: "action:service",
      performer: "service",
      actor: {
        expansion: { kind: "none" },
        eligible: { kind: "role", roleCode: "STAFF" },
        multiplicity: "single",
        dispatch: "claim",
        selector: { kind: "none" },
        timing: "onClaim",
      },
      invocationMode: "manual",
      executionIdentity: "requester",
      startPolicy: "onEnter",
      completionPolicy: "singleImmediate",
      authorization: {},
      input: {},
    })).toThrow(WorkflowModelError);
  });

  it("rejects a rule selector on a pool claim", () => {
    expect(() => validateTask({
      kind: "task",
      id: "pool-rule",
      name: "pool-rule",
      capability: "action:pool",
      performer: "human",
      actor: {
        expansion: { kind: "none" },
        eligible: { kind: "role", roleCode: "DEPT_LEADER" },
        multiplicity: "single",
        dispatch: "claim",
        selector: { kind: "rule", metricViewId: "metric", metricRevision: "rev" },
        timing: "onClaim",
      },
      invocationMode: "manual",
      executionIdentity: "actor",
      startPolicy: "onEnter",
      completionPolicy: "all",
      authorization: {},
      input: {},
    })).toThrow(/requires dispatch=assign/);
  });

  it("rejects itemOwner eligibility without item expansion", () => {
    expect(() => validateTask({
      kind: "task",
      id: "item",
      name: "item",
      capability: "action:item",
      performer: "human",
      actor: {
        expansion: { kind: "none" },
        eligible: { kind: "itemOwner" },
        multiplicity: "single",
        dispatch: "assign",
        selector: { kind: "none" },
        timing: "onEnter",
      },
      invocationMode: "manual",
      executionIdentity: "actor",
      startPolicy: "onEnter",
      completionPolicy: "all",
      authorization: {},
      input: {},
    })).toThrow(/requires an items expansion/);
  });
});

describe("declarative transition guards", () => {
  const context = {
    outcome: "approved",
    output: [{ decision: "rework", amount: 1200, tags: ["risk", "manual"] }],
  };

  it("supports pointer equality, ordering, membership and existence", () => {
    expect(transitionMatches({
      path: "/output/0/decision", operator: "eq", value: "rework",
    }, context)).toBe(true);
    expect(transitionMatches({
      path: "/output/0/amount", operator: "gte", value: 1000,
    }, context)).toBe(true);
    expect(transitionMatches({
      path: "/output/0/tags", operator: "exists",
    }, context)).toBe(true);
    expect(transitionMatches({
      path: "/output/0/decision", operator: "in", value: ["approve", "rework"],
    }, context)).toBe(true);
  });

  it("does not coerce incompatible comparison types", () => {
    expect(transitionMatches({
      path: "/output/0/amount", operator: "gt", value: "1000",
    }, context)).toBe(false);
    expect(transitionMatches({
      path: "/missing/value", operator: "exists",
    }, context)).toBe(false);
  });
});

describe("work item timeouts", () => {
  const timedTask = (overrides: Partial<TaskNode> = {}): TaskNode => ({
    kind: "task",
    id: "offer",
    name: "Offer",
    capability: "action:offer",
    performer: "human",
    actor: {
      expansion: { kind: "none" },
      multiplicity: "single",
      eligible: { kind: "principal", id: "staff01" },
      dispatch: "preset",
      selector: { kind: "none" },
      timing: "onEnter",
    },
    invocationMode: "manual",
    executionIdentity: "actor",
    startPolicy: "onEnter",
    completionPolicy: "singleImmediate",
    authorization: {},
    input: {},
    timeout: { afterSeconds: 300 },
    ...overrides,
  });

  it("requires a human task with a positive, bounded timeout", () => {
    expect(() => validateTask(timedTask())).not.toThrow();
    expect(() => validateTask(timedTask({ performer: "service", actor: null })))
      .toThrow(/must be a human task/);
    expect(() => validateTask(timedTask({ timeout: { afterSeconds: 0 } })))
      .toThrow(/positive afterSeconds/);
    expect(() => validateTask(timedTask({ timeout: { afterSeconds: -1 } })))
      .toThrow(/positive afterSeconds/);
    expect(() => validateTask(timedTask({ timeout: { afterSeconds: 365 * 24 * 60 * 60 + 1 } })))
      .toThrow(/one-year timeout limit/);
  });

  it("requires an explicit timed_out transition", () => {
    const fallback = timedTask({
      id: "fallback",
      name: "Fallback",
      timeout: null,
    });
    const base = {
      schema: "ontomato.workflow.v2" as const,
      ref: "workflow:timed",
      version: 1,
      startNode: "offer",
      nodes: [timedTask(), fallback],
    };
    expect(() => validateWorkflowModel({ ...base, transitions: [] }))
      .toThrow(/requires a timed_out transition/);
    expect(() => validateWorkflowModel({
      ...base,
      transitions: [{
        from: "offer",
        to: "fallback",
        outcome: "timed_out",
        priority: 0,
        isDefault: false,
      }],
    })).not.toThrow();
  });

  it("reports timed_out while preserving successful any-of completion", () => {
    expect(completionOutcome(timedTask(), ["timed_out"])).toBe("timed_out");
    expect(completionOutcome(timedTask(), ["done", "timed_out"])).toBe("approved");
    expect(completionOutcome(timedTask({ completionPolicy: "all" }), ["done", "timed_out"]))
      .toBe("timed_out");
  });
});
