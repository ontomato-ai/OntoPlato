import { describe, expect, it } from "vitest";
import { compileWorkflow, deriveDecider } from "../src/compiler.js";
import type { ActorRequirement, TaskNode, WorkflowModel } from "../src/workflow-model.js";
import type { CapabilityDescription, WorkflowDefinition } from "../src/types.js";

const describeCapability = (modes: Record<string, CapabilityDescription["approvalMode"]>) => ({
  async describe(ref: string): Promise<CapabilityDescription> {
    return { ref, approvalMode: modes[ref] ?? "auto", deterministic: true };
  },
});

const actor = (overrides: Partial<ActorRequirement> = {}): ActorRequirement => ({
  expansion: { kind: "none" },
  multiplicity: "single",
  eligible: { kind: "role", roleCode: "DEPT_LEADER" },
  dispatch: "claim",
  selector: { kind: "none" },
  timing: "onClaim",
  ...overrides,
});

const task = (
  id: string,
  performer: TaskNode["performer"],
  capability: string,
  overrides: Partial<TaskNode> = {},
): TaskNode => ({
  kind: "task",
  id,
  name: id,
  capability,
  performer,
  actor: performer === "human" ? actor() : null,
  invocationMode: "manual",
  executionIdentity: performer === "human" ? "actor" : "requester",
  startPolicy: "onEnter",
  completionPolicy: "singleImmediate",
  authorization: {},
  input: {},
  ...overrides,
});

const model = (nodes: TaskNode[]): WorkflowModel => ({
  schema: "ontomato.workflow.v2",
  ref: "workflow:wf-test",
  version: 3,
  nodes,
  transitions: nodes.slice(1).map((node, index) => ({
    from: nodes[index]!.id,
    to: node.id,
    outcome: "completed" as const,
    priority: 0,
    isDefault: true,
  })),
  startNode: nodes[0]!.id,
});

const workflow = (definition: WorkflowModel): WorkflowDefinition => ({
  id: "wf-test",
  version: 3,
  definition,
});

describe("deriveDecider", () => {
  it("keeps an approve step human even when the step claims fixed", () => {
    expect(deriveDecider("fixed", "approve", "auto")).toBe("human");
  });

  it("does not loosen a human action gate", () => {
    expect(deriveDecider("fixed", "execute", "human")).toBe("human");
    expect(deriveDecider(undefined, "execute", "twoKeys")).toBe("human");
  });

  it("derives fixed for an ordinary action", () => {
    expect(deriveDecider(undefined, "execute", "auto")).toBe("fixed");
  });

  it("only an explicit model declaration creates a model step", () => {
    expect(deriveDecider("model", "execute", "auto")).toBe("model");
    expect(deriveDecider(undefined, "execute", undefined)).toBe("fixed");
  });
});

