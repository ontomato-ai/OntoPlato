import type { Engine } from "./engine.js";
import type { Ledger } from "./ledger.js";

export interface WaitWorkerOptions {
  intervalMs?: number;
}

/** Resumes Runs whose persisted timer wakeAt or WorkItem deadline has elapsed. */
export class WaitWorker {
  private timer?: ReturnType<typeof setInterval>;
  private draining = false;
  private stopped = false;

  constructor(
    private readonly ledger: Pick<Ledger, "dueWaitRuns">,
    private readonly engine: Pick<Engine, "tick">,
    private readonly domainId: string,
    private readonly options: WaitWorkerOptions = {},
  ) {}

  start(): void {
    if (this.timer) return;
    this.timer = setInterval(() => void this.drain().catch(() => undefined), this.options.intervalMs ?? 1_000);
    this.timer.unref?.();
    void this.drain().catch(() => undefined);
  }

  stop(): void {
    this.stopped = true;
    if (this.timer) clearInterval(this.timer);
    this.timer = undefined;
  }

  async drain(now = new Date()): Promise<void> {
    if (this.draining || this.stopped) return;
    this.draining = true;
    try {
      for (const runId of await this.ledger.dueWaitRuns(this.domainId, now)) {
        await this.engine.tick(runId);
      }
    } finally {
      this.draining = false;
    }
  }
}
