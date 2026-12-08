import { BackgroundWorker } from "./background-worker.js";
import { AssignmentWorker } from "./assignment-worker.js";
import { AgentTaskWorker } from "./agent-task-worker.js";
import { AgentMailboxWorker } from "./agent-mailbox-worker.js";
import { WaitWorker } from "./wait-worker.js";
import type { Config, DomainConfig } from "./config.js";
import type { PraxisDomainStore } from "./domain-store.js";
import { Engine } from "./engine.js";
import type { Ledger } from "./ledger.js";
import { OntomatoProvider } from "./provider.js";

export const DOMAIN_HEADER = "x-ontomato-domain-id";

export class DomainRequiredError extends Error {}
export class DomainMismatchError extends Error {}
export class DomainNotConfiguredError extends Error {}

export interface DomainRuntime {
  readonly domainId: string;
  readonly singleSubject: string | null;
  readonly provider: OntomatoProvider;
  readonly engine: Engine;
  readonly assignmentWorker: AssignmentWorker;
  readonly backgroundWorker?: BackgroundWorker;
  readonly agentWorker: AgentTaskWorker;
  readonly mailboxWorker: AgentMailboxWorker;
  readonly waitWorker: WaitWorker;
  readonly revision: number;
}

export interface DomainLookup {
  readonly domainIds: readonly string[];
  readonly defaultDomainId: string | null;
  get(domainId: string): DomainRuntime;
  forRun(runId: string): Promise<string>;
  forStep(stepId: string): Promise<string>;
  resolve(
    header: string | null | undefined,
    refs?: { runId?: string; stepId?: string },
  ): Promise<DomainRuntime>;
}

export interface PraxisDomainsOptions {
  store?: PraxisDomainStore;
  initial?: DomainConfig[];
  refreshMs?: number;
}

/**
 * All domains served by one Praxis process.
 *
 * The ledger schema registry makes every run or step globally resolvable. This class maintains the
 * per-domain provider, engine, and asynchronous assignment worker without keeping any user
 * credentials or cross-request permission caches.
 */
export class PraxisDomains implements DomainLookup {
  private readonly runtimes = new Map<string, DomainRuntime>();
  private readonly managedDomains = new Set<string>();
  private readonly store?: PraxisDomainStore;
  private readonly refreshMs: number;
  private refreshTimer?: ReturnType<typeof setInterval>;
  private started = false;

  constructor(
    private readonly ledger: Ledger,
    private readonly config: Config,
    options: PraxisDomainsOptions = {},
  ) {
    this.store = options.store;
    this.refreshMs = options.refreshMs ?? config.ONTOPRAXIS_DOMAIN_REFRESH_MS;
    for (const domain of options.initial ?? []) this.upsert(domain, 0, false);
  }

  get domainIds(): readonly string[] {
    return [...this.runtimes.keys()];
  }

  get defaultDomainId(): string | null {
    return this.runtimes.size === 1 ? this.domainIds[0]! : null;
  }

  async initialize(legacy?: DomainConfig | null): Promise<void> {
    if (this.store) {
      const active = await this.store.listActive();
      this.reconcile(active);
      if (legacy && !this.runtimes.has(legacy.domainId)) {
        this.upsert(legacy, 0, false);
      }
      return;
    }
    if (legacy && !this.runtimes.has(legacy.domainId)) {
      this.upsert(legacy, 0, false);
    }
  }

  async refresh(): Promise<void> {
    if (!this.store) return;
    const active = await this.store.listActive();
    this.reconcile(active);
  }

  async refreshDomain(domainId: string): Promise<void> {
    if (!this.store) return;
    const record = await this.store.getActive(domainId);
    if (record) {
      this.upsert(record.config, record.revision, true);
      return;
    }
    if (this.managedDomains.delete(domainId)) this.remove(domainId);
  }

  upsert(domain: DomainConfig, revision = 0, managed = true): void {
    const current = this.runtimes.get(domain.domainId);
    if (current && current.revision >= revision) return;
    if (current) {
      current.assignmentWorker.stop();
      current.backgroundWorker?.stop();
      current.agentWorker.stop();
      current.mailboxWorker.stop();
      current.waitWorker.stop();
    }

    const provider = new OntomatoProvider(this.config, domain);
    const engine = new Engine(this.ledger, provider);
    const assignmentWorker = new AssignmentWorker(
      this.ledger,
      provider,
      engine,
      domain.domainId,
    );
    const backgroundWorker = this.config.ONTOPRAXIS_SECRET_KEY
      ? new BackgroundWorker(this.ledger, engine, domain.domainId, this.config.ONTOPRAXIS_SECRET_KEY) : undefined;
    const agentWorker = new AgentTaskWorker(
      this.ledger,
      provider,
      engine,
      domain.domainId,
    );
    const mailboxWorker = new AgentMailboxWorker(
      this.ledger,
      provider,
      domain.domainId,
    );
    const waitWorker = new WaitWorker(
      this.ledger,
      engine,
      provider,
      domain.domainId,
    );
    this.runtimes.set(domain.domainId, {
      domainId: domain.domainId,
      singleSubject: domain.singleSubject,
      provider,
      engine,
      assignmentWorker,
      backgroundWorker,
      agentWorker,
      mailboxWorker,
      waitWorker,
      revision,
    });
    if (managed) this.managedDomains.add(domain.domainId);
    if (this.started) {
      assignmentWorker.start();
      backgroundWorker?.start();
      agentWorker.start();
      mailboxWorker.start();
      waitWorker.start();
    }
  }

