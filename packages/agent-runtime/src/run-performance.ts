import type { HarnessFact } from "./adapters/contract";
import type { RuntimeRunPerformance } from "@ontomato/contracts/agent-runtime-details";

/** Monotonic runtime observations. Concurrent tool durations overlap and are reported as a sum. */
export class RunPerformance {
  private readonly started: number;
  private prepared: number | null = null;
  private preparationStart: number | null = null;
  private modelStarted: number | null = null;
  private modelMs = 0;
  private modelCalls = 0;
  private incompleteModelCalls = 0;
  private firstOutput: number | null = null;
  private readonly tools = new Map<string, number>();
  private toolMs = 0;
  private toolCalls = 0;
  private waitingStarted: number | null = null;
  private waitingMs = 0;

  constructor(private readonly now: () => number = () => performance.now()) {
    this.started = now();
  }

  preparationStarted() {
    this.preparationStart = this.now();
  }

  preparedForModel() {
    this.prepared = this.now();
  }

  presentationWaiting(waiting: boolean) {
    if (waiting && this.waitingStarted === null) this.waitingStarted = this.now();
    if (!waiting && this.waitingStarted !== null) {
      this.waitingMs += this.now() - this.waitingStarted;
      this.waitingStarted = null;
    }
  }

  fact(fact: HarnessFact) {
    const now = this.now();
    switch (fact.type) {
      case "model_call_start":
        if (this.modelStarted !== null) {
          this.modelMs += now - this.modelStarted;
          this.incompleteModelCalls++;
        }
        this.modelStarted = now;
        this.modelCalls++;
        break;
      case "model_call_end":
        if (this.modelStarted !== null) this.modelMs += now - this.modelStarted;
        this.modelStarted = null;
        break;
      case "text_delta":
      case "thinking_delta":
        if (!fact.delta) break;
        this.firstOutput ??= now;
        break;
      case "tool_call":
      case "text_end":
      case "thinking_end":
        this.firstOutput ??= now;
        break;
      case "tool_start":
        this.tools.set(fact.toolCallId, now);
        this.toolCalls++;
        break;
      case "tool_end": {
        const start = this.tools.get(fact.toolCallId);
        if (start !== undefined) this.toolMs += now - start;
        this.tools.delete(fact.toolCallId);
        break;
      }
    }
  }

  snapshot(): RuntimeRunPerformance {
    const now = this.now();
    const milliseconds = (value: number) => Math.round(Math.max(0, value));
    return {
      elapsedMs: milliseconds(now - this.started),
      queueWaitMs: milliseconds((this.preparationStart ?? now) - this.started),
      preparationMs: this.prepared === null ? null : milliseconds(this.prepared - this.started),
      firstOutputMs: this.firstOutput === null ? null : milliseconds(this.firstOutput - this.started),
      modelMs: this.modelCalls === 0 ? null : milliseconds(this.modelMs + (this.modelStarted === null ? 0 : now - this.modelStarted)),
      modelCalls: this.modelCalls,
      incompleteModelCalls: this.incompleteModelCalls + Number(this.modelStarted !== null),
      toolMs: milliseconds(this.toolMs + [...this.tools.values()].reduce((sum, start) => sum + now - start, 0)),
      toolCalls: this.toolCalls,
      incompleteToolCalls: this.tools.size,
      presentationWaitMs: milliseconds(this.waitingMs + (this.waitingStarted === null ? 0 : now - this.waitingStarted)),
    };
  }
}
