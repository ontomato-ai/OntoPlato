import http from "node:http";
import { afterEach, describe, expect, it } from "vitest";
import type { DomainLookup, DomainRuntime } from "../src/domains.js";
import { AgentTaskWorker } from "../src/agent-task-worker.js";
import { AgentMailboxWorker } from "../src/agent-mailbox-worker.js";
import { WaitWorker } from "../src/wait-worker.js";
import { Engine } from "../src/engine.js";
import { createApp } from "../src/server.js";
import { PlatformHttpError, type AgentTaskInspection, type CallerCoordinate, type RunCredentialCoordinate } from "../src/provider.js";
import type {
  CapabilityDescription,
  DomainSubject,
  PlatformCredential,
  WorkflowDefinition,
} from "../src/types.js";
import type {
  ActorRequirement,
  CompletionPolicy,
  TaskNode,
  Transition,
  WorkflowModel,
} from "../src/workflow-model.js";
import { MemoryWorkflowLedger } from "./support/memory-workflow-ledger.js";

interface Executed {
  ref: string;
  input: Record<string, unknown>;
  actor: string;
  nodeId?: string;
  workItemId?: string;
}

interface AgentExecuted {
  agentId: string;
  instruction: string;
  runId: string;
  nodeId: string;
  executeAs?: string;
  onBehalfOf?: string;
  input: Record<string, unknown>;
}

interface AgentResumed {
  sessionId: string;
  message: string;
  selectedOption?: number;
}

const servers: http.Server[] = [];

afterEach(async () => {
  await Promise.all(servers.splice(0).map((server) => new Promise<void>((resolve) => {
    server.close(() => resolve());
    server.closeAllConnections?.();
  })));
});

