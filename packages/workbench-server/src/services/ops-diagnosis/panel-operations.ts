import { workbenchManagement, type WorkbenchManagementOperation } from "@ontomato/contracts/workbench-management";
import { assertManagement } from "../../identity/management";
import fs from "node:fs";
import path from "node:path";
import AdmZip from "adm-zip";
import { v5 as uuidv5 } from "uuid";
import { z } from "zod";
import { runtimeIdSchema, type RuntimeJsonValue } from "@ontomato/contracts/agent-runtime-values";
import { panelDownloadReceiptSchema } from "@ontomato/contracts/panel-download";
import { panelFormTargetSchema } from "@ontomato/contracts/panel-manifest";
import { panelFormSaveInputSchema } from "@ontomato/contracts/panel-projection";
import {
  panelReadOperationInputSchema,
  panelReadOperationSectionsResultSchema,
  type PanelReadOperationRecordCell,
  type PanelReadOperationRecordColumn,
} from "@ontomato/contracts/panel-operations";
import {
  AGENT_DEFINITION, AGENT_SESSION,
  DIAGNOSE_AGENT_SESSION_TURN,
  DIAGNOSE_FEEDBACK,
  AUTOTEST_CASE_ARTIFACT,
  AUTOTEST_CASE_SET,
  AUTOTEST_RUN,
  BUILD_TURN_EVIDENCE,
  DELETE_AUTOTEST_RUN,
  DELETE_TURN_EVIDENCE,
  DOWNLOAD_AUTOTEST_CASE_ARTIFACT,
  DOWNLOAD_AUTOTEST_RUN,
  DOWNLOAD_TURN_EVIDENCE,
  DSL_QUERY,
  EXECUTE_DSL_QUERY,
  FEEDBACK_RECORD,
  KEEP_AUTOTEST_RUN,
  KEEP_TURN_EVIDENCE,
  REFRESH_TURN_EVIDENCE,
  START_AUTOTEST_RUN,
  STOP_AUTOTEST_RUN,
  TURN_EVIDENCE,
  UNKEEP_AUTOTEST_RUN,
  UNKEEP_TURN_EVIDENCE,
} from "@ontomato/contracts/platform-object-types";
import { tForLocale } from "../../i18n";
import {
  codeRefusal,
  defaultDraftInput,
  describeSchemaFields,
  doneMessage,
  draftTargetSchema,
  inspectImpact,
  runWithHttpRefusal,
  selectedTargetSchema,
  targetIdentity,
} from "../product-panels/local-operations";
import type { PanelOwnerReceipt } from "../product-panels/owner-operation";
import { parseTurnKey } from "../../logging/log-context";
import { executeDslViaBackend, hasDslExecutionError } from "../data-query/dsl-executor";
import { autotestConfig } from "../../platform/diagnosis/autotest/config";
import {
  deleteRun,
  hasActiveRunArtifactWrites,
  isAutotestResultId,
  loadRunMeta,
  loadRunMetaForDomain,
} from "../../platform/diagnosis/autotest/results/store";
import { launchAutotestRun } from "../../platform/diagnosis/autotest/runner/launch-run";
import { getActiveRun, isRunActive, stopRun } from "../../platform/diagnosis/autotest/runner/run-controller";
import {
  clearArtifactRetentionBestEffort,
  getArtifactRetentionSnapshot,
  setArtifactKept,
} from "../../platform/diagnosis/observe/artifact-retention/store";
import { hasArtifactRetention } from "../../platform/diagnosis/observe/artifact-retention/types";
import {
  addDirToZip,
  createWorkspaceZip,
  loadManifestAtArtifactDir,
  resolveCaseArtifactDir,
} from "../../platform/diagnosis/observe/workspaces/artifact-file";
import { assistantEvidenceReader } from "../../platform/diagnosis/observe/workspaces/assistant-source";
import { buildTurnWorkspace } from "../../platform/diagnosis/observe/workspaces/builder";
import { deleteWorkspace, isWorkspaceId, loadManifest } from "../../platform/diagnosis/observe/workspaces/store";
import { HttpError } from "../../utils/errors";
import { assistantStore } from "../assistant/store";
import type { ObjectVisibilityRange } from "../product-governance/authorization";
import { agentInVisibilityRange } from "../assistant/authorization";
import { opsDiagnosisPath } from "../applications/builtins";
import { APPLICATION_NAVIGATION_READ, applicationNavigationFactsSchema } from "../product-panels/application-catalogue";
import { requirePanelEntry } from "../product-panels/application-use";
import { sendSessionMessage, sessionAction, type SessionUnknownOutcome } from "../assistant/session-operation-owner";
import { readyPayload } from "../product-panels/registered-data-read";
import type {
  PanelImpactInspector,
  PanelOperationActor,
  PanelOperationAvailability,
  PanelOperationAvailabilityTarget,
  PanelOperationFactsRead,
  PanelOperationHost,
  PanelReadServerOperation,
  PanelRecordTarget,
  PanelServerOperation,
} from "../product-panels/server-operations";
import {
  defaultAutotestJudgment,
  parseAutotestCaseArtifactKey,
  validateAutotestRunDraft,
} from "./autotest-panel-reads";
import { requireDslQueryAccess } from "./panel-reads";
import { resolveDiagnosisEvidence } from "./evidence";
import { selectFeedbackRows } from "../admin/feedback-store";

const emptySchema = z.object({}).strict();

const startAutotestRunSaveInputSchema = panelFormSaveInputSchema.omit({ revision: true }).strict();
const autotestRunActionResultSchema = z.object({
  runId: z.string().min(1),
  status: z.string().min(1),
}).strict();

const buildTurnInputSchema = z.object({
  turnKey: z.string().trim().min(1),
}).strict();

const buildTurnResultSchema = z.object({
  turnKey: z.string().min(1),
}).strict();

function sanitizeDownloadBase(raw: string, fallback: string): string {
  const cleaned = raw.replace(/[^a-zA-Z0-9._-]+/g, "_").replace(/^\.+/, "").slice(0, 120);
  return cleaned || fallback;
}

async function verifyOwnedTurn(operation: WorkbenchManagementOperation, host: PanelOperationHost, turnKey: string): Promise<{ domainId: string }> {
  const { owner, credentials } = host.executor;
  await assertManagement(operation, owner, credentials);
  const { domainId } = owner;
  if (!parseTurnKey(turnKey)) throw new HttpError(400, tForLocale(host.locale, "panels.ops.errors.invalidTurnKey"));
  const manifest = loadManifest(turnKey);
  if (!manifest || manifest.domainId !== domainId) {
    throw new HttpError(404, tForLocale(host.locale, "panels.ops.errors.turnWorkspaceNotFound"));
  }
  return { domainId };
}

