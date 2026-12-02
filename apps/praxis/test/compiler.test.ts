import { describe, expect, it } from "vitest";
import { compileWorkflow, deriveDecider } from "../src/compiler.js";
import type { CapabilityDescription, WorkflowDefinition } from "../src/types.js";

const describeCapability = (modes: Record<string, CapabilityDescription["approvalMode"]>) => ({
  async describe(ref: string): Promise<CapabilityDescription> {
    return { ref, approvalMode: modes[ref] ?? "auto", deterministic: true };
  },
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

describe("compileWorkflow", () => {
  const workflow: WorkflowDefinition = {
    id: "wf-test",
    version: 3,
    steps: [
      { stepNo: 1, actionId: "a1", actionType: "execute", roleCode: "RND" },
      { stepNo: 2, actionId: "a2", actionType: "approve", roleCode: "DEPT_LEADER" },
      { stepNo: 3, actionId: "a3", actionType: "execute", roleCode: "IT_OPS" },
    ],
  };

  it("derives deciders, dependencies and a stable hash", async () => {
    const template = await compileWorkflow(workflow, describeCapability({ "action:a2": "human" }));
    expect(template.ref).toBe("workflow:wf-test");
    expect(template.steps.map((step) => step.decider)).toEqual(["fixed", "human", "fixed"]);
    expect(template.steps.map((step) => step.dependsOn)).toEqual([[], ["s1"], ["s2"]]);
    expect(template.steps[1]?.assignee).toBe("role:DEPT_LEADER");
    expect(template.hash).toMatch(/^sha256:[0-9a-f]{64}$/);

    const again = await compileWorkflow(workflow, describeCapability({ "action:a2": "human" }));
    expect(again.hash).toBe(template.hash);
  });

  it("changes the hash when a gate changes", async () => {
    // a3 is an execute step: its decider follows the Action's approvalMode. a2 is an approve
    // step and is human regardless, so it cannot demonstrate a gate change.
    const auto = await compileWorkflow(workflow, describeCapability({ "action:a3": "auto" }));
    const human = await compileWorkflow(workflow, describeCapability({ "action:a3": "human" }));
    expect(auto.hash).not.toBe(human.hash);
  });

  it("binds the schema reference into the template", async () => {
    const template = await compileWorkflow(workflow, describeCapability({}), { schemaRef: "schema:7" });
    expect(template.schemaRef).toBe("schema:7");
  });

  it("rejects an empty workflow", async () => {
    await expect(
      compileWorkflow({ id: "wf-empty", steps: [] }, describeCapability({})),
    ).rejects.toThrow(/no steps/);
  });

  it("compiles actor policy and preserves the reserved automatic invocation mode", async () => {
    const template = await compileWorkflow(
      {
        id: "wf-policy",
        steps: [
          {
            stepNo: 1,
            actionId: "a1",
            actionType: "approve",
            roleCode: "DEPT_LEADER",
            invocationMode: "automatic",
            actorPolicy: {
              mode: "rule",
              metricViewId: "metric-1",
              metricRevision: "rev-1",
              principalField: "next_actor",
              parameterBindings: { department: "$business.main_dept" },
              valueMap: { A003: "dean01" },
              executionPrincipalId: "univadmin",
            },
          },
        ],
      },
      describeCapability({}),
    );
    expect(template.steps[0]).toMatchObject({
      invocationMode: "automatic",
      actorPolicy: {
        mode: "rule",
        metricViewId: "metric-1",
        metricRevision: "rev-1",
        principalField: "next_actor",
        parameterBindings: { department: "$business.main_dept" },
        valueMap: { A003: "dean01" },
        executionPrincipalId: "univadmin",
      },
    });
  });

  it("rejects an incomplete rule policy", async () => {
    await expect(
      compileWorkflow(
        {
          id: "wf-invalid-rule",
          steps: [
            {
              stepNo: 1,
              actionId: "a1",
              actionType: "approve",
              roleCode: "DEPT_LEADER",
              actorPolicy: { mode: "rule", metricViewId: "metric-1" },
            },
          ],
        },
        describeCapability({}),
      ),
    ).rejects.toThrow(/metricRevision/);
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