describe("v2 workflow API end-to-end combinations", () => {
  it("runs an assigned single task through one committed decision", async () => {
    const harness = await runtimeHarness({
      "wf-one": workflow([
        task("hr-check", "human", "action:hr-check", actor({
          expansion: { kind: "none" },
          multiplicity: "single",
          eligible: { kind: "role", roleCode: "HR" },
          dispatch: "preset",
          timing: "onRunCreate",
        })),
      ]),
    });

    let run = await harness.start("wf-one");
    expect(run.status).toBe("waiting");
    expect(run.workItems).toHaveLength(1);
    expect(run.workItems[0]).toMatchObject({
      status: "assigned",
      actor: "hr01",
    });

    run = await harness.decide(run.id, run.workItems[0]!.id, "hr01", "approve");
    expect(run.status).toBe("completed");
    expect(run.workItems[0]?.status).toBe("completed");
    expect(harness.executed).toContainEqual(expect.objectContaining({
      ref: "action:hr-check",
      actor: "hr01",
      nodeId: "hr-check",
    }));
  });

  it("keeps a role pool as one claimable work item", async () => {
    const harness = await runtimeHarness({
      "wf-pool": workflow([
        task("claim-check", "human", "action:claim-check", actor({
          expansion: { kind: "none" },
          multiplicity: "single",
          eligible: { kind: "role", roleCode: "STAFF" },
          dispatch: "claim",
          timing: "onClaim",
        })),
      ]),
    });

    let run = await harness.start("wf-pool");
    expect(run.workItems).toHaveLength(1);
    expect(run.workItems[0]).toMatchObject({ status: "available", actor: null });

    const item = run.workItems[0]!;
    run = await harness.assign(run.id, item.id, "staff02", "hr01");
    expect(run.workItems[0]).toMatchObject({ status: "assigned", actor: "staff02" });
    run = await harness.decide(run.id, item.id, "staff02", "approve");
    expect(run.status).toBe("completed");
  });

  it("expands one assigned work item per staff member and joins on all", async () => {
    const harness = await runtimeHarness({
      "wf-all": workflow([
        task("policy-ack", "human", "action:policy-ack", actor({
          expansion: { kind: "actors" },
          multiplicity: "perUnit",
          eligible: { kind: "role", roleCode: "STAFF" },
          dispatch: "assign",
          timing: "onEnter",
        }), "all"),
      ]),
    });

    let run = await harness.start("wf-all");
    expect(run.workItems.map((item) => item.actor)).toEqual(["staff01", "staff02"]);
    for (const item of run.workItems) {
      run = await harness.decide(run.id, item.id, item.actor!, "approve");
    }
    expect(run.status).toBe("completed");
    expect(harness.executed.filter((call) => call.ref === "action:policy-ack")).toHaveLength(2);
  });

  it("lets employees check their own records, HR review each result, and only rejected results return to their owner", async () => {
    const model = workflow([
      task("employee-check", "human", "action:employee-check", actor({
        expansion: { kind: "items", source: "employees" },
        multiplicity: "perUnit",
        eligible: { kind: "itemOwner" },
        dispatch: "assign",
        timing: "onEnter",
      }), "all"),
      task("hr-review", "human", "action:hr-review", actor({
        expansion: { kind: "outcomes", sourceNode: "employee-check", selection: "all" },
        multiplicity: "perUnit",
        eligible: { kind: "role", roleCode: "HR" },
        dispatch: "assign",
        timing: "onEnter",
      }), "all"),
      task("employee-rework", "human", "action:employee-rework", actor({
        expansion: { kind: "outcomes", sourceNode: "hr-review", selection: "rejected" },
        multiplicity: "perUnit",
        eligible: { kind: "outcomeOwner" },
        dispatch: "assign",
        timing: "onEnter",
      }), "all"),
    ], [
      transition("employee-check", "hr-review", "completed"),
      transition("hr-review", "employee-rework", "rejected"),
    ]);
    const harness = await runtimeHarness({ "wf-hr": model });

    let run = await harness.start("wf-hr", {
      variables: { campaign: "2026-basic-info" },
      items: [
        { id: "emp-01", owner: "staff01", employeeId: "emp-01" },
        { id: "emp-02", owner: "staff02", employeeId: "emp-02" },
      ],
    });
    expect(run.workItems.filter((item) => item.nodeId === "employee-check")).toHaveLength(2);
    expect(run.workItems.map((item) => [item.itemKey, item.actor])).toEqual([
      ["emp-01", "staff01"],
      ["emp-02", "staff02"],
    ]);

    for (const item of run.workItems.filter((candidate) => candidate.nodeId === "employee-check")) {
      run = await harness.decide(run.id, item.id, item.actor!, "approve");
    }
    const reviews = run.workItems.filter((item) => item.nodeId === "hr-review");
    expect(reviews).toHaveLength(2);
    expect(reviews.every((item) => item.actor === "hr01")).toBe(true);

    run = await harness.decide(run.id, reviews[0]!.id, "hr01", "approve");
    run = await harness.decide(run.id, reviews[1]!.id, "hr01", "reject", "请补充信息");
    const rework = run.workItems.filter((item) => item.nodeId === "employee-rework");
    expect(rework).toHaveLength(1);
    expect(rework[0]).toMatchObject({ actor: "staff02", status: "assigned" });
    expect(rework[0]?.input).toMatchObject({ sourceActor: "staff02" });

    run = await harness.decide(run.id, rework[0]!.id, "staff02", "approve");
    expect(run.status).toBe("completed");
  });

  it("fails a submitted WorkItem when nobody registered the decision", async () => {
    const harness = await runtimeHarness({
      "wf-human": workflow([task("review", "human", "action:review", actor({
        eligible: { kind: "principal", id: "staff01" },
      }))]),
    });
    const waiting = await harness.start("wf-human", { requester: "staff01" });
    const run = await harness.decideInLedger(waiting.id, waiting.workItems[0]!.id, "staff01");
    expect(run.workItems[0]).toMatchObject({ status: "failed", error: "No member registered this execution" });
    expect(harness.executed).toHaveLength(0);
  });

  it.each([
    ["service", "outcomeOwner"],
    ["agent", "itemOwner"],
  ] as const)(
    "rejects starting an already published %s workflow with %s identity",
    async (performer, executionIdentity) => {
      const harness = await runtimeHarness({
        "wf-legacy": workflow([{
          ...task("write-back", performer, "action:write-back"),
          executionIdentity,
          agent: performer === "agent" ? { id: "agent-review", instruction: "Review the item." } : undefined,
        }]),
      });
      await expect(harness.start("wf-legacy", { requester: "staff01" })).rejects.toThrow(
        "400: " + JSON.stringify({
          error: "To write back as the approver, put the write-back action on the approval node. " +
            "Service and Agent nodes must use the requester, trigger executor, system, or a declared execution principal.",
        }),
      );
      expect(harness.executed).toHaveLength(0);
    },
  );

  it("runs a fixed Trigger service task as Trigger.executor before the human task", async () => {
    const harness = await runtimeHarness({
      "wf-trigger": workflow([
        {
          ...task("scheduled-sync", "service", "action:scheduled-sync"),
          executionIdentity: "triggerExecutor",
          completionPolicy: "singleImmediate",
        },
        task("hr-confirm", "human", "action:hr-confirm", actor({
          expansion: { kind: "none" },
          multiplicity: "single",
          eligible: { kind: "role", roleCode: "HR" },
          dispatch: "preset",
          timing: "onEnter",
        })),
      ]),
    });

    const dispatch = {
      requester: "staff01",
      credential: "univadmin",
      triggerDispatch: crypto.randomUUID(),
      triggerRef: "trigger:nightly",
      triggerKey: "trigger:nightly:2026-11-30",
    };
    let run = await harness.start("wf-trigger", dispatch);
    expect(run.id).toBe(dispatch.triggerDispatch);
    const replay = await harness.start("wf-trigger", dispatch);
    expect(replay.id).toBe(run.id);
    expect(harness.executed).toHaveLength(1);
    await expect(harness.start("wf-trigger", { ...dispatch, triggerKey: "different-dispatch" }))
      .rejects.toThrow("409");
    expect(harness.executed[0]).toMatchObject({
      ref: "action:scheduled-sync",
      actor: "univadmin",
    });
    expect(run.requester).toBe("staff01");
    expect(run.executor).toBe("univadmin");
    expect(run.status).toBe("waiting");
    const human = run.workItems.find((item) => item.nodeId === "hr-confirm")!;
    run = await harness.decide(run.id, human.id, "hr01", "approve");
    expect(run.status).toBe("completed");
  });

  it("uses rule and Agent selectors only to choose actors, then waits for human execution", async () => {
    const harness = await runtimeHarness({
      "wf-selectors": workflow([
        task("rule-review", "human", "action:rule-review", actor({
          expansion: { kind: "none" },
          multiplicity: "single",
          eligible: { kind: "role", roleCode: "LEADER" },
          dispatch: "assign",
          selector: {
            kind: "rule",
            metricViewId: "metric-reviewer",
            metricRevision: "rev-1",
          },
          timing: "onEnter",
        })),
        task("agent-review", "human", "action:agent-review", actor({
          expansion: { kind: "none" },
          multiplicity: "single",
          eligible: { kind: "role", roleCode: "HR" },
          dispatch: "assign",
          selector: { kind: "agent", agentId: "agent-reviewer" },
          timing: "onEnter",
        })),
      ]),
    });

    let run = await harness.start("wf-selectors");
    const ruleItem = run.workItems.find((item) => item.nodeId === "rule-review")!;
    expect(ruleItem.actor).toBe("leader01");
    run = await harness.decide(run.id, ruleItem.id, "leader01", "approve");
    const agentItem = run.workItems.find((item) => item.nodeId === "agent-review")!;
    expect(agentItem.actor).toBe("hr01");
    run = await harness.decide(run.id, agentItem.id, "hr01", "approve");
    expect(run.status).toBe("completed");
  });

  it("runs a configured Agent as the performer of a WorkItem and passes its output downstream", async () => {
    const harness = await runtimeHarness({
      "wf-agent-task": workflow([
        {
          ...task("draft-policy", "agent", "action:unused"),
          agent: {
            id: "agent-policy-writer",
            instruction: "Draft the policy from the supplied outline.",
            outputMode: "json",
          },
          executionIdentity: "requester",
        },
        task("publish-policy", "human", "action:publish-policy", actor({
          expansion: { kind: "none" },
          multiplicity: "single",
          eligible: { kind: "role", roleCode: "HR" },
          dispatch: "preset",
          timing: "onEnter",
        })),
      ]),
    });

    let run = await harness.start("wf-agent-task", {
      requester: "hr01",
      variables: { outline: "Annual leave policy" },
    });
    expect(run.status).toBe("routing");
    await harness.drainAgent();
    run = await harness.get(run.id);
    expect(run.status).toBe("waiting");
    expect(harness.agentExecuted[0]).toMatchObject({
      agentId: "agent-policy-writer",
      runId: run.id,
      nodeId: "draft-policy",
      executeAs: "hr01",
      input: { outline: "Annual leave policy" },
    });
    const review = run.workItems.find((item) => item.nodeId === "publish-policy")!;
    expect(review.actor).toBe("hr01");
    run = await harness.decide(run.id, review.id, "hr01", "approve");
    expect(run.status).toBe("completed");
  });

  it("executes a scheduled Trigger's first Agent node as Trigger.executor", async () => {
    const harness = await runtimeHarness({
      "wf-scheduled-agent": workflow([
        {
          ...task("scheduled-agent", "agent", "action:unused"),
          agent: {
            id: "agent-duty-runner",
            instruction: "Process every pending duty assigned to the trigger executor.",
            outputMode: "text",
          },
          executionIdentity: "triggerExecutor",
        },
      ]),
    });

    let run = await harness.start("wf-scheduled-agent", {
      requester: "hr01",
      triggerDispatch: true,
      triggerRef: "trigger:duty-scan",
      triggerKey: "trigger:duty-scan:2026-11-30T08:00",
    });
    expect(run.status).toBe("routing");
    await harness.drainAgent();
    run = await harness.get(run.id);
    expect(run.status).toBe("completed");
    expect(harness.agentExecuted[0]).toMatchObject({
      agentId: "agent-duty-runner",
      executeAs: "hr01",
    });
  });

  it("lets an Agent run for the requester and resume after asking for input", async () => {
    const harness = await runtimeHarness({
      "wf-agent-proxy": workflow([
        {
          ...task("agent-proxy", "agent", "action:unused"),
          actor: actor({
            expansion: { kind: "none" },
            multiplicity: "single",
            eligible: { kind: "principal", id: "staff01" },
            dispatch: "preset",
            timing: "onRunCreate",
          }),
          agent: {
            id: "agent-ask",
            instruction: "Complete the employee's self-service task.",
            outputMode: "json",
          },
          executionIdentity: "requester",
        },
      ]),
    });

    let run = await harness.start("wf-agent-proxy", { requester: "staff01" });
    expect(run.workItems[0]).toMatchObject({ actor: "staff01", performer: "agent" });
    await harness.drainAgent();
    run = await harness.get(run.id);
    expect(run.status).toBe("waiting");
    expect(run.workItems[0]?.status).toBe("waiting_input");
    expect(run.workItems[0]?.interaction).toEqual({
      kind: "agentQuestion",
      sessionId: "agent-session",
      agentRunId: "agent-run",
      question: {
        requestId: "question-1",
        message: "Which address should be used?",
        defaultAssumption: null,
        options: [],
      },
    });
    expect(harness.agentExecuted[0]).toMatchObject({
      agentId: "agent-ask",
      executeAs: "staff01",
    });

    run = await harness.answer(run.id, run.workItems[0]!.id, "staff01", "Use the current address");
    expect(run.status).toBe("completed");
    expect(harness.agentResumed).toEqual([{
      sessionId: "agent-session",
      message: "Use the current address",
      selectedOption: undefined,
    }]);
  });

  it("completes a waiting Agent WorkItem answered through the ordinary conversation", async () => {
    const harness = await runtimeHarness({
      "wf-agent-conversation-answer": workflow([
        {
          ...task("agent-proxy", "agent", "action:unused"),
          actor: actor({
            expansion: { kind: "none" },
            multiplicity: "single",
            eligible: { kind: "principal", id: "staff01" },
            dispatch: "preset",
            timing: "onRunCreate",
          }),
          agent: {
            id: "agent-ask",
            instruction: "Complete the employee's self-service task.",
            outputMode: "json",
          },
          executionIdentity: "requester",
        },
      ]),
    });

    let run = await harness.start("wf-agent-conversation-answer", { requester: "hr01" });
    await harness.drainAgent();
    run = await harness.get(run.id);
    expect(run.workItems[0]?.status).toBe("waiting_input");

    harness.setAgentInspection({
      status: "pending",
      sessionId: "agent-session",
      agentRunId: "agent-run",
    });
    await harness.drainAgent();
    run = await harness.get(run.id);
    expect(run.status).toBe("waiting");
    expect(run.workItems[0]?.status).toBe("waiting_input");

    harness.setAgentInspection({
      status: "completed",
      sessionId: "agent-session",
      agentRunId: "agent-run-2",
      text: "{\"resumed\":true}",
      output: { resumed: true },
    });
    await harness.drainAgent();
    run = await harness.get(run.id);
    expect(run.status).toBe("completed");
    expect(run.workItems[0]).toMatchObject({
      status: "completed",
      output: { resumed: true },
    });
    expect(harness.agentResumed).toEqual([]);
    expect(harness.agentInspected).toContainEqual({
      sessionId: "agent-session",
      agentRunId: "agent-run",
      questionRequestId: "question-1",
      outputMode: "json",
    });
  });

  it("completes a director quorum early and cancels remaining work items", async () => {
    const harness = await runtimeHarness({
      "wf-quorum": workflow([
        task("board-vote", "human", "action:board-vote", actor({
          expansion: { kind: "actors" },
          multiplicity: "perUnit",
          eligible: { kind: "role", roleCode: "DIRECTOR" },
          dispatch: "assign",
          timing: "onEnter",
        }), { kind: "quorum", count: 2 }),
      ]),
    });

    let run = await harness.start("wf-quorum");
    expect(run.workItems).toHaveLength(3);
    run = await harness.decide(run.id, run.workItems[0]!.id, "director01", "approve");
    run = await harness.decide(run.id, run.workItems[1]!.id, "director02", "approve");
    expect(run.status).toBe("completed");
    expect(run.workItems.map((item) => item.status)).toEqual(["completed", "completed", "cancelled"]);
  });

  it("runs and resumes pull-based AgentMailbox work without a Workflow Run", async () => {
    const harness = await runtimeHarness({});
    let item = await harness.createMailbox("mailbox-1", {
      agentId: "agent-ask",
      instruction: "Prepare the employee record.",
      outputMode: "json",
      executeAs: "staff01",
      onBehalfOf: "staff01",
      sourceKind: "queue",
      sourceRef: "queue-message-1",
      input: { employeeId: "staff01" },
    });
    expect(item).toMatchObject({ status: "pending", onBehalfOf: "staff01" });
    await harness.drainMailbox();
    item = await harness.getMailbox(item.id);
    expect(item.status).toBe("waiting_input");
    expect(item.question).toMatchObject({ message: "Which address should be used?" });

    item = await harness.answerMailbox(item.id, "Use the current address");
    expect(item).toMatchObject({
      status: "completed",
      result: { resumed: true },
    });
    expect(harness.agentExecuted[0]).toMatchObject({
      agentId: "agent-ask",
      executeAs: "staff01",
      onBehalfOf: "staff01",
      input: { employeeId: "staff01", sourceKind: "queue" },
    });
  });

  it("cancels a waiting Run and its open WorkItems", async () => {
    const harness = await runtimeHarness({
      "wf-cancel": workflow([
        task("human-review", "human", "action:human-review", actor({
          expansion: { kind: "none" },
          multiplicity: "single",
          eligible: { kind: "principal", id: "staff01" },
          dispatch: "preset",
          timing: "onEnter",
        })),
      ]),
    });

    let run = await harness.start("wf-cancel", { requester: "staff01" });
    expect(run.status).toBe("waiting");
    run = await harness.cancelRun(run.id, "No longer required");
    expect(run.status).toBe("cancelled");
    expect(run.workItems[0]?.status).toBe("cancelled");
    expect(run.nodes[0]?.status).toBe("cancelled");
  });

  it("cancels a waiting Agent execution and a pending AgentMailbox item", async () => {
    const harness = await runtimeHarness({
      "wf-agent-cancel": workflow([
        {
          ...task("agent-cancel", "agent", "action:unused"),
          agent: {
            id: "agent-ask",
            instruction: "Ask before writing.",
            outputMode: "json",
          },
          executionIdentity: "requester",
        },
      ]),
    });

    let run = await harness.start("wf-agent-cancel", { requester: "staff01" });
    await harness.drainAgent();
    run = await harness.get(run.id);
    expect(run.workItems[0]?.status).toBe("waiting_input");
    run = await harness.cancelRun(run.id, "Operator cancelled");
    expect(run.status).toBe("cancelled");
    expect(run.workItems[0]?.status).toBe("cancelled");
    expect(await harness.agentRequest(run.id, run.workItems[0]!.id)).toMatchObject({
      status: "cancelled",
    });

    let item = await harness.createMailbox("mailbox-cancel", {
      agentId: "agent-ask",
      instruction: "Prepare a draft.",
      executeAs: "staff01",
      onBehalfOf: "staff01",
    });
    item = await harness.cancelMailbox(item.id, "Duplicate request");
    expect(item.status).toBe("cancelled");
    item = await harness.retryMailbox(item.id);
    expect(item.status).toBe("pending");
    item = await harness.cancelMailbox(item.id, "Cancelled again");
    expect(item.status).toBe("cancelled");
    await harness.drainMailbox();
    expect(harness.agentExecuted).toHaveLength(1);
  });

  it("lets the first on-call responder satisfy an any-of task", async () => {
    const harness = await runtimeHarness({
      "wf-any": workflow([
        task("incident-pickup", "human", "action:incident-pickup", actor({
          expansion: { kind: "actors" },
          multiplicity: "perUnit",
          eligible: { kind: "role", roleCode: "ON_CALL" },
          dispatch: "assign",
          timing: "onEnter",
        }), "any"),
      ]),
    });

    let run = await harness.start("wf-any");
    expect(run.workItems).toHaveLength(2);
    run = await harness.decide(run.id, run.workItems[0]!.id, "oncall01", "approve");
    expect(run.status).toBe("completed");
    expect(run.workItems.map((item) => item.status)).toEqual(["completed", "cancelled"]);
  });

  it("supports parallel branches and an all join", async () => {
    const model = workflow([
      {
        ...task("open-case", "service", "action:open-case"),
        completionPolicy: "singleImmediate",
      },
      task("legal-review", "human", "action:legal-review", actor({
        expansion: { kind: "none" },
        multiplicity: "single",
        eligible: { kind: "role", roleCode: "LEGAL" },
        dispatch: "preset",
        timing: "onEnter",
      })),
      task("finance-review", "human", "action:finance-review", actor({
        expansion: { kind: "none" },
        multiplicity: "single",
        eligible: { kind: "role", roleCode: "FINANCE" },
        dispatch: "preset",
        timing: "onEnter",
      })),
      {
        ...task("final-approval", "human", "action:final-approval", actor({
          expansion: { kind: "none" },
          multiplicity: "single",
          eligible: { kind: "role", roleCode: "HR" },
          dispatch: "preset",
          timing: "onEnter",
        })),
        joinPolicy: "all" as const,
      },
    ], [
      transition("open-case", "legal-review", "completed"),
      transition("open-case", "finance-review", "completed"),
      transition("legal-review", "final-approval", "completed"),
      transition("finance-review", "final-approval", "completed"),
    ], "open-case");
    const harness = await runtimeHarness({ "wf-parallel": model });

    let run = await harness.start("wf-parallel");
    expect(run.workItems.filter((item) => item.nodeId !== "open-case").map((item) => item.nodeId).sort()).toEqual([
      "finance-review",
      "legal-review",
    ]);
    const legal = run.workItems.find((item) => item.nodeId === "legal-review")!;
    const finance = run.workItems.find((item) => item.nodeId === "finance-review")!;
    run = await harness.decide(run.id, legal.id, "legal01", "approve");
    expect(run.workItems.some((item) => item.nodeId === "final-approval")).toBe(false);
    run = await harness.decide(run.id, finance.id, "finance01", "approve");
    const final = run.workItems.find((item) => item.nodeId === "final-approval")!;
    expect(final.actor).toBe("hr01");
    run = await harness.decide(run.id, final.id, "hr01", "approve");
    expect(run.status).toBe("completed");
  });

  it("joins only the latest predecessor round after a rework loop", async () => {
    const principalActor = (id: string) => actor({
      expansion: { kind: "none" },
      multiplicity: "single",
      eligible: { kind: "principal", id },
      dispatch: "preset",
      timing: "onEnter",
    });
    const model = workflow([
      task("review", "human", "action:review", principalActor("staff01")),
      task("final", "human", "action:final", principalActor("hr01")),
    ], [
      transition("review", "final", "completed"),
      transition("final", "review", "rejected"),
    ], "review");
    const harness = await runtimeHarness({ "wf-join-round": model });

    let run = await harness.start("wf-join-round");
    run = await harness.decide(run.id, run.workItems.find((item) => item.nodeId === "review")!.id, "staff01", "approve");
    run = await harness.decide(run.id, run.workItems.find((item) => item.nodeId === "final")!.id, "hr01", "reject");
    const reopenedReview = run.workItems.find(
      (item) => item.nodeId === "review" && item.status === "assigned",
    )!;
    run = await harness.decide(run.id, reopenedReview.id, "staff01", "approve");

    const reopened = run.workItems.find((item) => item.nodeId === "final" && item.status === "assigned");
    expect(reopened?.actor).toBe("hr01");
    run = await harness.decide(run.id, reopened!.id, "hr01", "approve");
    expect(run.status).toBe("completed");
  });

  it("routes by a declarative output guard and falls back to the default branch", async () => {
    const model = workflow([
      {
        ...task("route", "service", "action:route"),
        input: { decision: "rework" },
      },
      task("rework", "human", "action:rework", actor({
        expansion: { kind: "none" },
        multiplicity: "single",
        eligible: { kind: "principal", id: "staff01" },
        dispatch: "preset",
        timing: "onEnter",
      })),
      task("approve", "human", "action:approve", actor({
        expansion: { kind: "none" },
        multiplicity: "single",
        eligible: { kind: "principal", id: "hr01" },
        dispatch: "preset",
        timing: "onEnter",
      })),
      task("low-priority", "human", "action:low-priority", actor({
        expansion: { kind: "none" },
        multiplicity: "single",
        eligible: { kind: "principal", id: "leader01" },
        dispatch: "preset",
        timing: "onEnter",
      })),
    ], [
      {
        from: "route",
        to: "rework",
        outcome: "completed",
        priority: 10,
        isDefault: false,
        guard: { path: "/output/0/decision", operator: "eq", value: "rework" },
      },
      {
        from: "route",
        to: "low-priority",
        outcome: "completed",
        priority: 5,
        isDefault: false,
        guard: { path: "/output/0/decision", operator: "eq", value: "rework" },
      },
      {
        from: "route",
        to: "approve",
        outcome: "completed",
        priority: 0,
        isDefault: true,
      },
    ], "route");
    const harness = await runtimeHarness({ "wf-guard": model });

    let run = await harness.start("wf-guard");
    expect(run.status).toBe("waiting");
    expect(run.workItems.filter((item) => item.performer === "human").map((item) => item.nodeId))
      .toEqual(["rework"]);
    expect(run.nodes.some((node) => node.nodeId === "approve")).toBe(false);
    expect(run.nodes.some((node) => node.nodeId === "low-priority")).toBe(false);
    run = await harness.decide(
      run.id,
      run.workItems.find((item) => item.nodeId === "rework")!.id,
      "staff01",
      "approve",
    );
    expect(run.status).toBe("completed");
  });

  it("persists a timer wait and resumes it from WaitWorker", async () => {
    const harness = await runtimeHarness({
      "wf-wait": workflow([
        {
          ...task("timer", "service", "wait:timer"),
          wait: { durationSeconds: 0.05 },
        },
        task("after-wait", "human", "action:after-wait", actor({
          expansion: { kind: "none" },
          multiplicity: "single",
          eligible: { kind: "principal", id: "staff01" },
          dispatch: "preset",
          timing: "onEnter",
        })),
      ]),
    });

    let run = await harness.start("wf-wait", { requester: "staff01" });
    expect(run.nodes.find((node) => node.nodeId === "timer")?.status).toBe("waiting");
    await new Promise((resolve) => setTimeout(resolve, 80));
    await harness.drainWait();
    run = await harness.get(run.id);
    expect(run.nodes.find((node) => node.nodeId === "timer")?.status).toBe("completed");
    expect(run.workItems.find((item) => item.nodeId === "after-wait")?.status).toBe("assigned");
    run = await harness.decide(run.id, run.workItems.find((item) => item.nodeId === "after-wait")!.id,
      "staff01", "approve");
    expect(run.status).toBe("completed");
  });

  it("times out an unhandled WorkItem, closes it, and follows the timed_out edge", async () => {
    const harness = await runtimeHarness({
      "wf-timeout": workflow([
        {
          ...task("offer", "human", "action:offer", actor({
            expansion: { kind: "none" },
            multiplicity: "single",
            eligible: { kind: "principal", id: "staff01" },
            dispatch: "preset",
            timing: "onEnter",
          })),
          timeout: { afterSeconds: 0.02 },
        },
        task("fallback", "human", "action:fallback", actor({
          expansion: { kind: "none" },
          multiplicity: "single",
          eligible: { kind: "principal", id: "staff02" },
          dispatch: "preset",
          timing: "onEnter",
        })),
      ], [
        transition("offer", "fallback", "timed_out"),
      ]),
    });

    let run = await harness.start("wf-timeout", { requester: "staff01" });
    const offer = run.workItems.find((item) => item.nodeId === "offer")!;
    expect(offer.status).toBe("assigned");
    expect(Date.parse(offer.expiresAt ?? "")).toBeGreaterThan(Date.now());

    await new Promise((resolve) => setTimeout(resolve, 50));
    await harness.drainWait();
    run = await harness.get(run.id);

    const expired = run.workItems.find((item) => item.id === offer.id)!;
    expect(expired.status).toBe("timed_out");
    expect(expired.output).toMatchObject({ outcome: "timed_out" });
    expect(expired.completedAt).not.toBeNull();
    expect(run.nodes.find((node) => node.nodeId === "offer")).toMatchObject({
      status: "completed",
      outcome: "timed_out",
    });
    expect(run.transitions).toContainEqual(expect.objectContaining({
      fromNodeId: "offer",
      toNodeId: "fallback",
      outcome: "timed_out",
      status: "active",
    }));
    expect(run.workItems.find((item) => item.nodeId === "fallback")).toMatchObject({
      status: "assigned",
      actor: "staff02",
    });
    expect(harness.executed.some((entry) => entry.ref === "action:offer")).toBe(false);

    await expect(
      harness.decide(run.id, offer.id, "staff01", "approve"),
    ).rejects.toThrow(/Work item is timed_out/);

    run = await harness.decide(
      run.id,
      run.workItems.find((item) => item.nodeId === "fallback")!.id,
      "staff02",
      "approve",
    );
    expect(run.status).toBe("completed");
  });

  it("does not time out a WorkItem that was submitted before its deadline", async () => {
    const harness = await runtimeHarness({
      "wf-timeout-raced": workflow([
        {
          ...task("offer", "human", "action:offer", actor({
            expansion: { kind: "none" },
            multiplicity: "single",
            eligible: { kind: "principal", id: "staff01" },
            dispatch: "preset",
            timing: "onEnter",
          })),
          timeout: { afterSeconds: 0.02 },
        },
      ], [{
        from: "offer",
        to: "offer",
        outcome: "timed_out",
        priority: 0,
        isDefault: false,
      }]),
    });

    let run = await harness.start("wf-timeout-raced", { requester: "staff01" });
    const offer = run.workItems.find((item) => item.nodeId === "offer")!;
    run = await harness.decide(run.id, offer.id, "staff01", "approve");
    expect(run.workItems.find((item) => item.id === offer.id)?.status).toBe("completed");
    expect(run.status).toBe("completed");

    await new Promise((resolve) => setTimeout(resolve, 50));
    await harness.drainWait();
    run = await harness.get(run.id);
    expect(run.workItems.find((item) => item.id === offer.id)?.status).toBe("completed");
  });

  it("advances domain_member, principal, and role nodes via unified service stepCandidates without directory permission", async () => {
    const harness = await runtimeHarness({
      "wf-unified": workflow([
        task("submit", "human", "action:submit", actor({
          expansion: { kind: "none" },
          multiplicity: "single",
          eligible: { kind: "role", roleCode: "domain_member" },
          dispatch: "claim",
          timing: "onClaim",
        })),
        task("direct-review", "human", "action:direct", actor({
          expansion: { kind: "none" },
          multiplicity: "single",
          eligible: { kind: "principal", id: "user-id-legal01" },
          dispatch: "preset",
          timing: "onRunCreate",
        })),
        task("final-approve", "human", "action:approve", actor({
          expansion: { kind: "none" },
          multiplicity: "single",
          eligible: { kind: "role", roleCode: "FINANCE" },
          dispatch: "claim",
          timing: "onClaim",
        })),
      ]),
    });

    let run = await harness.start("wf-unified", { requester: "staff01", credential: "staff01" });
    expect(run.status).toBe("waiting");
    const submitItem = run.workItems.find((item) => item.nodeId === "submit");
    expect(submitItem?.status).toBe("available");

    run = await harness.decide(run.id, submitItem!.id, "staff02", "approve");
    expect(run.status).toBe("waiting");
    const directItem = run.workItems.find((item) => item.nodeId === "direct-review");
    expect(directItem).toMatchObject({ status: "assigned", actor: "legal01" });

    run = await harness.decide(run.id, directItem!.id, "legal01", "approve");
    expect(run.status).toBe("waiting");
    const finalItem = run.workItems.find((item) => item.nodeId === "final-approve");
    expect(finalItem?.status).toBe("available");

    run = await harness.decide(run.id, finalItem!.id, "finance01", "approve");
    expect(run.status).toBe("completed");
  });

  it("fails clearly instead of falling back to requester when a declared principal is absent", async () => {
    const harness = await runtimeHarness({
      "wf-missing-principal": workflow([
        task("direct-review", "human", "action:direct", actor({
          expansion: { kind: "none" },
          multiplicity: "single",
          eligible: { kind: "principal", id: "missing-user" },
          dispatch: "preset",
          timing: "onRunCreate",
        })),
      ]),
    });

    const run = await harness.start("wf-missing-principal", { requester: "staff01", credential: "staff01" });
    expect(run.status).toBe("failed");
    expect(run.nodes[0]?.error).toMatch(/missing-user.*not an active member/i);
  });

  it("canonicalizes UUID work-item assignment to loginCode so the assignee can decide", async () => {
    const harness = await runtimeHarness({
      "wf-assign-uuid": workflow([
        task("legal-review", "human", "action:legal", actor({
          expansion: { kind: "none" },
          multiplicity: "single",
          eligible: { kind: "role", roleCode: "LEGAL" },
          dispatch: "claim",
          timing: "onClaim",
        })),
      ]),
    });

    let run = await harness.start("wf-assign-uuid", { requester: "staff01", credential: "staff01" });
    const itemId = run.workItems[0]!.id;
    run = await harness.assign(run.id, itemId, "user-id-legal01", "staff01");
    expect(run.workItems[0]?.actor).toBe("legal01");

    run = await harness.decide(run.id, itemId, "legal01", "approve");
    expect(run.status).toBe("completed");
  });
});