async function verifyOwnedRun(operation: WorkbenchManagementOperation, host: PanelOperationHost, runId: string): Promise<{ domainId: string; status: string }> {
  const { owner, credentials } = host.executor;
  await assertManagement(operation, owner, credentials);
  const { domainId } = owner;
  if (!isAutotestResultId(runId)) throw new HttpError(400, tForLocale(host.locale, "panels.ops.errors.invalidRunId"));
  const meta = loadRunMeta(runId);
  if (!meta || meta.domainId !== domainId) {
    throw new HttpError(404, tForLocale(host.locale, "panels.ops.errors.testRunNotFound"));
  }
  return { domainId, status: meta.status };
}

async function turnLabel(host: PanelOperationHost, target: PanelRecordTarget): Promise<string> {
  const manifest = loadManifest(target.primaryKey);
  if (manifest && manifest.domainId === host.initiator.owner.domainId) {
    return manifest.question?.replace(/\s+/g, " ").trim() || manifest.turnKey || target.primaryKey;
  }
  return target.primaryKey;
}

async function runLabel(host: PanelOperationHost, target: PanelRecordTarget): Promise<string> {
  if (!isAutotestResultId(target.primaryKey)) return target.primaryKey;
  const meta = loadRunMetaForDomain(target.primaryKey, host.initiator.owner.domainId);
  return meta ? meta.caseSetName || meta.runId : target.primaryKey;
}

const inspectTurnDeletion: PanelImpactInspector["inspect"] = async (host, calls) => {
  const target = calls[0]!.target as PanelRecordTarget;
  await assertManagement(workbenchManagement.opsTurnEvidenceDelete, host.initiator.owner, host.initiator.credentials);
  const label = await turnLabel(host, target);
  return {
    summary: tForLocale(host.locale, "panels.ops.confirmDeleteTurn", { id: label }),
    objects: [{ target: { objectType: TURN_EVIDENCE, primaryKey: target.primaryKey }, label }],
    total: 1,
  };
};

const inspectRunDeletion: PanelImpactInspector["inspect"] = async (host, calls) => {
  const target = calls[0]!.target as PanelRecordTarget;
  await assertManagement(workbenchManagement.opsRunsDelete, host.initiator.owner, host.initiator.credentials);
  const label = await runLabel(host, target);
  return {
    summary: tForLocale(host.locale, "panels.ops.confirmDeleteRun", { id: label }),
    objects: [{ target: { objectType: AUTOTEST_RUN, primaryKey: target.primaryKey }, label }],
    total: 1,
  };
};

function retentionUnavailableReason(locale: string | undefined, currentlyKept: boolean, wantKept: boolean) {
  if (wantKept === currentlyKept) {
    return { reason: tForLocale(locale, wantKept ? "panels.ops.alreadyKept" : "panels.ops.notKept") };
  }
}

function visibleTurnManifest(domainId: string, turnKey: string) {
  const manifest = loadManifest(turnKey);
  return manifest?.domainId === domainId ? manifest : undefined;
}

function downloadUnavailableReason(locale: string | undefined, hasEvidence: boolean) {
  if (!hasEvidence) return { reason: tForLocale(locale, "panels.ops.errors.noEvidenceToDownload") };
}

function caseArtifactHasEvidence(domainId: string, { runId, caseId }: ReturnType<typeof parseAutotestCaseArtifactKey>) {
  const meta = loadRunMeta(runId);
  if (!meta || meta.domainId !== domainId) return undefined;
  const artifactDir = resolveCaseArtifactDir(autotestConfig.dataDir, runId, caseId);
  return artifactDir !== null && Boolean(loadManifestAtArtifactDir(artifactDir, "")?.evidence);
}

/** The management gate of a turn's or a run's records, which their operations pass before Node reads their files. */
function managementGate(type: string, operation: WorkbenchManagementOperation): PanelOperationFactsRead<string> {
  return {
    reads: [{ call: { type, name: "record", parameters: {} } }],
    facts: ([result]) => z.literal(operation.id).parse(readyPayload(result!).payload),
  };
}

function turnKey(target: PanelOperationAvailabilityTarget, locale?: string) {
  const id = target!.primaryKey;
  if (!parseTurnKey(id) || !isWorkspaceId(id)) throw new HttpError(400, tForLocale(locale, "panels.ops.errors.invalidTurnKey"));
  return id;
}

/** The run in the reader's domain; one outside it is not found. */
function domainRun(target: PanelOperationAvailabilityTarget, domainId: string, locale?: string) {
  const id = target!.primaryKey;
  if (!isAutotestResultId(id)) throw new HttpError(400, tForLocale(locale, "panels.ops.errors.invalidRunId"));
  const meta = loadRunMetaForDomain(id, domainId);
  if (!meta) throw new HttpError(403, tForLocale(locale, "panels.ops.errors.runNotFound"));
  return meta;
}

/** Keeping wants a turn not kept yet, releasing one kept; a turn outside the reader's domain is not found. */
function turnRetentionAvailability(wantKept: boolean): PanelOperationAvailability<string, boolean | undefined> {
  return {
    shared: managementGate(TURN_EVIDENCE, workbenchManagement.opsTurnEvidenceRead),
    async local(targets, { owner, locale }) {
      const keys = targets.map(target => turnKey(target, locale));
      const visible = keys.map(key => visibleTurnManifest(owner.domainId, key) !== undefined);
      const kept = visible.some(Boolean) ? await getArtifactRetentionSnapshot() : [];
      return keys.map((key, index) => visible[index] ? hasArtifactRetention(kept, "turn-workspace", key) : undefined);
    },
    row: row => row.fields.kept as boolean,
    refuse: ({ facts: kept, locale }) => kept === undefined
      ? { reason: tForLocale(locale, "panels.ops.errors.turnWorkspaceNotFound") } : retentionUnavailableReason(locale, kept, wantKept),
  };
}

function runRetentionAvailability(wantKept: boolean): PanelOperationAvailability<string, boolean> {
  return {
    shared: managementGate(AUTOTEST_RUN, workbenchManagement.opsRunsRead),
    async local(targets, { owner, locale }) {
      const runs = targets.map(target => domainRun(target, owner.domainId, locale));
      const kept = await getArtifactRetentionSnapshot();
      return runs.map(({ runId }) => hasArtifactRetention(kept, "autotest-run", runId));
    },
    row: row => row.fields.kept as boolean,
    refuse: ({ facts: kept, locale }) => retentionUnavailableReason(locale, kept, wantKept),
  };
}

