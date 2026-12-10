import { beforeAll, describe, expect, it } from "vitest";
import { validateWorkflowModel, type WorkflowModel } from "../src/workflow-model.js";

process.env.ONTOMATO_DOMAIN_ID ??= "univ_local_test";
process.env.ONTOMATO_BASE_URL ??= "http://127.0.0.1:8080";

let fixtures: typeof import("../scripts/seed-local-business-workflows.js");
let taskWorkflow: WorkflowModel;
let riskWorkflow: WorkflowModel;

beforeAll(async () => {
  fixtures = await import("../scripts/seed-local-business-workflows.js");
  taskWorkflow = fixtures.taskOrderWorkflow();
  riskWorkflow = fixtures.riskRouteWorkflow();
});

describe("local business workflow fixtures", () => {
  it("publishes valid real-action task and risk workflows", () => {
    expect(() => validateWorkflowModel(taskWorkflow)).not.toThrow();
    expect(() => validateWorkflowModel(riskWorkflow)).not.toThrow();

    const actionIds = new Set(
      [...taskWorkflow.nodes, ...riskWorkflow.nodes]
        .map((node) => node.capability.replace(/^action:/, "")),
    );
    expect(actionIds).toEqual(new Set(Object.values(fixtures.ACTION_IDS)));
    expect([...actionIds].some((id) => id.includes("praxis_demo"))).toBe(false);
  });

  it("covers every declared actor role and executes services as the requester", () => {
    const taskNodes = taskWorkflow.nodes.filter((node) => node.performer === "human");
    expect(new Set(taskNodes.map((node) => node.authorization.roleCode))).toEqual(new Set([
      fixtures.PRAXIS_USERS.requester.role,
      fixtures.PRAXIS_USERS.owner.role,
      fixtures.PRAXIS_USERS.pm.role,
      fixtures.PRAXIS_USERS.requesterDept.role,
      fixtures.PRAXIS_USERS.ownerDept.role,
    ]));
    expect(new Set(riskWorkflow.nodes
      .filter((node) => node.performer === "human")
      .map((node) => node.authorization.roleCode))).toEqual(new Set([
      fixtures.PRAXIS_USERS.riskReviewer.role,
      fixtures.PRAXIS_USERS.riskManual.role,
    ]));
    expect([...taskWorkflow.nodes, ...riskWorkflow.nodes]
      .filter((node) => node.performer === "service")
      .every((node) => node.executionIdentity === "requester")).toBe(true);
  });

  it("declares fan-out, all/any joins and the declarative risk fallback", () => {
    expect(taskWorkflow.nodes.find((node) => node.id === "queue-task-order")?.joinPolicy).toBe("all");
    expect(taskWorkflow.nodes.find((node) => node.id === "clarify-estimate")?.joinPolicy).toBe("any");
    expect(taskWorkflow.nodes.find((node) => node.id === "execute-task-order")?.joinPolicy).toBe("any");
    expect(riskWorkflow.nodes.find((node) => node.id === "manual-review")?.joinPolicy).toBe("any");

    const riskEdges = riskWorkflow.transitions.filter((edge) => edge.from === "risk-route");
    expect(riskEdges).toEqual(expect.arrayContaining([
      expect.objectContaining({
        to: "auto-pass",
        guard: { path: "/output/0/risk", operator: "eq", value: "low" },
      }),
      expect.objectContaining({
        to: "manual-review",
        guard: { path: "/output/0/risk", operator: "eq", value: "high" },
      }),
      expect.objectContaining({ to: "manual-review", isDefault: true }),
    ]));
  });

  it("binds every workflow to fact-layer classes", () => {
    expect(new Set(Object.values(fixtures.BUSINESS_CLASSES))).toEqual(new Set([
      "praxis_task_order",
      "praxis_task_order_step",
      "praxis_risk_case",
    ]));
    expect(Object.keys(fixtures.BUSINESS_OBJECTS).length).toBeGreaterThanOrEqual(6);
  });
});