type StartInput = {
  requester?: string;
  credential?: string;
  variables?: Record<string, unknown>;
  items?: Array<{ id: string; owner?: string; [key: string]: unknown }>;
  triggerRef?: string;
  triggerDispatch?: boolean | string;
  triggerKey?: string;
};

async function runtimeHarness(workflows: Record<string, WorkflowDefinition>) {
  const subjects: DomainSubject[] = [
    { id: "staff01", loginCode: "staff01", displayName: "Staff 1", roleIds: ["role-staff", "role-domain-member"] },
    { id: "staff02", loginCode: "staff02", displayName: "Staff 2", roleIds: ["role-staff", "role-domain-member"] },
    { id: "hr01", loginCode: "hr01", displayName: "HR 1", roleIds: ["role-hr", "role-domain-member"] },
    { id: "leader01", loginCode: "leader01", displayName: "Leader", roleIds: ["role-leader", "role-domain-member"] },
    { id: "user-id-legal01", loginCode: "legal01", displayName: "Legal", roleIds: ["role-legal", "role-domain-member"] },
    { id: "finance01", loginCode: "finance01", displayName: "Finance", roleIds: ["role-finance", "role-domain-member"] },
    { id: "director01", loginCode: "director01", displayName: "Director 1", roleIds: ["role-director", "role-domain-member"] },
    { id: "director02", loginCode: "director02", displayName: "Director 2", roleIds: ["role-director", "role-domain-member"] },
    { id: "director03", loginCode: "director03", displayName: "Director 3", roleIds: ["role-director", "role-domain-member"] },
    { id: "oncall01", loginCode: "oncall01", displayName: "On-call 1", roleIds: ["role-on-call", "role-domain-member"] },
    { id: "oncall02", loginCode: "oncall02", displayName: "On-call 2", roleIds: ["role-on-call", "role-domain-member"] },
  ];
  const roleMap = new Map([
    ["STAFF", new Set(["role-staff"])],
    ["HR", new Set(["role-hr"])],
    ["LEADER", new Set(["role-leader"])],
    ["LEGAL", new Set(["role-legal"])],
    ["FINANCE", new Set(["role-finance"])],
    ["DIRECTOR", new Set(["role-director"])],
    ["ON_CALL", new Set(["role-on-call"])],
    ["DOMAIN_MEMBER", new Set(["role-domain-member"])],
  ]);
  const directory = {
    subjects,
    roleIdsByCode: roleMap,
    singleSubject: null,
  };
  const executed: Executed[] = [];
  const agentExecuted: AgentExecuted[] = [];
  const agentResumed: AgentResumed[] = [];
  const agentInspected: Array<{
    sessionId: string;
    agentRunId?: string | null;
    questionRequestId?: string;
    outputMode: "text" | "json";
  }> = [];
  let agentInspection: AgentTaskInspection = {
    status: "pending",
    sessionId: "agent-session",
    agentRunId: "agent-run",
  };
  const ledger = new MemoryWorkflowLedger();
  const registrations = new Map<string, string>();
  const registrationKey = (coordinate: CallerCoordinate) => "mailboxItemId" in coordinate
    ? `mailbox:${coordinate.mailboxItemId}`
    : `run:${coordinate.runId}:${coordinate.workItemId ?? ""}`;
  const issued = (principal: string) => ({
    credential: { kind: "apiKey" as const, value: principal },
    principal,
    userId: principal,
  });
  const provider = {
    async workflow(id: string) {
      const found = workflows[id];
      if (!found) throw new Error(`Workflow not found: ${id}`);
      return { ...found, id };
    },
    async describe(ref: string): Promise<CapabilityDescription> {
      return { ref, approvalMode: "auto", deterministic: true };
    },
    async execute(
      ref: string,
      input: Record<string, unknown>,
      actor: string,
      execution?: { nodeId?: string; workItemId?: string },
    ) {
      executed.push({ ref, input, actor, ...execution });
      return {
        ref,
        actor,
        decision: input.decision ?? null,
        employeeId: input.employeeId ?? null,
      };
    },
    async authorizeStart() {},
    async subjects(): Promise<DomainSubject[]> {
      throw new PlatformHttpError(403, "Workflow execution must not read the member directory");
    },
    async resolveRuleActor() {
      return { principal: "leader01", reason: "fixture rule" };
    },
    async resolveAgentActor() {
      return { principal: "hr01", reason: "fixture agent", evidence: [] };
    },
    async runAgentTask(input: {
      agentId: string;
      instruction: string;
      runId: string;
      nodeId: string;
      executeAs?: string;
      onBehalfOf?: string;
      input: Record<string, unknown>;
    }) {
      agentExecuted.push({
        agentId: input.agentId,
        instruction: input.instruction,
        runId: input.runId,
        nodeId: input.nodeId,
        executeAs: input.executeAs,
        onBehalfOf: input.onBehalfOf,
        input: input.input,
      });
      if (input.agentId === "agent-ask") {
        return {
          status: "waiting_input" as const,
          sessionId: "agent-session",
          agentRunId: "agent-run",
          question: {
            requestId: "question-1",
            message: "Which address should be used?",
          },
        };
      }
      return {
        status: "completed" as const,
        sessionId: "agent-session",
        agentRunId: "agent-run",
        text: "{\"drafted\":true}",
        output: { drafted: true },
      };
    },
    async resumeAgentTask(input: {
      sessionId: string;
      message: string;
      selectedOption?: number;
    }) {
      agentResumed.push({
        sessionId: input.sessionId,
        message: input.message,
        selectedOption: input.selectedOption,
      });
      return {
        status: "completed" as const,
        sessionId: input.sessionId,
        agentRunId: "agent-run-2",
        text: "{\"resumed\":true}",
        output: { resumed: true },
      };
    },
    async inspectAgentTask(input: {
      sessionId: string;
      agentRunId?: string | null;
      questionRequestId?: string;
      outputMode: "text" | "json";
    }) {
      agentInspected.push(input);
      return agentInspection;
    },
    async canAssign() {
      return { allowed: true, reason: null };
    },
    async canReassign() {
      return { allowed: true, reason: null };
    },
    async stepCandidates(workflowId: string, version: number, step: number | string) {
      const nodes = workflows[workflowId]?.definition?.nodes ?? [];
      const index = typeof step === "number"
        ? step - 1
        : nodes.findIndex((candidate) => candidate.id === step);
      const node = index >= 0 ? nodes[index] : undefined;
      const eligible = node?.actor?.eligible;
      if (eligible?.kind === "role") {
        const ids = roleMap.get(eligible.roleCode.toUpperCase());
        const matched = ids ? subjects.filter((subject) => subject.roleIds.some((id) => ids.has(id))) : [];
        return {
          workflowId,
          version,
          stepNo: index + 1,
          nodeId: node?.id ?? null,
          eligibleKind: "role",
          roleCode: eligible.roleCode,
          principal: null,
          degraded: false,
          candidates: matched,
        };
      }
      if (eligible?.kind === "principal") {
        const expected = eligible.id.toLowerCase();
        const matched = subjects.filter(
          (subject) => subject.id.toLowerCase() === expected || subject.loginCode.toLowerCase() === expected,
        );
        return {
          workflowId,
          version,
          stepNo: index + 1,
          nodeId: node?.id ?? null,
          eligibleKind: "principal",
          roleCode: null,
          principal: eligible.id,
          degraded: false,
          candidates: matched,
        };
      }
      if (eligible?.kind === "any") {
        return {
          workflowId,
          version,
          stepNo: index + 1,
          nodeId: node?.id ?? null,
          eligibleKind: "any",
          roleCode: null,
          principal: null,
          degraded: false,
          candidates: subjects,
        };
      }
      return {
        workflowId,
        version,
        stepNo: index >= 0 ? index + 1 : 0,
        nodeId: node?.id ?? null,
        eligibleKind: eligible?.kind ?? "none",
        roleCode: null,
        principal: null,
        degraded: false,
        candidates: [],
      };
    },
    async runCredential(coordinate: RunCredentialCoordinate) {
      const executor = "purpose" in coordinate ? (await ledger.getRun(coordinate.runId))?.executor : null;
      const owner = executor ?? registrations.get(registrationKey(coordinate));
      if (!owner) throw new Error("No member registered this execution");
      return issued(owner);
    },
    async workflowExecutionCredential(workflowId: string, _version: number, nodeId: string | number) {
      const identity = workflows[workflowId]?.definition?.nodes.find((node) => node.id === nodeId)?.executionIdentity;
      if (!identity || typeof identity !== "object") throw new Error("No declared execution member");
      return issued(identity.id);
    },
    async registerCaller(coordinate: CallerCoordinate, credential: PlatformCredential) {
      const key = registrationKey(coordinate);
      const owner = registrations.get(key);
      if (owner && owner !== credential.value) throw new Error("Execution already belongs to another caller");
      registrations.set(key, credential.value);
    },
    async closeRegistration() {},
    async whoami([credential]: PlatformCredential[]) {
      return credential ? { id: credential.value, loginCode: credential.value, credential } : null;
    },
  };
  const engine = new Engine(ledger as never, provider);
  const agentWorker = new AgentTaskWorker(
    ledger as never,
    provider,
    engine,
    "test-domain",
    { intervalMs: 60_000 },
  );
  const mailboxWorker = new AgentMailboxWorker(
    ledger as never,
    provider,
    "test-domain",
    { intervalMs: 60_000 },
  );
  const waitWorker = new WaitWorker(
    ledger as never,
    engine,
    "test-domain",
    { intervalMs: 60_000 },
  );
  const runtime = {
    domainId: "test-domain",
    provider,
    engine,
    directory: { load: async () => directory },
    assignmentWorker: {},
    agentWorker,
    mailboxWorker,
    waitWorker,
    revision: 1,
  } as unknown as DomainRuntime;
  const lookup: DomainLookup = {
    domainIds: ["test-domain"],
    defaultDomainId: "test-domain",
    get: () => runtime,
    forRun: async () => "test-domain",
    forStep: async () => "test-domain",
    resolve: async () => runtime,
  };
  const server = createApp(ledger as never, lookup, { requireCredential: false, adminToken: "test-dispatch-token" }).listen(0, "127.0.0.1");
  servers.push(server);
  await new Promise<void>((resolve) => server.once("listening", resolve));
  const address = server.address();
  if (!address || typeof address === "string") throw new Error("Test server did not listen");
  const base = `http://127.0.0.1:${address.port}`;

  async function request(
    path: string,
    body: Record<string, unknown>,
    credential?: string,
    triggerDispatch: boolean | string = false,
  ) {
    const principal = body.requester ?? body.decider ?? body.assignedBy ?? body.actor;
    const token = credential ?? principal;
    const response = await fetch(`${base}${path}`, {
      method: "POST",
      headers: {
        "content-type": "application/json",
        ...(typeof token === "string" ? { tk: token } : {}),
        ...(triggerDispatch ? {
          "x-ontopraxis-admin-token": "test-dispatch-token",
          "x-ontopraxis-trigger-run": typeof triggerDispatch === "string" ? triggerDispatch : crypto.randomUUID(),
        } : {}),
      },
      body: JSON.stringify(body),
    });
    const result = await response.json() as Record<string, unknown>;
    if (!response.ok) throw new Error(`${response.status}: ${JSON.stringify(result)}`);
    return result as unknown as Awaited<ReturnType<MemoryWorkflowLedger["getRun"]>> & {
      id: string;
      status: string;
      workItems: Array<{
        id: string;
        nodeId: string;
        status: string;
        actor: string | null;
        itemKey: string | null;
        input: Record<string, unknown>;
      }>;
    };
  }

  return {
    executed,
    agentExecuted,
    agentResumed,
    agentInspected,
    setAgentInspection(inspection: AgentTaskInspection) {
      agentInspection = inspection;
    },
    async start(workflowId: string, input: StartInput = {}) {
      const { credential, triggerDispatch, ...rest } = input;
      return request("/runs", {
        workflowId,
        requester: input.requester ?? "requester",
        ...rest,
        auto: true,
      }, credential, triggerDispatch);
    },
    async decideInLedger(runId: string, workItemId: string, decider: string) {
      await ledger.recordWorkItemDecision(runId, workItemId, decider, "approve", null);
      return engine.tick(runId);
    },
    async get(runId: string) {
      const response = await fetch(`${base}/runs/${runId}`, {
        headers: { "x-ontomato-domain-id": "test-domain" },
      });
      if (!response.ok) throw new Error(`GET run failed: ${response.status}`);
      return await response.json() as Awaited<ReturnType<typeof request>>;
    },
    async cancelRun(runId: string, reason?: string) {
      return await request(`/runs/${runId}/cancel`, {
        actor: "staff01",
        reason: reason ?? null,
      });
    },
    async agentRequest(runId: string, workItemId: string) {
      return await ledger.agentExecutionForWorkItem(runId, workItemId);
    },
    async drainAgent() {
      await agentWorker.drain();
    },
    async createMailbox(
      idempotencyKey: string,
      input: Record<string, unknown>,
    ) {
      const response = await fetch(`${base}/agent-mailbox/items`, {
        method: "POST",
        headers: {
          "content-type": "application/json",
          "x-ontomato-domain-id": "test-domain",
          "Idempotency-Key": idempotencyKey,
          tk: "staff01",
        },
        body: JSON.stringify(input),
      });
      if (!response.ok) throw new Error(`create mailbox failed: ${response.status}`);
      return await response.json() as {
        id: string;
        status: string;
        onBehalfOf: string | null;
        question: unknown;
        result: unknown;
      };
    },
    async getMailbox(itemId: string) {
      const response = await fetch(`${base}/agent-mailbox/items/${itemId}`, {
        headers: { "x-ontomato-domain-id": "test-domain" },
      });
      if (!response.ok) throw new Error(`get mailbox failed: ${response.status}`);
      return await response.json() as {
        id: string;
        status: string;
        onBehalfOf: string | null;
        question: unknown;
        result: unknown;
      };
    },
    async answerMailbox(itemId: string, message: string) {
      const response = await fetch(`${base}/agent-mailbox/items/${itemId}/answer`, {
        method: "POST",
        headers: {
          "content-type": "application/json",
          "x-ontomato-domain-id": "test-domain",
        },
        body: JSON.stringify({ message }),
      });
      if (!response.ok) throw new Error(`answer mailbox failed: ${response.status}`);
      return await response.json() as {
        id: string;
        status: string;
        onBehalfOf: string | null;
        question: unknown;
        result: unknown;
      };
    },
    async cancelMailbox(itemId: string, reason?: string) {
      const response = await fetch(`${base}/agent-mailbox/items/${itemId}/cancel`, {
        method: "POST",
        headers: {
          "content-type": "application/json",
          "x-ontomato-domain-id": "test-domain",
        },
        body: JSON.stringify({ reason: reason ?? null }),
      });
      if (!response.ok) throw new Error(`cancel mailbox failed: ${response.status}`);
      return await response.json() as {
        id: string;
        status: string;
        onBehalfOf: string | null;
        question: unknown;
        result: unknown;
      };
    },
    async retryMailbox(itemId: string) {
      const response = await fetch(`${base}/agent-mailbox/items/${itemId}/retry`, {
        method: "POST",
        headers: { "x-ontomato-domain-id": "test-domain" },
      });
      if (!response.ok) throw new Error(`retry mailbox failed: ${response.status}`);
      return await response.json() as {
        id: string;
        status: string;
        onBehalfOf: string | null;
        question: unknown;
        result: unknown;
      };
    },
    async drainMailbox() {
      await mailboxWorker.drain();
    },
    async drainWait() {
      await waitWorker.drain();
    },
    async answer(
      runId: string,
      workItemId: string,
      actor: string,
      message: string,
    ) {
      return request(`/runs/${runId}/work-items/${workItemId}/answer`, {
        actor,
        message,
      });
    },
    async decide(
      runId: string,
      workItemId: string,
      decider: string,
      verdict: "approve" | "reject",
      comment?: string,
    ) {
      return request(`/runs/${runId}/work-items/${workItemId}/decide`, {
        decider,
        verdict,
        comment: comment ?? null,
      });
    },
    async assign(runId: string, workItemId: string, principal: string, assignedBy: string) {
      return request(`/runs/${runId}/work-items/${workItemId}/assign`, {
        principal,
        assignedBy,
      });
    },
  };
}