/** Starting a new test run is unavailable while another run or chained round is active. */
const runStartAvailability: PanelOperationAvailability<string, boolean> = {
  shared: managementGate(AUTOTEST_RUN, workbenchManagement.opsRunsRead),
  local: targets => targets.map(() => isRunActive()),
  refuse: ({ facts: active, locale }) =>
    active ? { reason: tForLocale(locale, "panels.ops.testRun.errors.runAlreadyActive") } : undefined,
};

/** Stopping a run is available only while that run is actively running in the caller's domain. */
const runStopAvailability: PanelOperationAvailability<string, boolean> = {
  shared: managementGate(AUTOTEST_RUN, workbenchManagement.opsRunsRead),
  local: (targets, { owner }) => targets.map((target) => {
    const active = getActiveRun();
    return Boolean(
      target
      && active
      && active.runId === target.primaryKey
      && active.domainId === owner.domainId
      && active.status === "running",
    );
  }),
  refuse: ({ facts: running, locale }) =>
    running ? undefined : { reason: tForLocale(locale, "panels.ops.testRun.errors.notRunning") },
};

/** A run still running or writing artifacts cannot be deleted. */
const runDeleteAvailability: PanelOperationAvailability<string, string> = {
  shared: managementGate(AUTOTEST_RUN, workbenchManagement.opsRunsRead),
  local: (targets, { owner, locale }) => targets.map(target => domainRun(target, owner.domainId, locale).status),
  row: row => row.fields.status as string,
  refuse: ({ facts: status, target, locale }) =>
    isRunBusy(target!.primaryKey, status) ? { reason: tForLocale(locale, "panels.ops.errors.runBusy") } : undefined,
};

/** A turn downloads only with evidence; one outside the reader's domain is not found. */
const turnDownloadAvailability: PanelOperationAvailability<string, boolean | undefined> = {
  shared: managementGate(TURN_EVIDENCE, workbenchManagement.opsTurnEvidenceRead),
  local: (targets, { owner, locale }) => targets.map(target => {
    const manifest = visibleTurnManifest(owner.domainId, turnKey(target, locale));
    return manifest && Boolean(manifest.evidence);
  }),
  refuse: ({ facts: hasEvidence, locale }) => hasEvidence === undefined
    ? { reason: tForLocale(locale, "panels.ops.errors.turnWorkspaceNotFound") } : downloadUnavailableReason(locale, hasEvidence),
};

const caseArtifactDownloadAvailability: PanelOperationAvailability<string, boolean | undefined> = {
  shared: managementGate(AUTOTEST_CASE_ARTIFACT, workbenchManagement.opsRunsRead),
  local: (targets, { owner, locale }) => targets.map(target => {
    const message = tForLocale(locale, "panels.ops.errors.invalidCaseArtifactKey");
    const key = parseAutotestCaseArtifactKey(target!.primaryKey, message);
    if (!isAutotestResultId(key.runId)) throw new HttpError(400, message);
    return caseArtifactHasEvidence(owner.domainId, key);
  }),
  refuse: ({ facts: hasEvidence, locale }) => hasEvidence === undefined
    ? { reason: tForLocale(locale, "panels.ops.errors.testRunNotFound") } : downloadUnavailableReason(locale, hasEvidence),
};

function isRunBusy(runId: string, status?: string): boolean {
  return getActiveRun()?.runId === runId || status === "running" || status === "stopping" || hasActiveRunArtifactWrites(runId);
}

const diagnosisTurnInput = z.object({ runId: runtimeIdSchema }).strict();

const diagnosisTurnResult = z.object({ sessionId: runtimeIdSchema }).strict();
/**
 * Who may open a quality diagnosis of one run, wherever it starts (a reply's wrench, a feedback record): the reader can
 * enter the diagnosis conversation entry, and the domain's diagnosis agent is enabled and within the reader's use range.
 */
const turnDiagnosisEntry: PanelOperationFactsRead<{ entry: boolean; use: ObjectVisibilityRange }> = {
  reads: [{ call: APPLICATION_NAVIGATION_READ, visibleKinds: [{ kind: "AGENT", verbs: ["USE"] }] }],
  facts([result]) {
    const { payload, visibility } = readyPayload(result!);
    const entry = applicationNavigationFactsSchema.parse(payload)
      .some(app => app.id === "operations" && app.entryPaths?.includes(opsDiagnosisPath));
    const use = visibility?.AGENT?.USE;
    if (!use) throw new HttpError(502, "Missing AGENT/USE visibility for turn diagnosis", "PANEL_READ_OWNER_RESPONSE_INVALID");
    return { entry, use };
  },
};

async function canStartTurnDiagnosis(domainId: string, shared: { entry: boolean; use: ObjectVisibilityRange }) {
  const doctor = await assistantStore.opsDiagnosis(domainId);
  return Boolean(shared.entry && doctor?.enabled && agentInVisibilityRange(doctor, shared.use, domainId));
}

const turnDiagnosisRefusal: PanelOperationAvailability<unknown, boolean>["refuse"] = ({ facts, locale }) =>
  facts ? undefined : { reason: tForLocale(locale, "panels.ops.turnDiagnosisUnavailable") };

const diagnosisTurnAvailability: PanelOperationAvailability<{ entry: boolean; use: ObjectVisibilityRange }, boolean> = {
  shared: turnDiagnosisEntry,
  async local(targets, { owner }, shared) {
    const canUse = await canStartTurnDiagnosis(owner.domainId, shared);
    const { assistantService } = await import("../assistant/service");
    const readable = await assistantService.readableSessions(owner, targets.flatMap(t => t ? [t.primaryKey] : []));
    return targets.map(target => Boolean(canUse && target && readable.has(target.primaryKey)));
  },
  refuse: turnDiagnosisRefusal,
};

async function diagnoseTurn(host: PanelOperationHost, { primaryKey: sessionId }: PanelRecordTarget,
  input: Record<string, unknown>, intentId: string): Promise<PanelOwnerReceipt | SessionUnknownOutcome> {
  const { runId } = input as z.infer<typeof diagnosisTurnInput>;
  const { assistantService } = await import("../assistant/service");
  await assistantService.ownRun(sessionId, runId, host.executor.owner);
  return startTurnDiagnosis(host, { sessionId, runId }, intentId);
}

/**
 * Opens a quality diagnosis of one run: a new session of the domain's diagnosis agent whose first message names the
 * run. The runtime admits sessions and runs under one key space, so, as in a scheduled diagnosis, the first run keeps
 * the intent's ID and the session's is derived from it: each write has its own key, and a repeated dispatch neither
 * creates nor sends twice.
 */
