import { z } from "zod";
import { runtimeJsonObjectSchema, type RuntimeJsonObject } from "@ontomato/contracts/agent-runtime-values";
import { HttpError } from "../../utils/errors";
import { ownerEnvelopeSchema, ownerGet, type DataQueryOperationHost as Host } from "../product-panels/data-query-operations";

type ReExplainJobOutcome =
  | { kind: "success"; data: RuntimeJsonObject }
  | { kind: "failure"; code: string; message: string };

export const reExplainInputSchema = z.object({
  missingOnly: z.boolean().optional(),
}).strict();
const reExplainFailureSchema = z.object({
  id: z.string().optional(),
  name: z.string().optional(),
  operation: z.string().optional(),
  message: z.string().optional(),
}).passthrough();
export const reExplainResultSchema = z.object({
  jobId: z.string().min(1),
  status: z.string().min(1),
  succeeded: z.number().optional(),
  failed: z.number().optional(),
  failures: z.array(reExplainFailureSchema).optional(),
}).passthrough();

/**
 * Polling cadence for async re-explain jobs (overridable in unit tests).
 * `timeoutMs` defaults to `null` because timeout and retry budgets are owned solely by the model
 * gateway and the Java job owner's stale-job lifecycle — polling never truncates a running job early.
 */
export const reExplainPollOptions: { intervalMs: number; timeoutMs: number | null } = {
  intervalMs: 500,
  timeoutMs: null,
};

function delay(ms: number): Promise<void> {
  if (ms <= 0) return Promise.resolve();
  return new Promise((resolve) => setTimeout(resolve, ms));
}

export async function pollReExplainJob(
  host: Host,
  initial: z.infer<typeof reExplainResultSchema>,
  options: {
    targetPrimaryKey?: string;
    timeoutCode: string;
    timeoutMessage: string;
    failedCode: string;
    failedMessage: string;
    interruptedCode: string;
    interruptedMessage: string;
  },
): Promise<ReExplainJobOutcome> {
  let job = initial;
  const startedAt = Date.now();
  while (job.status === "running" || job.status === "queued") {
    if (reExplainPollOptions.timeoutMs !== null && Date.now() - startedAt >= reExplainPollOptions.timeoutMs) {
      throw new HttpError(504, options.timeoutMessage, options.timeoutCode);
    }
    await delay(reExplainPollOptions.intervalMs);
    const statusEnvelope = await ownerGet(
      host,
      `/function/reExplain/${encodeURIComponent(job.jobId)}`,
      ownerEnvelopeSchema,
    );
    if (!statusEnvelope.success) {
      throw new HttpError(
        502,
        statusEnvelope.message ?? "Failed to read re-explain job status",
        options.failedCode,
      );
    }
    job = reExplainResultSchema.parse(statusEnvelope.data);
  }
  const failures = job.failures ?? [];
  const targetFailure = (options.targetPrimaryKey
    ? failures.find((entry) => entry.id === options.targetPrimaryKey)
    : undefined) ?? failures[0];
  if (targetFailure || (job.failed ?? 0) > 0 || job.status === "failed") {
    return {
      kind: "failure",
      code: options.failedCode,
      message: targetFailure?.message || options.failedMessage,
    };
  }
  if (job.status === "interrupted" && (job.succeeded ?? 0) === 0) {
    return {
      kind: "failure",
      code: options.interruptedCode,
      message: options.interruptedMessage,
    };
  }
  const data = runtimeJsonObjectSchema.parse(job);
  return {
    kind: "success",
    data,
  };
}