  remove(domainId: string): void {
    const runtime = this.runtimes.get(domainId);
    if (runtime) {
      runtime.assignmentWorker.stop();
      runtime.backgroundWorker?.stop();
      runtime.agentWorker.stop();
      runtime.mailboxWorker.stop();
      runtime.waitWorker.stop();
      this.runtimes.delete(domainId);
    }
    this.managedDomains.delete(domainId);
    this.ledger.registry.evict(domainId);
  }

  get(domainId: string): DomainRuntime {
    const runtime = this.runtimes.get(domainId);
    if (!runtime) {
      throw new DomainNotConfiguredError(
        `Domain ${domainId} is not served by this Praxis process`,
      );
    }
    return runtime;
  }

  async forRun(runId: string): Promise<string> {
    const domainId = await this.ledger.registry.domainForRun(runId);
    if (!this.runtimes.has(domainId)) await this.refreshDomain(domainId);
    return this.requireConfigured(domainId);
  }

  async forStep(stepId: string): Promise<string> {
    const domainId = await this.ledger.registry.domainForStep(stepId);
    if (!this.runtimes.has(domainId)) await this.refreshDomain(domainId);
    return this.requireConfigured(domainId);
  }

  /**
   * Resolve a request to exactly one domain.
   *
   * Resource ids win over the header because they are backed by the control-plane index. A
   * conflicting header is rejected rather than ignored, which prevents a caller from reading a
   * run in one domain while presenting credentials intended for another.
   */
  async resolve(
    header: string | null | undefined,
    refs: { runId?: string; stepId?: string } = {},
  ): Promise<DomainRuntime> {
    const declared = header?.trim() || null;
    let indexed: string | null = null;
    if (refs.stepId) indexed = await this.forStep(refs.stepId);
    else if (refs.runId) indexed = await this.forRun(refs.runId);
    if (declared && indexed && declared !== indexed) {
      throw new DomainMismatchError(
        `Domain ${declared} does not own the requested resource (${indexed})`,
      );
    }
    const domainId = indexed ?? declared ?? this.defaultDomainId;
    if (!domainId) {
      throw new DomainRequiredError(
        `Missing ${DOMAIN_HEADER}; multi-domain Praxis requires an explicit domain`,
      );
    }
    if (!this.runtimes.has(domainId)) await this.refreshDomain(domainId);
    return this.get(domainId);
  }

  start(): void {
    if (this.started) return;
    this.started = true;
    for (const runtime of this.runtimes.values()) {
      runtime.assignmentWorker.start();
      runtime.backgroundWorker?.start();
      runtime.agentWorker.start();
      runtime.mailboxWorker.start();
      runtime.waitWorker.start();
    }
    if (this.store) {
      this.refreshTimer = setInterval(() => {
        void this.refresh().catch(() => undefined);
      }, this.refreshMs);
      this.refreshTimer.unref?.();
    }
  }

  stop(): void {
    this.started = false;
    if (this.refreshTimer) clearInterval(this.refreshTimer);
    this.refreshTimer = undefined;
    for (const runtime of this.runtimes.values()) {
      runtime.assignmentWorker.stop();
      runtime.backgroundWorker?.stop();
      runtime.agentWorker.stop();
      runtime.mailboxWorker.stop();
      runtime.waitWorker.stop();
    }
  }

  private reconcile(
    active: Array<{
      domainId: string;
      config: DomainConfig;
      revision: number;
    }>,
  ): void {
    const wanted = new Set(active.map((record) => record.domainId));
    for (const domainId of [...this.managedDomains]) {
      if (!wanted.has(domainId)) this.remove(domainId);
    }
    for (const record of active) {
      this.upsert(record.config, record.revision, true);
    }
  }

  private requireConfigured(domainId: string): string {
    if (!this.runtimes.has(domainId)) {
      throw new DomainNotConfiguredError(
        `Domain ${domainId} owns the resource but is not configured in this Praxis process`,
      );
    }
    return domainId;
  }
}