describe("compileWorkflow v2", () => {
  const source = model([
    task("s1", "service", "action:a1"),
    task("s2", "human", "action:a2", {
      actor: actor({
        dispatch: "claim",
        eligible: { kind: "role", roleCode: "DEPT_LEADER" },
      }),
    }),
    task("s3", "service", "action:a3"),
  ]);

  it("derives the current engine steps from the canonical graph", async () => {
    const template = await compileWorkflow(workflow(source), describeCapability({}));
    expect(template.ref).toBe("workflow:wf-test");
    expect(template.steps.map((step) => step.decider)).toEqual(["fixed", "human", "fixed"]);
    expect(template.steps.map((step) => step.dependsOn)).toEqual([[], ["s1"], ["s2"]]);
    expect(template.steps[1]?.assignee).toBe("role:DEPT_LEADER");
    expect(template.model?.nodes.map((node) => node.id)).toEqual(["s1", "s2", "s3"]);
    expect(template.model?.nodes.map((node) => node.performer)).toEqual([
      "service",
      "human",
      "service",
    ]);
    expect(template.hash).toMatch(/^sha256:[0-9a-f]{64}$/);
  });

  it("compiles timer waits without describing them as actions", async () => {
    const timer = model([
      task("wait", "service", "wait:timer", {
        wait: { durationSeconds: 1 },
      }),
      task("after", "human", "action:a2"),
    ]);
    const provider = {
      async describe(ref: string): Promise<CapabilityDescription> {
        if (ref === "wait:timer") throw new Error("timer must not be described as an action");
        return { ref, approvalMode: "auto", deterministic: true };
      },
    };

    const template = await compileWorkflow(workflow(timer), provider);
    expect(template.steps.map((step) => step.capability)).toEqual(["wait:timer", "action:a2"]);
  });

  it("rejects legacy definitions that have not been migrated", async () => {
    await expect(
      compileWorkflow(
        {
          id: "legacy",
          steps: [{ stepNo: 1, actionId: "a1", actionType: "approve", roleCode: "RND" }],
        },
        describeCapability({}),
      ),
    ).rejects.toThrow(/run the workflow migration/);
  });

  it("does not let a service task loosen an Action approval gate", async () => {
    await expect(
      compileWorkflow(workflow(source), describeCapability({ "action:a1": "human" })),
    ).rejects.toThrow(/cannot loosen Action action:a1 gate human/);
  });

  it("changes the hash when the canonical graph changes", async () => {
    const changed = model([
      task("s1", "service", "action:a1"),
      task("s2", "human", "action:a2", {
        actor: actor({ eligible: { kind: "role", roleCode: "HR_SPECIALIST" } }),
      }),
    ]);
    const first = await compileWorkflow(workflow(source), describeCapability({}));
    const second = await compileWorkflow(workflow(changed), describeCapability({}));
    expect(first.hash).not.toBe(second.hash);
  });

  it("binds the schema reference into the template", async () => {
    const template = await compileWorkflow(workflow(source), describeCapability({}), {
      schemaRef: "schema:7",
    });
    expect(template.schemaRef).toBe("schema:7");
  });

  it("compiles a per-unit actor expansion for the WorkItem runtime", async () => {
    const source = model([
      task("s1", "human", "action:a1", {
        actor: actor({
          expansion: { kind: "actors" },
          multiplicity: "perUnit",
          dispatch: "assign",
        }),
      }),
    ]);
    const template = await compileWorkflow(workflow(source), describeCapability({}));
    expect(template.model?.nodes[0]?.actor).toMatchObject({
      expansion: { kind: "actors" },
      multiplicity: "perUnit",
    });
    expect(template.steps[0]?.assignee).toBe("role:DEPT_LEADER");
  });

  it("compiles rule and agent selectors into the current actorPolicy shape", async () => {
    const rule = model([
      task("s1", "human", "action:a1", {
        actor: actor({
          dispatch: "assign",
          selector: {
            kind: "rule",
            metricViewId: "metric-1",
            metricRevision: "rev-1",
            principalField: "next_actor",
          },
        }),
      }),
    ]);
    const agent = model([
      task("s1", "human", "action:a1", {
        actor: actor({
          dispatch: "assign",
          selector: { kind: "agent", agentId: "agent-1", instruction: "choose" },
        }),
      }),
    ]);
    const ruleTemplate = await compileWorkflow(workflow(rule), describeCapability({}));
    expect(ruleTemplate.steps[0]?.actorPolicy).toMatchObject({
      mode: "rule",
      metricViewId: "metric-1",
      metricRevision: "rev-1",
      principalField: "next_actor",
    });
    const agentTemplate = await compileWorkflow(workflow(agent), describeCapability({}));
    expect(agentTemplate.steps[0]?.actorPolicy).toMatchObject({
      mode: "agent",
      agentId: "agent-1",
      instruction: "choose",
    });
  });
});