async function startTurnDiagnosis(
  host: PanelOperationHost, { sessionId, runId }: { sessionId: string; runId: string }, intentId: string,
) {
  const { owner, credentials } = host.executor;
  await requirePanelEntry(credentials, { applicationId: "operations", useId: "ops-diagnosis" }, owner);
  const doctor = await assistantStore.opsDiagnosis(owner.domainId);
  if (!doctor) throw new HttpError(404, tForLocale(host.locale, "panels.ops.turnDiagnosisUnavailable"), "NOT_FOUND");
  const { createPanelAgentSession } = await import("../assistant/definition-operation-owner");
  const created = await createPanelAgentSession(host, { kind: "object", objectType: AGENT_DEFINITION, primaryKey: doctor.id }, {},
    intentId, uuidv5("turn-diagnosis-session", intentId));
  if (created.kind !== "success") return created;
  const diagnosis = { kind: "object" as const, objectType: AGENT_SESSION, primaryKey: created.data.sessionId };
  const message = tForLocale(host.locale, "panels.ops.diagnoseTurnPrefill", { sessionId, runId });
  const sent = await sendSessionMessage(host, diagnosis, { message }, intentId);
  return sent.kind === "success" ? created : sent;
}

/** The feedback record as the actor may read it; one outside the actor's domain is not found. */
async function readableFeedback({ owner, credentials }: PanelOperationActor, feedbackId: string, locale?: string) {
  await assertManagement(workbenchManagement.feedbackRead, owner, credentials);
  const [row] = (await selectFeedbackRows({ domainId: owner.domainId, feedbackId, all: true, viewer: credentials })).rows;
  if (!row) throw new HttpError(404, tForLocale(locale, "panels.ops.errors.feedbackNotFound"), "NOT_FOUND");
  return row;
}

async function feedbackLabel(host: PanelOperationHost, { primaryKey }: PanelRecordTarget) {
  const row = await readableFeedback(host.initiator, primaryKey, host.locale);
  return row.turnKey || row.id;
}

// The rated answer can belong to someone else. Resolve it with the executor's existing evidence permission.
const feedbackDiagnosisAvailability: PanelOperationAvailability<{ entry: boolean; use: ObjectVisibilityRange; evidence: boolean }, boolean> = {
  shared: {
    reads: [...turnDiagnosisEntry.reads, { call: { type: FEEDBACK_RECORD, name: "diagnosisAccess", parameters: {} } }],
    async facts([entry, evidence]) {
      return { ...await turnDiagnosisEntry.facts([entry!]), evidence: z.boolean().parse(readyPayload(evidence!).payload) };
    },
  },
  async local(targets, { owner }, shared) {
    const canUse = shared.evidence && await canStartTurnDiagnosis(owner.domainId, shared);
    return targets.map(() => canUse);
  },
  refuse: turnDiagnosisRefusal,
};

async function diagnoseFeedback(host: PanelOperationHost, { primaryKey }: PanelRecordTarget,
  _input: Record<string, unknown>, intentId: string): Promise<PanelOwnerReceipt | SessionUnknownOutcome> {
  const { owner, credentials } = host.executor;
  const row = await readableFeedback(host.executor, primaryKey, host.locale);
  const run = { sessionId: row.threadId!, runId: row.runId };
  await assertManagement(workbenchManagement.opsEvidenceRead, owner, credentials);
  await resolveDiagnosisEvidence({ kind: "assistant-run", ...run }, { ...owner, ...credentials });
  return startTurnDiagnosis(host, run, intentId);
}

async function startAutotest(host: PanelOperationHost,
  input: Record<string, unknown>): Promise<PanelOwnerReceipt> {
  const { owner, credentials } = host.executor;
  await assertManagement(workbenchManagement.opsRunsStart, owner, credentials);
  const { values } = input as z.infer<typeof startAutotestRunSaveInputSchema>;
  const evaluated = validateAutotestRunDraft(values, host.locale, { requireRequiredInputs: true });
  if (evaluated.errors.length > 0) {
    return {
      kind: "refusal",
      code: "INVALID_AUTOTEST_RUN",
      message: evaluated.errors[0]!.message,
      errors: evaluated.errors,
    };
  }
  const { draft } = evaluated;
  const fallbackJudgment = defaultAutotestJudgment(host.locale);
  const temporaryCaseSet = draft.mode === "temporary";
  const temporaryCases = temporaryCaseSet
    ? Array.from({ length: draft.repeatCount }, (_, index) => ({
        caseId: `temp-${index + 1}`,
        question: draft.question,
        ...(draft.expectedAnswer.trim() ? { expectedAnswer: draft.expectedAnswer.trim() } : {}),
        ...(draft.expectedLogic.trim() ? { expectedLogic: draft.expectedLogic.trim() } : {}),
        judgment: draft.judgment.trim() || fallbackJudgment,
      }))
    : undefined;

  const meta = await launchAutotestRun({
    domainId: owner.domainId,
    userId: owner.userId,
    token: credentials.token,
    apiKey: credentials.apiKey,
    locale: host.locale,
    caseSetId: draft.mode === "caseset" ? draft.caseSetId : undefined,
    temporaryCases,
    concurrency: draft.concurrency,
    rounds: draft.rounds,
    caseTimeoutSeconds: draft.caseTimeoutSeconds,
    assertImportAccess: () =>
      assertManagement(workbenchManagement.opsCaseSetsImport, owner, credentials),
  });

  return { kind: "success", data: { runId: meta.runId, status: meta.status, temporaryCaseSet } };
}

function describeDslTable(locale?: string) {
  return {
    id: "table",
    label: tForLocale(locale, "panels.ops.dsl.dataTable"),
    emptyText: tForLocale(locale, "panels.ops.dsl.noData"),
    kind: "records",
  } as const;
}

/** Extract MQL statements from a normalized `/dsl/executeV1` response. */
export function extractDslMqlText(payload: unknown): string {
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
    return "";
  }
  const data = (payload as Record<string, unknown>).data;
  if (!Array.isArray(data) || data.length === 0) return "";
  const first = data[0];
  if (!first || typeof first !== "object" || Array.isArray(first)) return "";
  const mqls = (first as Record<string, unknown>).mqls;
  return Array.isArray(mqls) ? mqls.join("\n\n") : "";
}

function describeDslMqlSection(locale?: string) {
  return {
    id: "mql",
    label: tForLocale(locale, "panels.ops.dsl.mqlStatement"),
    kind: "code",
    language: "javascript",
    emptyText: tForLocale(locale, "panels.ops.dsl.noMql"),
  } as const;
}

