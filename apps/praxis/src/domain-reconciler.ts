import { z } from "zod";
import type { DomainProvisioner } from "./domain-provisioner.js";
import type { PraxisDomainStore } from "./domain-store.js";
import type { PraxisDomains } from "./domains.js";

const domainIdsSchema = z.array(z.string().trim().min(1));

export interface DomainReconcilerLogger {
  info(message: string): void;
  warn(message: string): void;
}

export interface StartupDomainReconcilerOptions {
  dataQueryBaseUrl: string | undefined;
  adminToken: string | undefined;
  secretKey: string | undefined;
  store: Pick<PraxisDomainStore, "list">;
  provisioner: Pick<DomainProvisioner, "provision">;
  domains: Pick<PraxisDomains, "refresh">;
  fetchImpl?: typeof fetch;
  logger?: DomainReconcilerLogger;
  initialRetryDelayMs?: number;
  maxRetryDelayMs?: number;
  requestTimeoutMs?: number;
}

export interface ReconcileDomainsResult {
  discovered: string[];
  provisioned: string[];
  skipped: string[];
  failed: Array<{ domainId: string; error: string }>;
}

const DEFAULT_INITIAL_RETRY_DELAY_MS = 1_000;
const DEFAULT_MAX_RETRY_DELAY_MS = 30_000;
const DEFAULT_REQUEST_TIMEOUT_MS = 15_000;

/**
 * Reconciles existing platform domains at Praxis startup by querying data-engine's
 * `/internal/domains/ids` and provisioning any domain that does not yet have an active ledger.
 *
 * Uses the same `DomainProvisioner.provision` function as `PUT /internal/domains/:domainId`,
 * runs asynchronously with backoff retry when data-engine is not ready yet, and never blocks or
 * fails Praxis startup.
 */
export class StartupDomainReconciler {
  private readonly fetchImpl: typeof fetch;
  private readonly logger: DomainReconcilerLogger;
  private readonly initialRetryDelayMs: number;
  private readonly maxRetryDelayMs: number;
  private readonly requestTimeoutMs: number;
  private abortController?: AbortController;
  private retryTimer?: ReturnType<typeof setTimeout>;
  private resolveWait?: () => void;
  private runningPromise: Promise<void> | null = null;
  private stopped = false;

  constructor(private readonly options: StartupDomainReconcilerOptions) {
    this.fetchImpl = options.fetchImpl ?? fetch;
    this.logger = options.logger ?? {
      info: (message) => console.info(message),
      warn: (message) => console.warn(message),
    };
    this.initialRetryDelayMs =
      options.initialRetryDelayMs ?? DEFAULT_INITIAL_RETRY_DELAY_MS;
    this.maxRetryDelayMs =
      options.maxRetryDelayMs ?? DEFAULT_MAX_RETRY_DELAY_MS;
    this.requestTimeoutMs =
      options.requestTimeoutMs ?? DEFAULT_REQUEST_TIMEOUT_MS;
  }

  get enabled(): boolean {
    return Boolean(
      this.options.dataQueryBaseUrl?.trim() &&
        this.options.adminToken?.trim() &&
        this.options.secretKey?.trim(),
    );
  }

  start(): void {
    if (this.runningPromise || this.stopped || !this.enabled) return;
    this.abortController = new AbortController();
    this.runningPromise = this.runLoop().catch((error) => {
      if (this.stopped) return;
      const message = error instanceof Error ? error.message : String(error);
      this.logger.warn(
        `Ontopraxis startup domain reconciliation stopped unexpectedly: ${message}`,
      );
    });
  }

  stop(): void {
    this.stopped = true;
    this.abortController?.abort();
    if (this.retryTimer) {
      clearTimeout(this.retryTimer);
      this.retryTimer = undefined;
    }
    this.resolveWait?.();
    this.resolveWait = undefined;
  }

  async whenDone(): Promise<void> {
    await (this.runningPromise ?? Promise.resolve());
  }

