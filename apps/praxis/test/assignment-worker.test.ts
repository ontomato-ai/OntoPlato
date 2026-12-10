import { describe, expect, it, vi } from "vitest";
import { AssignmentWorker } from "../src/assignment-worker.js";

const request = {
  id: "assignment-1",
  runId: "run-1",
  stepId: "step-1",
  policy: {
    mode: "agent" as const,
    agentId: "agent-1",
    executionPrincipalId: "u-exec",
    instruction: "choose the reviewer",
  },
  status: "running" as const,
  attempt: 1,
  proposal: null,
  error: null,
};

function setup(proposalPrincipal: string) {
  const ledger = {
    claimAgentAssignment: vi
      .fn()
      .mockResolvedValueOnce(request)
      .mockResolvedValueOnce(null),
    getRun: vi.fn().mockResolvedValue({
      id: "run-1",
      templateRef: "workflow:wf-1",
      templateVersion: 3,
      requester: "dean01",
      actsOn: [{ targetClass: "mgn_duty", targetId: "mg-4" }],
    }),
    getStep: vi.fn().mockResolvedValue({
      id: "step-1",
      stepRef: "s2",
      status: "routing",
      assignee: "role:UNIVERSITY_LEADER",
    }),
    completeAgentAssignment: vi.fn().mockResolvedValue("run-1"),
    failAgentAssignment: vi.fn().mockResolvedValue("run-1"),
  };
  const credential = { kind: "apiKey" as const, value: "member-internal-key" };
  const provider = {
    stepCredential: vi.fn().mockResolvedValue(credential),
    stepCandidates: vi.fn().mockResolvedValue({
      workflowId: "wf-1",
      version: 3,
      stepNo: 2,
      roleCode: "UNIVERSITY_LEADER",
      degraded: false,
      candidates: [{ id: "u1", loginCode: "leader01", displayName: "校领导" }],
    }),
    resolveAgentActor: vi.fn().mockResolvedValue({
      principal: proposalPrincipal,
      reason: "only eligible reviewer",
      evidence: ["candidate=leader01"],
    }),
  };
  const engine = { tick: vi.fn().mockResolvedValue({}) };
  return { ledger, provider, engine, credential };
}

describe("AssignmentWorker", () => {
  it("fetches step credential by coordinates and validates Agent proposal against live candidates", async () => {
    const { ledger, provider, engine, credential } = setup("leader01");
    const worker = new AssignmentWorker(
      ledger as never,
      provider as never,
      engine as never,
      "domain-1",
    );
    await worker.drain();
    expect(provider.stepCredential).toHaveBeenCalledWith("wf-1", 3, 2);
    expect(provider.stepCandidates).toHaveBeenCalledWith("wf-1", 3, 2, credential);
    expect(provider.resolveAgentActor).toHaveBeenCalledWith(
      request.policy,
      expect.objectContaining({
        runId: "run-1",
        stepId: "step-1",
        stepRef: "s2",
      }),
      credential,
    );
    expect(ledger.completeAgentAssignment).toHaveBeenCalledWith(
      "domain-1",
      "assignment-1",
      "leader01",
      expect.objectContaining({ assignedTo: "leader01" }),
      "policy:agent:agent-1",
    );
    expect(ledger.failAgentAssignment).not.toHaveBeenCalled();
    expect(engine.tick).toHaveBeenCalledWith("run-1");
  });

  it("refuses an Agent proposal outside the live candidate set", async () => {
    const { ledger, provider, engine } = setup("outsider");
    const worker = new AssignmentWorker(
      ledger as never,
      provider as never,
      engine as never,
      "domain-1",
    );
    await worker.drain();
    expect(ledger.completeAgentAssignment).not.toHaveBeenCalled();
    expect(ledger.failAgentAssignment).toHaveBeenCalledWith(
      "domain-1",
      "assignment-1",
      expect.stringMatching(/outside the live candidate set/),
    );
  });
});