function actor(overrides: Partial<ActorRequirement> = {}): ActorRequirement {
  return {
    expansion: { kind: "none" },
    multiplicity: "single",
    eligible: { kind: "role", roleCode: "HR" },
    dispatch: "claim",
    selector: { kind: "none" },
    timing: "onClaim",
    ...overrides,
  };
}

function task(
  id: string,
  performer: TaskNode["performer"],
  capability: string,
  actorRequirement?: ActorRequirement,
  completionPolicy: CompletionPolicy = "singleImmediate",
): TaskNode {
  return {
    kind: "task",
    id,
    name: id,
    capability,
    performer,
    actor: performer === "human" ? actorRequirement ?? actor() : null,
    invocationMode: "manual",
    executionIdentity: performer === "human" ? "actor" : "requester",
    startPolicy: "onEnter",
    completionPolicy,
    authorization: {},
    input: {},
  };
}

function transition(
  from: string,
  to: string,
  outcome: Transition["outcome"] = "completed",
): Transition {
  return { from, to, outcome, priority: 0, isDefault: outcome === "completed" };
}

function workflow(
  nodes: TaskNode[],
  transitions = nodes.slice(1).map((node, index) =>
    transition(nodes[index]!.id, node.id, "completed")),
  startNode = nodes[0]?.id,
): WorkflowDefinition {
  if (!startNode) throw new Error("Fixture workflow has no start node");
  const model: WorkflowModel = {
    schema: "ontomato.workflow.v2",
    ref: "workflow:fixture",
    version: 1,
    nodes,
    transitions,
    startNode,
  };
  return { id: "fixture", version: 1, definition: model };
}