  async reconcileOnce(signal?: AbortSignal): Promise<ReconcileDomainsResult> {
    if (!this.enabled) {
      return { discovered: [], provisioned: [], skipped: [], failed: [] };
    }
    const discovered = await this.fetchPlatformDomainIds(signal);
    const existing = await this.options.store.list();
    const existingById = new Map(existing.map((domain) => [domain.domainId, domain]));

    const provisioned: string[] = [];
    const skipped: string[] = [];
    const failed: Array<{ domainId: string; error: string }> = [];

    for (const domainId of discovered) {
      if (signal?.aborted || this.stopped) break;
      const record = existingById.get(domainId);
      if (record?.status === "active" || record?.status === "disabled") {
        skipped.push(domainId);
        continue;
      }
      try {
        const result = await this.options.provisioner.provision(domainId, {});
        await this.options.domains.refresh();
        provisioned.push(domainId);
        this.logger.info(
          `Ontopraxis startup reconciliation provisioned domain ${domainId} (schema=${result.domain.schemaName})`,
        );
      } catch (error) {
        const message = error instanceof Error ? error.message : String(error);
        failed.push({ domainId, error: message });
        this.logger.warn(
          `Ontopraxis startup reconciliation failed to provision domain ${domainId}: ${message}`,
        );
      }
    }

    return { discovered, provisioned, skipped, failed };
  }

  private async fetchPlatformDomainIds(signal?: AbortSignal): Promise<string[]> {
    const baseUrl = this.options.dataQueryBaseUrl!.trim().replace(/\/+$/, "");
    const adminToken = this.options.adminToken!.trim();
    const requestAbort = new AbortController();
    const onParentAbort = () => requestAbort.abort();
    if (signal) {
      if (signal.aborted) {
        requestAbort.abort();
      } else {
        signal.addEventListener("abort", onParentAbort, { once: true });
      }
    }
    const timeout = setTimeout(() => requestAbort.abort(), this.requestTimeoutMs);
    timeout.unref?.();
    try {
      const response = await this.fetchImpl(`${baseUrl}/internal/domains/ids`, {
        method: "GET",
        headers: {
          "x-ontopraxis-admin-token": adminToken,
          "x-requested-with": "XMLHttpRequest",
        },
        signal: requestAbort.signal,
      });
      if (!response.ok) {
        throw new Error(`GET /internal/domains/ids returned HTTP ${response.status}`);
      }
      const payload = await response.json();
      const parsed = domainIdsSchema.parse(payload);
      return [...new Set(parsed)];
    } finally {
      clearTimeout(timeout);
      signal?.removeEventListener("abort", onParentAbort);
    }
  }

  private async runLoop(): Promise<void> {
    let delayMs = this.initialRetryDelayMs;
    while (!this.stopped) {
      try {
        const result = await this.reconcileOnce(this.abortController?.signal);
        if (this.stopped) return;
        if (result.failed.length === 0) return;
        this.logger.warn(
          `Ontopraxis startup reconciliation left ${result.failed.length} domain(s) unprovisioned; retrying in ${delayMs}ms`,
        );
      } catch (error) {
        if (this.stopped) return;
        const message = error instanceof Error ? error.message : String(error);
        this.logger.warn(
          `Ontopraxis startup domain reconciliation waiting for data-engine (${message}); retrying in ${delayMs}ms`,
        );
      }
      await this.sleep(delayMs);
      delayMs = Math.min(delayMs * 2, this.maxRetryDelayMs);
    }
  }

  private sleep(ms: number): Promise<void> {
    if (this.stopped) return Promise.resolve();
    return new Promise((resolve) => {
      this.resolveWait = resolve;
      this.retryTimer = setTimeout(() => {
        this.retryTimer = undefined;
        this.resolveWait = undefined;
        resolve();
      }, ms);
      this.retryTimer.unref?.();
    });
  }
}