describe("executor identity", () => {
  it("passes the step executor and matching caller credential to the provider", async () => {
    const seen: Array<{ ref: string; as: string; cred: unknown }> = [];
    let finished = false;
    const engine = new (await import("../src/engine.js")).Engine(
      {
        refreshReadiness: async () => 0,
        getRun: async () => ({
          id: "r1",
          templateVersion: 1,
          templateRef: "workflow:w1",
          requester: "rnd1",
          status: "running",
          error: null,
          actsOn: [{ targetClass: "leave_request", targetId: "lr-1" }],
          steps: [
            {
              id: "s1",
              stepRef: "s1",
              decider: "fixed",
              status: finished ? "done" : "ready",
              capabilityRef: "action:a1",
              executor: "rnd1",
              input: {},
              decision: null,
            },
          ],
        }),
        claimStep: async () => true,
        getCase: async () => null,
        updateCaseStep: async () => {},
        finishStep: async () => {
          finished = true;
        },
        failStep: async () => {},
        setRunStatus: async () => {},
        waitStep: async () => {},
        waitFixedStep: async () => {},
        rejectStep: async () => {},
        failRun: async () => {},
      } as never,
      {
        execute: async (ref: string, _input: unknown, as: string, _exec: unknown, cred: unknown) => {
          seen.push({ ref, as, cred });
          return null;
        },
      } as never,
    );
    await engine.tick("r1", {
      principal: "rnd1",
      credential: { kind: "token", value: "tk-rnd1" },
    });
    expect(seen).toEqual([
      { ref: "action:a1", as: "rnd1", cred: { kind: "token", value: "tk-rnd1" } },
    ]);
  });

  it("pauses a fixed step after another user's approval and resumes when the requester ticks", async () => {
    const executed: Array<{ ref: string; as: string; token: string }> = [];
    const steps: Array<Record<string, unknown>> = [
      {
        id: "step-2",
        stepRef: "s2",
        decider: "human",
        status: "ready",
        capabilityRef: "action:a2",
        assignee: "role:LEADER",
        assignedTo: "bob",
        input: {},
        decision: { verdict: "approve", decider: "bob", comment: "ok" },
      },
      {
        id: "step-3",
        stepRef: "s3",
        decider: "fixed",
        status: "blocked",
        capabilityRef: "action:a3",
        executor: "requester",
        assignee: null,
        assignedTo: null,
        input: {},
        decision: null,
      },
    ];
    let runStatus = "running";
    const events: Array<{ kind: string; payload: unknown }> = [];
    const ledger = {
      refreshReadiness: async () => {
        if (steps[0]!.status === "done" && steps[1]!.status === "blocked") {
          steps[1]!.status = "ready";
          return 1;
        }
        return 0;
      },
      getRun: async () => ({
        id: "r1",
        templateVersion: 1,
        templateRef: "workflow:w1",
        requester: "alice",
        status: runStatus,
        error: null,
        actsOn: [{ targetClass: "leave_request", targetId: "lr-1" }],
        steps: steps.map((s) => ({ ...s })),
        events: [...events],
      }),
      claimStep: async (stepId: string) => {
        const target = steps.find((s) => s.id === stepId)!;
        if (target.status === "ready" || (target.decider === "fixed" && target.status === "waiting")) {
          target.status = "running";
          return true;
        }
        return false;
      },
      getCase: async () => null,
      updateCaseStep: async () => {},
      finishStep: async (stepId: string) => {
        steps.find((s) => s.id === stepId)!.status = "done";
      },
      waitFixedStep: async (stepId: string, actor: string) => {
        const target = steps.find((s) => s.id === stepId)!;
        target.status = "waiting";
        target.assignedTo = actor;
        events.push({ kind: "step.waiting", payload: { actor, reason: "awaiting_actor_credential" } });
      },
      failStep: async (stepId: string, error: string) => {
        const target = steps.find((s) => s.id === stepId)!;
        target.status = "failed";
        target.error = error;
      },
      setRunStatus: async (_runId: string, next: string) => {
        runStatus = next;
      },
      waitStep: async () => {},
      rejectStep: async () => {},
      failRun: async () => {},
    };
    const engine = new (await import("../src/engine.js")).Engine(
      ledger as never,
      {
        execute: async (
          ref: string,
          _input: unknown,
          as: string,
          _exec: unknown,
          cred?: { value: string },
        ) => {
          executed.push({ ref, as, token: cred?.value ?? "" });
          return null;
        },
      } as never,
    );

    // Bob approves s2: s2 runs as bob, s3 pauses waiting for alice (never fails or borrows bob's token).
    const afterApproval = await engine.tick("r1", {
      principal: "bob",
      credential: { kind: "token", value: "tk-bob" },
    });
    expect(afterApproval.status).toBe("waiting");
    expect(afterApproval.steps[0]?.status).toBe("done");
    expect(afterApproval.steps[1]).toMatchObject({
      stepRef: "s3",
      decider: "fixed",
      status: "waiting",
      assignedTo: "alice",
    });
    expect(executed).toEqual([{ ref: "action:a2", as: "bob", token: "tk-bob" }]);

    // Alice returns and ticks with her own credential: s3 runs as alice and completes the run.
    const afterResume = await engine.tick("r1", {
      principal: "alice",
      credential: { kind: "token", value: "tk-alice" },
    });
    expect(afterResume.status).toBe("completed");
    expect(afterResume.steps[1]?.status).toBe("done");
    expect(executed).toEqual([
      { ref: "action:a2", as: "bob", token: "tk-bob" },
      { ref: "action:a3", as: "alice", token: "tk-alice" },
    ]);
  });
});
