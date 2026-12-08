import { beforeAll, describe, expect, it } from "vitest";
import type { WorkflowModel } from "../src/workflow-model.js";

process.env.ONTOMATO_DOMAIN_ID ??= "univ_local_test";
process.env.ONTOMATO_BASE_URL ??= "http://127.0.0.1:8080";
process.env.DATABASE_URL ??= "postgresql://data_agent:data_agent@127.0.0.1:5432/data_agent";
process.env.WORKFLOW_DATABASE_URL ??= "postgresql://data_agent:data_agent@127.0.0.1:5432/datarag";

const agentId = "local-agent-fixture";
type Fixtures = typeof import("../scripts/seed-local-workflow-scenarios.js");
let workflows: ReturnType<Fixtures["scenarios"]>;

beforeAll(async () => {
  const fixtures = await import("../scripts/seed-local-workflow-scenarios.js");
  workflows = fixtures.scenarios(agentId);
});

function workflow(id: string): WorkflowModel {
  const found = workflows.find((candidate) => candidate.id === id);
  if (!found) throw new Error(`Missing local workflow ${id}`);
  return found.definition as unknown as WorkflowModel;
}

describe("local workflow Agent scenarios", () => {
  it("covers Agent selecting an actor without replacing human execution", () => {
    const model = workflow("praxis_scenario_agent_selector");
    const node = model.nodes.find((candidate) => candidate.id === "agent-pick");
    expect(node?.performer).toBe("human");
    expect(node?.actor?.selector).toMatchObject({ kind: "agent", agentId });
  });

  it("covers an Agent completing a WorkItem before a human confirmation", () => {
    const model = workflow("praxis_scenario_agent_performer");
    expect(model.nodes.find((candidate) => candidate.id === "agent-draft")).toMatchObject({
      performer: "agent",
      agent: { id: agentId, outputMode: "json" },
    });
    expect(model.nodes.find((candidate) => candidate.id === "agent-publish")?.performer).toBe("human");
  });

  it("covers Agent proxy execution that asks the human and resumes", () => {
    const model = workflow("praxis_scenario_agent_proxy");
    const node = model.nodes.find((candidate) => candidate.id === "agent-proxy");
    expect(node).toMatchObject({
      performer: "agent",
      executionIdentity: "actor",
      actor: { eligible: { kind: "principal", id: "staff01" } },
    });
    expect(node?.agent?.instruction).toContain("needsInput");
    expect(node?.agent?.instruction).toContain("请提供当前住址");
  });

  it("covers Trigger.executor identity for a scheduled Agent first node", () => {
    const model = workflow("praxis_scenario_scheduled_agent");
    expect(model.nodes.find((candidate) => candidate.id === "scheduled-agent")).toMatchObject({
      performer: "agent",
      executionIdentity: "triggerExecutor",
      agent: { id: agentId, outputMode: "text" },
    });
  });

  it("covers Agent JSON output selecting a guarded transition", () => {
    const model = workflow("praxis_scenario_agent_output_route");
    const agent = model.nodes.find((candidate) => candidate.id === "agent-risk");
    expect(agent).toMatchObject({
      performer: "agent",
      agent: { id: agentId, outputMode: "json" },
    });
    expect(model.transitions).toEqual(expect.arrayContaining([
      expect.objectContaining({
        from: "agent-risk",
        to: "high-review",
        guard: { path: "/output/0/risk", operator: "eq", value: "high" },
      }),
      expect.objectContaining({
        from: "agent-risk",
        to: "low-pass",
        guard: { path: "/output/0/risk", operator: "eq", value: "low" },
      }),
    ]));
  });
});