function describeDslRawResponse(locale?: string) {
  return {
    id: "raw",
    label: tForLocale(locale, "panels.ops.dsl.rawResponse"),
    emptyText: tForLocale(locale, "panels.ops.dsl.noResponse"),
    kind: "json",
  } as const;
}

function parseDslDraftObject(raw: unknown, locale?: string): Record<string, unknown> {
  let candidate: unknown = raw;
  if (typeof candidate === "string") {
    const trimmed = candidate.trim();
    if (!trimmed) {
      throw new HttpError(422, tForLocale(locale, "panels.ops.dsl.emptyInput"), "INVALID_DSL_QUERY");
    }
    try {
      candidate = JSON.parse(trimmed);
    } catch (error) {
      const detail = error instanceof Error ? error.message : String(error);
      throw new HttpError(
        422,
        tForLocale(locale, "panels.ops.dsl.invalidJson", { message: detail }),
        "INVALID_DSL_QUERY",
      );
    }
  }
  const unwrapped = Array.isArray(candidate) ? candidate[0] : candidate;
  if (!unwrapped || typeof unwrapped !== "object" || Array.isArray(unwrapped)) {
    throw new HttpError(422, tForLocale(locale, "panels.ops.dsl.mustBeObject"), "INVALID_DSL_QUERY");
  }
  return unwrapped as Record<string, unknown>;
}

function toRecordCell(value: unknown): PanelReadOperationRecordCell {
  if (value === null || value === undefined) return null;
  if (typeof value === "string" || typeof value === "boolean") return value;
  if (typeof value === "number") return Number.isFinite(value) ? value : String(value);
  try {
    return JSON.stringify(value);
  } catch {
    return String(value);
  }
}

function extractDslAnswerTable(payload: unknown): {
  columns: PanelReadOperationRecordColumn[];
  rows: Record<string, PanelReadOperationRecordCell>[];
} {
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
    return { columns: [], rows: [] };
  }
  const data = (payload as Record<string, unknown>).data;
  if (!Array.isArray(data) || data.length === 0) return { columns: [], rows: [] };
  const first = data[0];
  if (!first || typeof first !== "object" || Array.isArray(first)) return { columns: [], rows: [] };
  const answer = (first as Record<string, unknown>).answer;
  if (!Array.isArray(answer) || answer.length === 0) return { columns: [], rows: [] };

  const columnKeys: string[] = [];
  const seen = new Set<string>();
  const objectRows: Record<string, unknown>[] = [];
  for (const item of answer) {
    if (!item || typeof item !== "object" || Array.isArray(item)) continue;
    const record = item as Record<string, unknown>;
    objectRows.push(record);
    for (const key of Object.keys(record)) {
      if (seen.has(key)) continue;
      seen.add(key);
      columnKeys.push(key);
    }
  }
  const columns: PanelReadOperationRecordColumn[] = columnKeys.map((key) => ({ key, label: key }));
  const rows = objectRows.map((record) => {
    const row: Record<string, PanelReadOperationRecordCell> = {};
    for (const key of columnKeys) {
      row[key] = toRecordCell(record[key]);
    }
    return row;
  });
  return { columns, rows };
}

function toSafeRuntimeJsonValue(value: unknown): RuntimeJsonValue {
  if (value === undefined) return null;
  try {
    return JSON.parse(JSON.stringify(value)) as RuntimeJsonValue;
  } catch {
    return String(value);
  }
}

const downloadTurn: PanelReadServerOperation["execute"] = async (host, call) => {
  const { primaryKey } = call.target as PanelRecordTarget;
  await verifyOwnedTurn(workbenchManagement.opsTurnEvidenceRead, host, primaryKey);
  const buffer = createWorkspaceZip(primaryKey);
  if (!buffer) {
    throw new HttpError(409, tForLocale(host.locale, "panels.ops.errors.noEvidenceToDownload"), "NO_EVIDENCE");
  }
  return {
    kind: "file",
    bytes: new Uint8Array(buffer),
    mime: "application/zip",
    suggestedName: `${sanitizeDownloadBase(primaryKey, "turn-evidence")}.zip`,
  };
};

const downloadRun: PanelReadServerOperation["execute"] = async (host, call) => {
  const { primaryKey } = call.target as PanelRecordTarget;
  await verifyOwnedRun(workbenchManagement.opsRunsRead, host, primaryKey);
  const runDir = path.join(autotestConfig.dataDir, "runs", primaryKey);
  if (!fs.existsSync(runDir)) {
    throw new HttpError(404, tForLocale(host.locale, "panels.ops.errors.runArtifactsNotFound"));
  }
  const zip = new AdmZip();
  addDirToZip(zip, runDir, primaryKey);
  return {
    kind: "file",
    bytes: new Uint8Array(zip.toBuffer()),
    mime: "application/zip",
    suggestedName: `${sanitizeDownloadBase(primaryKey, "autotest-run")}.zip`,
  };
};

const downloadCaseArtifact: PanelReadServerOperation["execute"] = async (host, call) => {
  const { primaryKey } = call.target as PanelRecordTarget;
  const { runId, caseId } = parseAutotestCaseArtifactKey(
    primaryKey, tForLocale(host.locale, "panels.ops.errors.invalidCaseArtifactKey"),
  );
  await verifyOwnedRun(workbenchManagement.opsRunsRead, host, runId);
  const artifactDir = resolveCaseArtifactDir(autotestConfig.dataDir, runId, caseId);
  if (!artifactDir) throw new HttpError(404, tForLocale(host.locale, "panels.ops.errors.caseArtifactsNotFound"));
  const zip = new AdmZip();
  addDirToZip(zip, artifactDir, caseId);
  return {
    kind: "file",
    bytes: new Uint8Array(zip.toBuffer()),
    mime: "application/zip",
    suggestedName: `${sanitizeDownloadBase(`${runId}_${caseId}`, "case-artifacts")}.zip`,
  };
};

const executeDsl: PanelReadServerOperation["execute"] = async (host, call) => {
  await requireDslQueryAccess(workbenchManagement.opsDslExecute, host.executor.owner, host.executor.credentials);
  const locale = host.locale;
  const { draft } = call.input as z.infer<typeof panelReadOperationInputSchema>;
  const dslObject = parseDslDraftObject(draft.dsl, locale);
  const payload = await executeDslViaBackend(dslObject, host.executor.credentials.token ?? "");
  const hasError = hasDslExecutionError(payload);
  const sectionPayload = hasError ? undefined : payload;
  return {
    kind: "sections",
    ...(hasError && { defaultSectionId: "raw" }),
    sections: [
      { ...describeDslTable(locale), ...extractDslAnswerTable(sectionPayload) },
      { ...describeDslMqlSection(locale), content: extractDslMqlText(sectionPayload) },
      { ...describeDslRawResponse(locale), value: toSafeRuntimeJsonValue(payload) },
    ],
  };
};

