import { describe, expect, it } from "vitest";
import { AgentMailboxWorker } from "../src/agent-mailbox-worker.js";
import { AgentTaskWorker } from "../src/agent-task-worker.js";
import { WaitWorker } from "../src/wait-worker.js";

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

describe("background workers", () => {
  it("keep serving when an initial drain is temporarily unavailable", async () => {
    const wait = new WaitWorker(
      { dueWaitRuns: async () => { throw new Error("wait unavailable"); } } as never,
      {} as never,
      {} as never,
      "domain-1",
      { intervalMs: 60_000 },
    );
    const agent = new AgentTaskWorker(
      { claimAgentExecution: async () => { throw new Error("agent unavailable"); } } as never,
      {} as never,
      {} as never,
      "domain-1",
      { intervalMs: 60_000 },
    );
    const mailbox = new AgentMailboxWorker(
      { claimAgentMailboxItem: async () => { throw new Error("mailbox unavailable"); } } as never,
      {} as never,
      "domain-1",
      { intervalMs: 60_000 },
    );

    wait.start();
    agent.start();
    mailbox.start();
    await sleep(20);
    wait.stop();
    agent.stop();
    mailbox.stop();

    expect(true).toBe(true);
  });
});
