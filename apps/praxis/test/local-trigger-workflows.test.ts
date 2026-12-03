import { beforeAll, describe, expect, it } from "vitest";
import { validateWorkflowModel, type WorkflowModel } from "../src/workflow-model.js";

process.env.ONTOMATO_DOMAIN_ID ??= "univ_local_test";
process.env.ONTOMATO_BASE_URL ??= "http://127.0.0.1:8080";
process.env.DATABASE_URL ??= "postgresql://data_agent:data_agent@127.0.0.1:5432/data_agent";
process.env.WORKFLOW_DATABASE_URL ??= "postgresql://data_agent:data_agent@127.0.0.1:5432/datarag";

let fixtures: typeof import("../scripts/seed-local-workflow-scenarios.js");

beforeAll(async () => {
  fixtures = await import("../scripts/seed-local-workflow-scenarios.js");
});

describe("local trigger and workflow combinations", () => {
  it("covers every event source plus scheduled and manual invocation behavior", () => {
    expect(fixtures.SCENARIO_TRIGGERS.map((trigger) => trigger.source.kind)).toEqual([
      "schedule",
      "schedule",
      "event",
      "event",
      "event",
      "event",
    ]);
    const scheduled = fixtures.SCENARIO_TRIGGERS.filter(
      (trigger) => trigger.source.kind === "schedule",
    );
    expect(scheduled.every((trigger) => trigger.frequency.kind !== "event")).toBe(true);
    expect(
      fixtures.SCENARIO_TRIGGERS
        .filter((trigger) => trigger.source.kind !== "schedule")
        .every((trigger) => trigger.frequency.kind === "event"),
    ).toBe(true);
  });

  it("covers automatic-first and human-first workflow entry", () => {
    expect(new Set(fixtures.SCENARIO_TRIGGERS.map((trigger) => trigger.workflowId))).toEqual(
      new Set(Object.values(fixtures.TRIGGER_WORKFLOWS)),
    );
  });

  it("declares MQ ordering and bounded concurrency without adding it to HTTP events", () => {
    const queue = fixtures.SCENARIO_TRIGGERS.find((trigger) => trigger.key === "queue");
    const http = fixtures.SCENARIO_TRIGGERS.find((trigger) => trigger.key === "http");
    expect(queue?.source).toMatchObject({
      kind: "event",
      ingress: { kind: "rabbitmq", queue: "praxis-trigger-demo-queue" },
      orderingKey: "/employeeId",
      maxConcurrency: 1,
    });
    expect(http?.source).toMatchObject({ kind: "event", ingress: { kind: "http" }, maxConcurrency: 2 });
  });

  it("publishes valid workflow models for every trigger target", () => {
    const workflows = fixtures.scenarios("test-agent");
    const targets = new Set<string>(Object.values(fixtures.TRIGGER_WORKFLOWS));
    const triggered = workflows.filter((workflow) => targets.has(workflow.id));
    expect(triggered).toHaveLength(2);
    for (const workflow of triggered) {
      expect(() =>
        validateWorkflowModel(workflow.definition as unknown as WorkflowModel)
      ).not.toThrow();
    }
    const targetIds = new Set(workflows.map((workflow) => workflow.id));
    for (const trigger of fixtures.SCENARIO_TRIGGERS) {
      expect(targetIds.has(trigger.workflowId)).toBe(true);
    }
  });

  it("covers Action and AgentMailbox activation targets outside Workflow", () => {
    expect(fixtures.TARGET_TRIGGERS.map((trigger) => trigger.targetKind)).toEqual([
      "action",
      "agentMailbox",
    ]);
    expect(fixtures.TARGET_TRIGGERS.every((trigger) => trigger.source.kind === "manual")).toBe(true);
  });
});