async function collectTurn(host: PanelOperationHost, input: Record<string, unknown>) {
  const { turnKey } = input as z.infer<typeof buildTurnInputSchema>;
  const { owner, credentials } = host.executor;
  await assertManagement(workbenchManagement.opsTurnEvidenceBuild, owner, credentials);
  const { domainId, userId } = owner;
  const turn = parseTurnKey(turnKey);
  if (!turn) throw new HttpError(400, tForLocale(host.locale, "panels.ops.errors.invalidTurnKey"));
  const existing = loadManifest(turnKey);
  if (existing && existing.domainId !== domainId) throw new HttpError(403, tForLocale(host.locale, "panels.ops.errors.workspaceAccessDenied"));
  await assistantEvidenceReader().verifyDomain(turn.threadId, domainId);
  await buildTurnWorkspace({ turnKey, domainId, userId, token: credentials.token, apiKey: credentials.apiKey });
  return { turnKey };
}

async function refreshTurn(host: PanelOperationHost, { primaryKey: turnKey }: PanelRecordTarget) {
  const { owner, credentials } = host.executor;
  const { domainId } = await verifyOwnedTurn(workbenchManagement.opsTurnEvidenceRefresh, host, turnKey);
  await assistantEvidenceReader().verifyDomain(parseTurnKey(turnKey)!.threadId, domainId);
  await buildTurnWorkspace({ turnKey, domainId, userId: owner.userId, token: credentials.token, apiKey: credentials.apiKey });
}

function setTurnRetention(kept: boolean) {
  return async (host: PanelOperationHost, { primaryKey }: PanelRecordTarget) => {
    await verifyOwnedTurn(workbenchManagement.opsTurnEvidenceRetention, host, primaryKey);
    await setArtifactKept("turn-workspace", primaryKey, kept);
  };
}

async function removeTurn(host: PanelOperationHost, { primaryKey }: PanelRecordTarget) {
  await verifyOwnedTurn(workbenchManagement.opsTurnEvidenceDelete, host, primaryKey);
  if (!deleteWorkspace(primaryKey)) {
    throw new HttpError(404, tForLocale(host.locale, "panels.ops.errors.turnNotFound"), "NOT_FOUND");
  }
  await clearArtifactRetentionBestEffort("turn-workspace", primaryKey);
}

async function stopAutotest(host: PanelOperationHost, { primaryKey }: PanelRecordTarget) {
  await verifyOwnedRun(workbenchManagement.opsRunsStop, host, primaryKey);
  const { runId, status } = stopRun(primaryKey);
  return { runId, status };
}

function setRunRetention(kept: boolean) {
  return async (host: PanelOperationHost, { primaryKey }: PanelRecordTarget) => {
    await verifyOwnedRun(workbenchManagement.opsRunsRetention, host, primaryKey);
    await setArtifactKept("autotest-run", primaryKey, kept);
  };
}

async function removeRun(host: PanelOperationHost, { primaryKey }: PanelRecordTarget) {
  const { status } = await verifyOwnedRun(workbenchManagement.opsRunsDelete, host, primaryKey);
  if (isRunBusy(primaryKey, status)) {
    throw new HttpError(409, tForLocale(host.locale, "panels.ops.errors.runBusy"), "RUN_BUSY");
  }
  if (!deleteRun(primaryKey)) {
    throw new HttpError(404, tForLocale(host.locale, "panels.ops.errors.runNotFound"), "NOT_FOUND");
  }
  await clearArtifactRetentionBestEffort("autotest-run", primaryKey);
}

const sessionUuidTarget = selectedTargetSchema(AGENT_SESSION, runtimeIdSchema);
const feedbackUuidTarget = selectedTargetSchema(FEEDBACK_RECORD, runtimeIdSchema);
const turnTargetSchema = selectedTargetSchema(TURN_EVIDENCE);
const runTargetSchema = selectedTargetSchema(AUTOTEST_RUN);
const caseArtifactTargetSchema = selectedTargetSchema(AUTOTEST_CASE_ARTIFACT);

function hostLocale(host: PanelOperationHost) {
  return host.locale ?? host.executor.credentials.locale;
}

function turnAction(config: {
  id: string;
  labelKey: string;
  doneKey: string;
  permission: string;
  refusalCode: string;
  availability?: PanelOperationAvailability;
  impact?: PanelImpactInspector["inspect"];
  removed?: boolean;
  run: (host: PanelOperationHost, target: PanelRecordTarget) => Promise<void>;
}): PanelServerOperation {
  return {
    handlerRef: config.id,
    binding: { kind: "PlatformOperation", id: config.id },
    labelKey: config.labelKey,
    kind: "action",
    effect: "write",
    batch: false,
    targetType: TURN_EVIDENCE,
    targetInput: "turn",
    targetSchema: turnTargetSchema,
    targetLabel: turnLabel,
    done: doneMessage(config.doneKey),
    managementPermissions: [config.permission],
    ...(config.availability && { availability: config.availability }),
    ...(config.impact && { inspectImpact: inspectImpact(config.id, config.impact) }),
    inputSchema: emptySchema,
    resultSchema: emptySchema,
    execute(host, target) {
      return runWithHttpRefusal(async () => {
        const recordTarget = target as PanelRecordTarget;
        await config.run(host, recordTarget);
        const identity = targetIdentity(recordTarget);
        return {
          kind: "success",
          data: {},
          affected: {
            objects: [identity],
            objectTypes: [TURN_EVIDENCE],
            ...(config.removed && { removed: [identity] }),
          },
        };
      }, codeRefusal(config.refusalCode));
    },
  };
}

