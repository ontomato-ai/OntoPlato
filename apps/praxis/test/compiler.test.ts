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
