import type { DomainRuntime } from "./domains.js";
import type { Ledger } from "./ledger.js";
import type { RunRecord } from "./types.js";

export type WorkflowTerminationCause = "superseded" | "deactivated" | "deleted";

export interface WorkflowTerminationReasonOptions {
  newVersion?: number;
  locale?: string | null;
  defaultLanguage?: string | null;
}

export interface TerminateWorkflowRunsOptions extends WorkflowTerminationReasonOptions {
  cause: WorkflowTerminationCause;
}

export interface TerminateWorkflowRunsResult {
  domainId: string;
  workflowId: string;
  cause: WorkflowTerminationCause;
  newVersion?: number;
  reason: string;
  terminatedCount: number;
  terminatedRunIds: string[];
}

const REASON_CODES: Record<WorkflowTerminationCause, string> = {
  superseded: "workflow_version_superseded",
  deactivated: "workflow_deactivated",
  deleted: "workflow_deleted",
};

/**
 * Single owner of localized workflow lifecycle termination reasons stored in the Praxis ledger.
 */
export function formatWorkflowTerminationReason(
  cause: WorkflowTerminationCause,
  options: WorkflowTerminationReasonOptions = {},
): string {
  const language = (options.locale?.trim() || options.defaultLanguage?.trim() || "zh-CN")
    .toLowerCase();
  const zh = language.startsWith("zh");

  if (cause === "superseded") {
    const version = options.newVersion;
    if (!Number.isInteger(version) || (version ?? 0) < 1) {
      throw new Error("newVersion must be a positive integer when cause is superseded");
    }
    return zh
      ? `流程已发布新版本 v${version}，本实例已终止，请按新版重新发起`
      : `Workflow published new version v${version}; this run has been terminated. Please start a new run on the latest version.`;
  }
  if (cause === "deactivated") {
    return zh
      ? "流程已停用，本实例已终止"
      : "Workflow has been deactivated; this run has been terminated.";
  }
  return zh
    ? "流程已删除，本实例已终止"
    : "Workflow has been deleted; this run has been terminated.";
}

/**
 * Single implementation for ending a Run: cancels the run in the ledger and closes its platform
 * caller registration. The ledger mutation shares the per-run lock with Engine.tick so a tick
 * already in flight cannot write a terminal status after cancellation.
 */
export async function terminateRun(
  ledger: Pick<Ledger, "cancelRun" | "withRunLock">,
  runtime: Pick<DomainRuntime, "provider">,
  runId: string,
  reason: string | null = null,
  details?: Record<string, unknown>,
): Promise<RunRecord> {
  const cancelled = await ledger.withRunLock(runId, () =>
    ledger.cancelRun(runId, reason, details));
  try {
    await runtime.provider.closeRegistration({ runId });
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    console.warn(`Failed to close caller registration for cancelled run ${runId}: ${message}`);
  }
  return cancelled;
}

/**
 * Select active Runs belonging to a workflow and cancel each through {@link terminateRun}.
 */
export async function terminateWorkflowActiveRuns(
  ledger: Pick<Ledger, "listActiveWorkflowRunIds" | "cancelRun" | "withRunLock">,
  runtime: Pick<DomainRuntime, "domainId" | "provider">,
  workflowId: string,
  options: TerminateWorkflowRunsOptions,
): Promise<TerminateWorkflowRunsResult> {
  const reason = formatWorkflowTerminationReason(options.cause, options);
  const runIds = await ledger.listActiveWorkflowRunIds(
    runtime.domainId,
    workflowId,
    options.cause === "superseded"
      ? { supersededByVersion: options.newVersion }
      : undefined,
  );
  const details: Record<string, unknown> = {
    reasonCode: REASON_CODES[options.cause],
    ...(options.cause === "superseded" && options.newVersion !== undefined
      ? { supersededByVersion: options.newVersion }
      : {}),
  };

  const terminatedRunIds: string[] = [];
  for (const runId of runIds) {
    const cancelled = await terminateRun(ledger, runtime, runId, reason, details);
    if (cancelled.status === "cancelled") terminatedRunIds.push(runId);
  }

  return {
    domainId: runtime.domainId,
    workflowId,
    cause: options.cause,
    ...(options.cause === "superseded" && options.newVersion !== undefined
      ? { newVersion: options.newVersion }
      : {}),
    reason,
    terminatedCount: terminatedRunIds.length,
    terminatedRunIds,
  };
}