function runAction(config: {
  id: string;
  labelKey: string;
  doneKey: string;
  permission: string;
  refusalCode: string;
  availability?: PanelOperationAvailability;
  impact?: PanelImpactInspector["inspect"];
  removed?: boolean;
  run: (host: PanelOperationHost, target: PanelRecordTarget) => Promise<void>;
}): PanelServerOperation {
  return {
    handlerRef: config.id,
    binding: { kind: "PlatformOperation", id: config.id },
    labelKey: config.labelKey,
    kind: "action",
    effect: "write",
    batch: false,
    targetType: AUTOTEST_RUN,
    targetInput: "run",
    targetSchema: runTargetSchema,
    targetLabel: runLabel,
    done: doneMessage(config.doneKey),
    managementPermissions: [config.permission],
    ...(config.availability && { availability: config.availability }),
    ...(config.impact && { inspectImpact: inspectImpact(config.id, config.impact) }),
    inputSchema: emptySchema,
    resultSchema: emptySchema,
    execute(host, target) {
      return runWithHttpRefusal(async () => {
        const recordTarget = target as PanelRecordTarget;
        await config.run(host, recordTarget);
        const identity = targetIdentity(recordTarget);
        return {
          kind: "success",
          data: {},
          affected: {
            objects: [identity],
            objectTypes: [AUTOTEST_RUN],
            ...(config.removed && { removed: [identity] }),
          },
        };
      }, codeRefusal(config.refusalCode));
    },
  };
}

