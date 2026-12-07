import { randomUUID } from "node:crypto";
import type { Ledger } from "./ledger.js";
import type { Engine, ActorCredential } from "./engine.js";
import { openJson } from "./secret-box.js";

/** Durable, leased Run Ledger execution with encrypted caller delegation and live Action admission. */
export class BackgroundWorker {
  private timer?: ReturnType<typeof setInterval>;
  private draining = false;
  private stopped = false;
  constructor(private readonly ledger: Ledger, private readonly engine: Engine,
    private readonly domainId: string, private readonly secret: string) {}
  start() {
    if (this.timer) return;
    this.timer = setInterval(() => void this.drain().catch(() => undefined), 2000);
    this.timer.unref?.();
    void this.drain().catch(() => undefined);
  }
  stop() { this.stopped = true; if (this.timer) clearInterval(this.timer); this.timer = undefined; }
  async drain() {
    if (this.draining || this.stopped) return;
    this.draining = true;
    try {
      for (;;) {
        if (this.stopped) return;
        const lease = randomUUID();
        const job = await this.ledger.claimBackground(this.domainId, lease);
        if (!job) return;
        const heartbeat = setInterval(() => void this.ledger.renewBackground(job.id, lease).catch(() => undefined), 15000);
        heartbeat.unref?.();
        try {
          const actor = openJson<ActorCredential>(job.credential, this.secret);
          await this.engine.tick(job.id, actor);
        } catch (error) {
          await this.ledger.failRun(job.id, error instanceof Error ? error.message : String(error));
        } finally {
          clearInterval(heartbeat);
          await this.ledger.finishBackground(job.id, lease);
        }
      }
    } finally { this.draining = false; }
  }
}
