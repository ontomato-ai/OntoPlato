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
  it("passes the step executor to the provider, never the service account", async () => {
    const seen: Array<{ ref: string; as: string }> = [];
    let finished = false;
    const engine = new (await import("../src/engine.js")).Engine(
      {
        refreshReadiness: async () => 0,
        getRun: async () => ({
          id: "r1",
          templateVersion: 1,
          templateRef: "workflow:w1",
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
        rejectStep: async () => {},
        failRun: async () => {},
      } as never,
      {
        execute: async (ref: string, _input: unknown, as: string) => {
          seen.push({ ref, as });
          return null;
        },
      } as never,
    );
    await engine.tick("r1");
    expect(seen).toEqual([{ ref: "action:a1", as: "rnd1" }]);
  });
});