export const diagnosisOperations: readonly PanelServerOperation[] = [
  {
    handlerRef: DIAGNOSE_AGENT_SESSION_TURN,
    binding: { kind: "PlatformOperation", id: DIAGNOSE_AGENT_SESSION_TURN },
    labelKey: "panels.ops.actions.diagnoseTurn",
    kind: "action",
    effect: "write",
    batch: false,
    targetType: AGENT_SESSION,
    targetInput: sessionAction.targetInput,
    targetSchema: sessionUuidTarget,
    targetLabel: sessionAction.targetLabel,
    availability: diagnosisTurnAvailability,
    inputSchema: diagnosisTurnInput,
    resultSchema: diagnosisTurnResult,
    execute(host, target, input, intentId) {
      return runWithHttpRefusal(async () => {
        const receipt = await diagnoseTurn(host, target as PanelRecordTarget, diagnosisTurnInput.parse(input), intentId);
        if (receipt.kind !== "success") return receipt;
        const data = diagnosisTurnResult.parse(receipt.data);
        return {
          kind: "success",
          data,
          created: { objectType: AGENT_SESSION, primaryKey: data.sessionId },
          ...(receipt.message !== undefined && { message: receipt.message }),
        };
      }, codeRefusal("TURN_DIAGNOSIS_REFUSED"));
    },
  },
  {
    handlerRef: DIAGNOSE_FEEDBACK,
    binding: { kind: "PlatformOperation", id: DIAGNOSE_FEEDBACK },
    labelKey: "panels.ops.actions.diagnoseFeedback",
    kind: "action",
    effect: "write",
    batch: false,
    targetType: FEEDBACK_RECORD,
    targetInput: "feedback",
    targetSchema: feedbackUuidTarget,
    targetLabel: feedbackLabel,
    managementPermissions: [workbenchManagement.feedbackRead.id, workbenchManagement.opsEvidenceRead.id],
    availability: feedbackDiagnosisAvailability,
    inputSchema: emptySchema,
    resultSchema: diagnosisTurnResult,
    execute(host, target, _input, intentId) {
      return runWithHttpRefusal(async () => {
        const receipt = await diagnoseFeedback(host, target as PanelRecordTarget, {}, intentId);
        if (receipt.kind !== "success") return receipt;
        const data = diagnosisTurnResult.parse(receipt.data);
        return {
          kind: "success",
          data,
          created: { objectType: AGENT_SESSION, primaryKey: data.sessionId },
          ...(receipt.message !== undefined && { message: receipt.message }),
        };
      }, error => ({
        kind: "refusal",
        code: error.code ?? "TURN_DIAGNOSIS_REFUSED",
        message: error.message || tForLocale(host.locale, "panels.ops.turnDiagnosisUnavailable"),
      }));
    },
  },
  {
    handlerRef: START_AUTOTEST_RUN,
    binding: { kind: "PlatformOperation", id: START_AUTOTEST_RUN },
    labelKey: "panels.ops.testRun.actions.start",
    kind: "form.save",
    effect: "write",
    batch: false,
    create: true,
    targetType: AUTOTEST_RUN,
    targetSchema: draftTargetSchema,
    managementPermissions: [workbenchManagement.opsRunsStart.id, workbenchManagement.opsCaseSetsImport.id],
    availability: runStartAvailability,
    inputSchema: startAutotestRunSaveInputSchema,
    resultSchema: autotestRunActionResultSchema,
    draftInput: defaultDraftInput,
    execute(host, _target, input) {
      return runWithHttpRefusal(async () => {
        const receipt = await startAutotest(host, startAutotestRunSaveInputSchema.parse(input));
        if (receipt.kind !== "success") return receipt;
        const { runId, status, temporaryCaseSet } = receipt.data;
        const data = autotestRunActionResultSchema.parse({ runId, status });
        const created = { objectType: AUTOTEST_RUN, primaryKey: data.runId };
        return {
          kind: "success",
          data,
          created,
          message: receipt.message ?? tForLocale(hostLocale(host), "panels.ops.testRun.done.started", { id: data.runId }),
          affected: {
            objects: [created],
            objectTypes: temporaryCaseSet === true ? [AUTOTEST_RUN, AUTOTEST_CASE_SET] : [AUTOTEST_RUN],
          },
        };
      }, codeRefusal("START_RUN_REFUSED"));
    },
  },
  {
    handlerRef: EXECUTE_DSL_QUERY,
    binding: { kind: "PlatformOperation", id: EXECUTE_DSL_QUERY },
    labelKey: "panels.ops.actions.executeDsl",
    kind: "action",
    effect: "read",
    batch: false,
    target: { source: "draft" },
    targetType: DSL_QUERY,
    targetSchema: panelFormTargetSchema.optional(),
    managementPermissions: [workbenchManagement.opsDslExecute.id],
    inputSchema: panelReadOperationInputSchema,
    resultSchema: panelReadOperationSectionsResultSchema,
    describeResultSections: locale => [describeDslTable(locale), describeDslMqlSection(locale), describeDslRawResponse(locale)],
    execute: executeDsl,
  },
  {
    handlerRef: BUILD_TURN_EVIDENCE,
    binding: { kind: "PlatformOperation", id: BUILD_TURN_EVIDENCE },
    labelKey: "panels.ops.actions.buildTurn",
    kind: "action",
    effect: "write",
    batch: false,
    targetType: TURN_EVIDENCE,
    targetSchema: z.null(),
    managementPermissions: [workbenchManagement.opsTurnEvidenceBuild.id],
    describeLocalInputSchema: (locale?: string) => describeSchemaFields(
      buildTurnInputSchema,
      { turnKey: { titleKey: "panels.ops.fields.turnKey", descriptionKey: "panels.ops.fields.turnKeyHint" } },
      locale,
    ),
    inputSchema: buildTurnInputSchema,
    resultSchema: buildTurnResultSchema,
    execute(host: PanelOperationHost, _target: null, input: Record<string, unknown>) {
      return runWithHttpRefusal(async () => {
        const data = buildTurnResultSchema.parse(await collectTurn(host, buildTurnInputSchema.parse(input)));
        const created = { objectType: TURN_EVIDENCE, primaryKey: data.turnKey };
        return {
          kind: "success",
          data,
          created,
          message: tForLocale(hostLocale(host), "panels.ops.done.turnBuilt", { id: data.turnKey }),
          affected: { objects: [created], objectTypes: [TURN_EVIDENCE] },
        };
      }, codeRefusal("TURN_BUILD_REFUSED"));
    },
  },
  turnAction({
    id: REFRESH_TURN_EVIDENCE,
    labelKey: "panels.ops.actions.refreshTurn",
    doneKey: "panels.ops.done.turnRefreshed",
    permission: workbenchManagement.opsTurnEvidenceRefresh.id,
    refusalCode: "TURN_REFRESH_REFUSED",
    run: refreshTurn,
  }),
  turnAction({
    id: KEEP_TURN_EVIDENCE,
    labelKey: "panels.ops.actions.keep",
    doneKey: "panels.ops.done.kept",
    permission: workbenchManagement.opsTurnEvidenceRetention.id,
    refusalCode: "RETENTION_REFUSED",
    availability: turnRetentionAvailability(true),
    run: setTurnRetention(true),
  }),
  turnAction({
    id: UNKEEP_TURN_EVIDENCE,
    labelKey: "panels.ops.actions.unkeep",
    doneKey: "panels.ops.done.unkept",
    permission: workbenchManagement.opsTurnEvidenceRetention.id,
    refusalCode: "RETENTION_REFUSED",
    availability: turnRetentionAvailability(false),
    run: setTurnRetention(false),
  }),
  turnAction({
    id: DELETE_TURN_EVIDENCE,
    labelKey: "panels.ops.actions.deleteTurn",
    doneKey: "panels.ops.done.turnDeleted",
    permission: workbenchManagement.opsTurnEvidenceDelete.id,
    refusalCode: "TURN_DELETE_REFUSED",
    impact: inspectTurnDeletion,
    removed: true,
    run: removeTurn,
  }),
  {
    handlerRef: STOP_AUTOTEST_RUN,
    binding: { kind: "PlatformOperation", id: STOP_AUTOTEST_RUN },
    labelKey: "panels.ops.testRun.actions.stop",
    kind: "action",
    effect: "write",
    batch: false,
    targetType: AUTOTEST_RUN,
    targetInput: "run",
    targetSchema: runTargetSchema,
    targetLabel: runLabel,
    done: doneMessage("panels.ops.testRun.done.stopped"),
    managementPermissions: [workbenchManagement.opsRunsStop.id],
    availability: runStopAvailability,
    inputSchema: emptySchema,
    resultSchema: autotestRunActionResultSchema,
    execute(host, target) {
      return runWithHttpRefusal(async () => {
        const recordTarget = target as PanelRecordTarget;
        const data = autotestRunActionResultSchema.parse(await stopAutotest(host, recordTarget));
        return {
          kind: "success",
          data,
          affected: { objects: [targetIdentity(recordTarget)], objectTypes: [AUTOTEST_RUN] },
        };
      }, codeRefusal("STOP_RUN_REFUSED"));
    },
  },
  runAction({
    id: KEEP_AUTOTEST_RUN,
    labelKey: "panels.ops.actions.keep",
    doneKey: "panels.ops.done.kept",
    permission: workbenchManagement.opsRunsRetention.id,
    refusalCode: "RETENTION_REFUSED",
    availability: runRetentionAvailability(true),
    run: setRunRetention(true),
  }),
  runAction({
    id: UNKEEP_AUTOTEST_RUN,
    labelKey: "panels.ops.actions.unkeep",
    doneKey: "panels.ops.done.unkept",
    permission: workbenchManagement.opsRunsRetention.id,
    refusalCode: "RETENTION_REFUSED",
    availability: runRetentionAvailability(false),
    run: setRunRetention(false),
  }),
  runAction({
    id: DELETE_AUTOTEST_RUN,
    labelKey: "panels.ops.actions.deleteRun",
    doneKey: "panels.ops.done.runDeleted",
    permission: workbenchManagement.opsRunsDelete.id,
    refusalCode: "RUN_DELETE_REFUSED",
    availability: runDeleteAvailability,
    impact: inspectRunDeletion,
    removed: true,
    run: removeRun,
  }),
  {
    handlerRef: DOWNLOAD_TURN_EVIDENCE,
    binding: { kind: "PlatformOperation", id: DOWNLOAD_TURN_EVIDENCE },
    labelKey: "panels.ops.actions.download",
    kind: "action",
    effect: "read",
    batch: false,
    target: { source: "input", input: "turn" },
    targetType: TURN_EVIDENCE,
    targetSchema: turnTargetSchema,
    managementPermissions: [workbenchManagement.opsTurnEvidenceRead.id],
    availability: turnDownloadAvailability,
    inputSchema: emptySchema,
    resultSchema: panelDownloadReceiptSchema,
    execute: downloadTurn,
  },
  {
    handlerRef: DOWNLOAD_AUTOTEST_RUN,
    binding: { kind: "PlatformOperation", id: DOWNLOAD_AUTOTEST_RUN },
    labelKey: "panels.ops.actions.downloadResults",
    kind: "action",
    effect: "read",
    batch: false,
    target: { source: "input", input: "run" },
    targetType: AUTOTEST_RUN,
    targetSchema: runTargetSchema,
    managementPermissions: [workbenchManagement.opsRunsRead.id],
    inputSchema: emptySchema,
    resultSchema: panelDownloadReceiptSchema,
    execute: downloadRun,
  },
  {
    handlerRef: DOWNLOAD_AUTOTEST_CASE_ARTIFACT,
    binding: { kind: "PlatformOperation", id: DOWNLOAD_AUTOTEST_CASE_ARTIFACT },
    labelKey: "panels.ops.actions.download",
    kind: "action",
    effect: "read",
    batch: false,
    target: { source: "input", input: "caseArtifact" },
    targetType: AUTOTEST_CASE_ARTIFACT,
    targetSchema: caseArtifactTargetSchema,
    managementPermissions: [workbenchManagement.opsRunsRead.id],
    availability: caseArtifactDownloadAvailability,
    inputSchema: emptySchema,
    resultSchema: panelDownloadReceiptSchema,
    execute: downloadCaseArtifact,
  },
];
