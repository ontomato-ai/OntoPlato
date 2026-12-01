import { describe, expect, it, vi } from "vitest";
import { AssignmentWorker } from "../src/assignment-worker.js";

const request = {
  id: "assignment-1",
  runId: "run-1",
  stepId: "step-1",
  policy: {
    mode: "agent" as const,
    agentId: "agent-1",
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
  const provider = {
    actorCandidates: vi.fn().mockResolvedValue([
      { id: "u1", loginCode: "leader01", displayName: "校领导", roleIds: ["r1"] },
    ]),
    resolveAgentActor: vi.fn().mockResolvedValue({
      principal: proposalPrincipal,
      reason: "only eligible reviewer",
      evidence: ["candidate=leader01"],
    }),
  };
  const engine = { tick: vi.fn().mockResolvedValue({}) };
  return { ledger, provider, engine };
}

describe("AssignmentWorker", () => {
  it("validates an Agent proposal against the live candidate set before assigning", async () => {
    const { ledger, provider, engine } = setup("leader01");
    const worker = new AssignmentWorker(
      ledger as never,
      provider as never,
      engine as never,
      "domain-1",
    );
    await worker.drain();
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

  it("refuses an Agent proposal outside the candidate set", async () => {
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
