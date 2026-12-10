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
import { cachedZodToRuntimeJsonSchema } from "../../utils/zod-json-schema";
import type { DeclaredOperation, OperationOwner } from "../product-panels/owner-operation";
import { diagnosisOperationText } from "./operation-locales";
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
import { sendSessionMessage, sessionAction } from "../assistant/session-operation-owner";
import { readyPayload } from "../product-panels/registered-data-read";
import type {
  PanelImpactInspector,
  PanelOperationActor,
  PanelOperationAvailability,
  PanelOperationAvailabilityTarget,
  PanelOperationFactsRead,
  PanelOperationHost,
  PanelOperationTarget,
  PanelReadServerOperation,
  PanelRecordTarget,
  PanelServerOperation,
  SinglePanelOperationOutcome,
} from "../product-panels/server-operations";
import {
  defaultAutotestJudgment,
  parseAutotestCaseArtifactKey,
  validateAutotestRunDraft,
} from "./autotest-panel-reads";
import { requireDslQueryAccess } from "./panel-reads";
import { autotestCaseSetServerOperations } from "./case-sets-panel";
import { resolveDiagnosisEvidence } from "./evidence";
import { selectFeedbackRows } from "../admin/feedback-store";

const emptySchema = z.object({}).strict();

const startAutotestRunTargetSchema = panelFormTargetSchema.options[1];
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

function refusalFromError(error: unknown, fallbackCode: string, fallbackMessage: string): SinglePanelOperationOutcome {
  if (error instanceof HttpError && error.status < 500) {
    return {
      kind: "refusal",
      code: error.code ?? fallbackCode,
      message: error.message || fallbackMessage,
    };
  }
  throw error;
}

async function verifyOwnedTurn(operation: WorkbenchManagementOperation, host: PanelOperationHost, turnKey: string): Promise<{ domainId: string }> {
  const { owner, credentials } = host.executor;
  await assertManagement(operation, owner, credentials);
  const { domainId } = owner;
  if (!parseTurnKey(turnKey)) throw new HttpError(400, "Invalid turnKey");
  const manifest = loadManifest(turnKey);
  if (!manifest || manifest.domainId !== domainId) {
    throw new HttpError(404, "Turn workspace not found");
  }
  return { domainId };
}

async function verifyOwnedRun(operation: WorkbenchManagementOperation, host: PanelOperationHost, runId: string): Promise<{ domainId: string; status: string }> {
  const { owner, credentials } = host.executor;
  await assertManagement(operation, owner, credentials);
  const { domainId } = owner;
  if (!isAutotestResultId(runId)) throw new HttpError(400, "Invalid runId");
  const meta = loadRunMeta(runId);
  if (!meta || meta.domainId !== domainId) {
    throw new HttpError(404, "Test run not found");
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
    summary: diagnosisOperationText(host.locale, "panels.ops.confirmDeleteTurn", { id: label }),
    objects: [{ target: { objectType: TURN_EVIDENCE, primaryKey: target.primaryKey }, label }],
    total: 1,
  };
};

const inspectRunDeletion: PanelImpactInspector["inspect"] = async (host, calls) => {
  const target = calls[0]!.target as PanelRecordTarget;
  await assertManagement(workbenchManagement.opsRunsDelete, host.initiator.owner, host.initiator.credentials);
  const label = await runLabel(host, target);
  return {
    summary: diagnosisOperationText(host.locale, "panels.ops.confirmDeleteRun", { id: label }),
    objects: [{ target: { objectType: AUTOTEST_RUN, primaryKey: target.primaryKey }, label }],
    total: 1,
  };
};

function retentionUnavailableReason(locale: string | undefined, currentlyKept: boolean, wantKept: boolean) {
  if (wantKept === currentlyKept) {
    return { reason: diagnosisOperationText(locale, wantKept ? "panels.ops.alreadyKept" : "panels.ops.notKept") };
  }
}

function visibleTurnManifest(domainId: string, turnKey: string) {
  const manifest = loadManifest(turnKey);
  return manifest?.domainId === domainId ? manifest : undefined;
}

function downloadUnavailableReason(locale: string | undefined, hasEvidence: boolean) {
  if (!hasEvidence) return { reason: diagnosisOperationText(locale, "panels.ops.errors.noEvidenceToDownload") };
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

function turnKey(target: PanelOperationAvailabilityTarget) {
  const id = target!.primaryKey;
  if (!parseTurnKey(id) || !isWorkspaceId(id)) throw new HttpError(400, "Invalid turnKey");
  return id;
}

/** The run in the reader's domain; one outside it is not found. */
function domainRun(target: PanelOperationAvailabilityTarget, domainId: string, locale?: string) {
  const id = target!.primaryKey;
  if (!isAutotestResultId(id)) throw new HttpError(400, "Invalid runId");
  const meta = loadRunMetaForDomain(id, domainId);
  if (!meta) throw new HttpError(403, diagnosisOperationText(locale, "panels.ops.errors.runNotFound"));
  return meta;
}

/** Keeping wants a turn not kept yet, releasing one kept; a turn outside the reader's domain is not found. */
function turnRetentionAvailability(wantKept: boolean): PanelOperationAvailability<string, boolean | undefined> {
  return {
    shared: managementGate(TURN_EVIDENCE, workbenchManagement.opsTurnEvidenceRead),
    async local(targets, { owner }) {
      const keys = targets.map(turnKey);
      const visible = keys.map(key => visibleTurnManifest(owner.domainId, key) !== undefined);
      const kept = visible.some(Boolean) ? await getArtifactRetentionSnapshot() : [];
      return keys.map((key, index) => visible[index] ? hasArtifactRetention(kept, "turn-workspace", key) : undefined);
    },
    row: row => row.fields.kept as boolean,
    refuse: ({ facts: kept, locale }) => kept === undefined
      ? { reason: "Turn workspace not found" } : retentionUnavailableReason(locale, kept, wantKept),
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
    running ? undefined : { reason: diagnosisOperationText(locale, "panels.ops.testRun.errors.notRunning") },
};

/** A run still running or writing artifacts cannot be deleted. */
const runDeleteAvailability: PanelOperationAvailability<string, string> = {
  shared: managementGate(AUTOTEST_RUN, workbenchManagement.opsRunsRead),
  local: (targets, { owner, locale }) => targets.map(target => domainRun(target, owner.domainId, locale).status),
  row: row => row.fields.status as string,
  refuse: ({ facts: status, target, locale }) =>
    isRunBusy(target!.primaryKey, status) ? { reason: diagnosisOperationText(locale, "panels.ops.errors.runBusy") } : undefined,
};

/** A turn downloads only with evidence; one outside the reader's domain is not found. */
const turnDownloadAvailability: PanelOperationAvailability<string, boolean | undefined> = {
  shared: managementGate(TURN_EVIDENCE, workbenchManagement.opsTurnEvidenceRead),
  local: (targets, { owner }) => targets.map(target => {
    const manifest = visibleTurnManifest(owner.domainId, turnKey(target));
    return manifest && Boolean(manifest.evidence);
  }),
  refuse: ({ facts: hasEvidence, locale }) => hasEvidence === undefined
    ? { reason: "Turn workspace not found" } : downloadUnavailableReason(locale, hasEvidence),
};

const caseArtifactDownloadAvailability: PanelOperationAvailability<string, boolean | undefined> = {
  shared: managementGate(AUTOTEST_CASE_ARTIFACT, workbenchManagement.opsRunsRead),
  local: (targets, { owner }) => targets.map(target => {
    const key = parseAutotestCaseArtifactKey(target!.primaryKey);
    if (!isAutotestResultId(key.runId)) throw new HttpError(400, "Invalid case artifact key");
    return caseArtifactHasEvidence(owner.domainId, key);
  }),
  refuse: ({ facts: hasEvidence, locale }) => hasEvidence === undefined
    ? { reason: "Test run not found" } : downloadUnavailableReason(locale, hasEvidence),
};

function isRunBusy(runId: string, status?: string): boolean {
  return getActiveRun()?.runId === runId || status === "running" || status === "stopping" || hasActiveRunArtifactWrites(runId);
}

const diagnosisTurnInput = z.object({ runId: runtimeIdSchema }).strict();
const diagnosisStartedSchema = z.object({ sessionId: runtimeIdSchema }).strict();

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

/**
 * Opens a quality diagnosis of one run: a new session of the domain's diagnosis agent whose first message names the
 * run. The runtime admits sessions and runs under one key space, so, as in a scheduled diagnosis, the first run keeps
 * the intent's ID and the session's is derived from it: each write has its own key, and a repeated dispatch neither
 * creates nor sends twice.
 */
async function startTurnDiagnosis(
  host: PanelOperationHost, { sessionId, runId }: { sessionId: string; runId: string }, intentId: string,
): Promise<SinglePanelOperationOutcome> {
  const { owner, credentials } = host.executor;
  await requirePanelEntry(credentials, { applicationId: "operations", useId: "ops-diagnosis" }, owner);
  const doctor = await assistantStore.opsDiagnosis(owner.domainId);
  if (!doctor) throw new HttpError(404, tForLocale(host.locale, "panels.ops.turnDiagnosisUnavailable"), "NOT_FOUND");
  const { createPanelAgentSession } = await import("../assistant/definition-operation-owner");
  const created = await createPanelAgentSession(host, { kind: "object", objectType: AGENT_DEFINITION, primaryKey: doctor.id }, {},
    intentId, uuidv5("turn-diagnosis-session", intentId));
  if (created.kind !== "success") return created;
  const identity = { objectType: AGENT_SESSION, primaryKey: created.data.sessionId };
  const diagnosis = { kind: "object" as const, ...identity };
  const message = tForLocale(host.locale, "panels.ops.diagnoseTurnPrefill", { sessionId, runId });
  const sent = await sendSessionMessage(host, diagnosis, { message }, intentId);
  return sent.kind === "success" ? { ...created, created: identity } : sent;
}

const feedbackTargetSchema = z.object({
  kind: z.literal("object"),
  objectType: z.literal(FEEDBACK_RECORD),
  primaryKey: z.string().uuid(),
}).strict();

/** The feedback record as the actor may read it; one outside the actor's domain is not found. */
async function readableFeedback({ owner, credentials }: PanelOperationActor, feedbackId: string) {
  await assertManagement(workbenchManagement.feedbackRead, owner, credentials);
  const [row] = (await selectFeedbackRows({ domainId: owner.domainId, feedbackId, all: true, viewer: credentials })).rows;
  if (!row) throw new HttpError(404, "Feedback record not found", "NOT_FOUND");
  return row;
}

export const opsDiagnosisWriteOperations = [
  {
    ...sessionAction,
    handlerRef: DIAGNOSE_AGENT_SESSION_TURN,
    labelKey: "panels.ops.actions.diagnoseTurn",
    binding: { kind: "PlatformOperation", id: DIAGNOSE_AGENT_SESSION_TURN },
    inputSchema: diagnosisTurnInput,
    resultSchema: diagnosisStartedSchema,
    availability: {
      shared: turnDiagnosisEntry,
      async local(targets, { owner }, shared) {
        const canUse = await canStartTurnDiagnosis(owner.domainId, shared);
        const { assistantService } = await import("../assistant/service");
        const readable = await assistantService.readableSessions(owner, targets.flatMap(t => t ? [t.primaryKey] : []));
        return targets.map(target => Boolean(canUse && target && readable.has(target.primaryKey)));
      },
      refuse: turnDiagnosisRefusal,
    } satisfies PanelOperationAvailability<{ entry: boolean; use: ObjectVisibilityRange }, boolean>,
    async execute(host: PanelOperationHost, target: PanelOperationTarget, input: Record<string, unknown>, intentId: string) {
      const sessionId = sessionAction.targetSchema.parse(target).primaryKey;
      const { runId } = diagnosisTurnInput.parse(input);
      try {
        const { assistantService } = await import("../assistant/service");
        await assistantService.ownRun(sessionId, runId, host.executor.owner);
        return await startTurnDiagnosis(host, { sessionId, runId }, intentId);
      } catch (error) {
        return refusalFromError(error, "TURN_DIAGNOSIS_REFUSED", tForLocale(host.locale, "panels.ops.turnDiagnosisUnavailable"));
      }
    },
  },
  {
    handlerRef: DIAGNOSE_FEEDBACK,
    labelKey: "panels.ops.actions.diagnoseFeedback",
    kind: "action",
    binding: { kind: "PlatformOperation", id: DIAGNOSE_FEEDBACK },
    effect: "write",
    batch: false,
    targetType: FEEDBACK_RECORD,
    targetInput: "feedback",
    targetSchema: feedbackTargetSchema,
    inputSchema: emptySchema,
    resultSchema: diagnosisStartedSchema,
    async targetLabel(host: PanelOperationHost, target: PanelRecordTarget) {
      const row = await readableFeedback(host.initiator, target.primaryKey);
      return row.turnKey || row.id;
    },
    // The shared turn diagnosis rule, and the evidence read right the rated run is resolved with.
    availability: {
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
    } satisfies PanelOperationAvailability<{ entry: boolean; use: ObjectVisibilityRange; evidence: boolean }, boolean>,
    // The rated run is someone else's as often as not: it is resolved as the initiator before any session is created.
    async execute(host: PanelOperationHost, target: PanelOperationTarget, _input: Record<string, unknown>, intentId: string) {
      const { owner, credentials } = host.executor;
      try {
        const row = await readableFeedback(host.executor, feedbackTargetSchema.parse(target).primaryKey);
        const run = { sessionId: row.threadId!, runId: row.runId };
        await assertManagement(workbenchManagement.opsEvidenceRead, owner, credentials);
        await resolveDiagnosisEvidence({ kind: "assistant-run", ...run }, { ...owner, ...credentials });
        return await startTurnDiagnosis(host, run, intentId);
      } catch (error) {
        return refusalFromError(error, "TURN_DIAGNOSIS_REFUSED", tForLocale(host.locale, "panels.ops.turnDiagnosisUnavailable"));
      }
    },
  },
  {
    handlerRef: START_AUTOTEST_RUN,
    labelKey: "panels.ops.testRun.actions.start",
    kind: "form.save",
    binding: { kind: "PlatformOperation", id: START_AUTOTEST_RUN },
    effect: "write",
    batch: false,
    create: true,
    targetType: AUTOTEST_RUN,
    targetSchema: startAutotestRunTargetSchema,
    inputSchema: startAutotestRunSaveInputSchema,
    resultSchema: autotestRunActionResultSchema,
    draftInput: (input) => startAutotestRunSaveInputSchema.parse(input).values,
    availability: runStartAvailability,
    async execute(host: PanelOperationHost, _target: PanelOperationTarget, input: Record<string, unknown>): Promise<SinglePanelOperationOutcome> {
      const { owner, credentials } = host.executor;
      try {
        await assertManagement(workbenchManagement.opsRunsStart, owner, credentials);
        const { values } = startAutotestRunSaveInputSchema.parse(input);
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
        const temporaryCases = draft.mode === "temporary"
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

        return {
          kind: "success",
          message: tForLocale(host.locale, "panels.ops.testRun.done.started", { id: meta.runId }),
          data: { runId: meta.runId, status: meta.status },
          created: { objectType: AUTOTEST_RUN, primaryKey: meta.runId },
          affected: {
            objects: [{ objectType: AUTOTEST_RUN, primaryKey: meta.runId }],
            objectTypes: draft.mode === "temporary" ? [AUTOTEST_RUN, AUTOTEST_CASE_SET] : [AUTOTEST_RUN],
          },
        };
      } catch (error) {
        return refusalFromError(error, "START_RUN_REFUSED", tForLocale(host.locale, "panels.ops.testRun.errors.startFailed"));
      }
    },
  },
] satisfies readonly PanelServerOperation[];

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
    throw new HttpError(409, diagnosisOperationText(host.locale, "panels.ops.errors.noEvidenceToDownload"), "NO_EVIDENCE");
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
    throw new HttpError(404, "Artifacts not found");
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
  const { runId, caseId } = parseAutotestCaseArtifactKey(primaryKey);
  await verifyOwnedRun(workbenchManagement.opsRunsRead, host, runId);
  const artifactDir = resolveCaseArtifactDir(autotestConfig.dataDir, runId, caseId);
  if (!artifactDir) throw new HttpError(404, "Case artifacts not found");
  const zip = new AdmZip();
  addDirToZip(zip, artifactDir, caseId);
  return {
    kind: "file",
    bytes: new Uint8Array(zip.toBuffer()),
    mime: "application/zip",
    suggestedName: `${sanitizeDownloadBase(`${runId}_${caseId}`, "case-artifacts")}.zip`,
  };
};

async function collectTurn(host: PanelOperationHost, _target: PanelRecordTarget, input: Record<string, unknown>) {
  const { turnKey } = input as z.infer<typeof buildTurnInputSchema>;
  const { owner, credentials } = host.executor;
  await assertManagement(workbenchManagement.opsTurnEvidenceBuild, owner, credentials);
  const { domainId, userId } = owner;
  const turn = parseTurnKey(turnKey);
  if (!turn) throw new HttpError(400, "Invalid turnKey");
  const existing = loadManifest(turnKey);
  if (existing && existing.domainId !== domainId) throw new HttpError(403, "Workspace access denied");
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
    throw new HttpError(404, diagnosisOperationText(host.locale, "panels.ops.errors.turnNotFound"), "NOT_FOUND");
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
    throw new HttpError(409, diagnosisOperationText(host.locale, "panels.ops.errors.runBusy"), "RUN_BUSY");
  }
  if (!deleteRun(primaryKey)) {
    throw new HttpError(404, diagnosisOperationText(host.locale, "panels.ops.errors.runNotFound"), "NOT_FOUND");
  }
  await clearArtifactRetentionBestEffort("autotest-run", primaryKey);
}

const empty = cachedZodToRuntimeJsonSchema(emptySchema, { effectStrategy: "input" });
const zipResult = cachedZodToRuntimeJsonSchema(panelDownloadReceiptSchema, { effectStrategy: "input" });
const action = { kind: "action", batch: false, inputSchema: empty } as const;
const write = { ...action, effect: "write", resultSchema: empty } as const;
const download = { ...action, effect: "read", resultSchema: zipResult } as const;
const selected = { from: "target" };
const collected = { from: "data.turnKey", objectType: TURN_EVIDENCE };
const turn = { objectType: TURN_EVIDENCE, target: { source: "input", input: "turn" } } as const;
const run = { objectType: AUTOTEST_RUN, target: { source: "input", input: "run" } } as const;
const turnRefresh = { objectTypes: [TURN_EVIDENCE], objects: [selected] };
const runRefresh = { objectTypes: [AUTOTEST_RUN], objects: [selected] };
const turnWrite = { ...write, ...turn, targetLabelCall: "turnLabel", result: turnRefresh };
const runWrite = { ...write, ...run, targetLabelCall: "runLabel", result: runRefresh };

const artifactOperations = [
  {
    ...write, id: BUILD_TURN_EVIDENCE, objectType: TURN_EVIDENCE, target: { source: "none" },
    labelKey: "panels.ops.actions.buildTurn", permission: workbenchManagement.opsTurnEvidenceBuild.id,
    inputSchema: cachedZodToRuntimeJsonSchema(buildTurnInputSchema, { effectStrategy: "input" }),
    resultSchema: cachedZodToRuntimeJsonSchema(buildTurnResultSchema, { effectStrategy: "input" }),
    fields: { turnKey: { titleKey: "panels.ops.fields.turnKey", descriptionKey: "panels.ops.fields.turnKeyHint" } },
    call: { name: "collectTurn", refusalCode: "TURN_BUILD_REFUSED" },
    result: {
      objectTypes: [TURN_EVIDENCE], objects: [collected], created: collected,
      message: { key: "panels.ops.done.turnBuilt", params: { id: { from: "data.turnKey" } } },
    },
  },
  {
    ...turnWrite, id: REFRESH_TURN_EVIDENCE, labelKey: "panels.ops.actions.refreshTurn",
    permission: workbenchManagement.opsTurnEvidenceRefresh.id, doneKey: "panels.ops.done.turnRefreshed",
    call: { name: "refreshTurn", refusalCode: "TURN_REFRESH_REFUSED" }, result: { ...turnRefresh, value: {} },
  },
  {
    ...turnWrite, id: KEEP_TURN_EVIDENCE, labelKey: "panels.ops.actions.keep",
    permission: workbenchManagement.opsTurnEvidenceRetention.id, doneKey: "panels.ops.done.kept",
    call: { name: "keepTurn", refusalCode: "RETENTION_REFUSED" },
    availability: { kind: "owner", plan: "keepTurn" }, result: { ...turnRefresh, value: {} },
  },
  {
    ...turnWrite, id: UNKEEP_TURN_EVIDENCE, labelKey: "panels.ops.actions.unkeep",
    permission: workbenchManagement.opsTurnEvidenceRetention.id, doneKey: "panels.ops.done.unkept",
    call: { name: "unkeepTurn", refusalCode: "RETENTION_REFUSED" },
    availability: { kind: "owner", plan: "unkeepTurn" }, result: { ...turnRefresh, value: {} },
  },
  {
    ...turnWrite, id: DELETE_TURN_EVIDENCE, labelKey: "panels.ops.actions.deleteTurn",
    permission: workbenchManagement.opsTurnEvidenceDelete.id, doneKey: "panels.ops.done.turnDeleted",
    impact: { call: "removeTurn" }, call: { name: "removeTurn", refusalCode: "TURN_DELETE_REFUSED" },
    result: { ...turnRefresh, value: {}, removed: [selected] },
  },
  {
    ...runWrite, id: STOP_AUTOTEST_RUN, labelKey: "panels.ops.testRun.actions.stop",
    permission: workbenchManagement.opsRunsStop.id, doneKey: "panels.ops.testRun.done.stopped",
    resultSchema: cachedZodToRuntimeJsonSchema(autotestRunActionResultSchema, { effectStrategy: "input" }),
    call: { name: "stopAutotest", refusalCode: "STOP_RUN_REFUSED" }, availability: { kind: "owner", plan: "stopRun" },
  },
  {
    ...runWrite, id: KEEP_AUTOTEST_RUN, labelKey: "panels.ops.actions.keep",
    permission: workbenchManagement.opsRunsRetention.id, doneKey: "panels.ops.done.kept",
    call: { name: "keepRun", refusalCode: "RETENTION_REFUSED" },
    availability: { kind: "owner", plan: "keepRun" }, result: { ...runRefresh, value: {} },
  },
  {
    ...runWrite, id: UNKEEP_AUTOTEST_RUN, labelKey: "panels.ops.actions.unkeep",
    permission: workbenchManagement.opsRunsRetention.id, doneKey: "panels.ops.done.unkept",
    call: { name: "unkeepRun", refusalCode: "RETENTION_REFUSED" },
    availability: { kind: "owner", plan: "unkeepRun" }, result: { ...runRefresh, value: {} },
  },
  {
    ...runWrite, id: DELETE_AUTOTEST_RUN, labelKey: "panels.ops.actions.deleteRun",
    permission: workbenchManagement.opsRunsDelete.id, doneKey: "panels.ops.done.runDeleted",
    call: { name: "removeRun", refusalCode: "RUN_DELETE_REFUSED" }, impact: { call: "removeRun" },
    availability: { kind: "owner", plan: "removeRun" }, result: { ...runRefresh, value: {}, removed: [selected] },
  },
  {
    ...download, ...turn, id: DOWNLOAD_TURN_EVIDENCE, labelKey: "panels.ops.actions.download",
    permission: workbenchManagement.opsTurnEvidenceRead.id, call: { name: "downloadTurn" },
    availability: { kind: "owner", plan: "downloadTurn" },
  },
  {
    ...download, ...run, id: DOWNLOAD_AUTOTEST_RUN, labelKey: "panels.ops.actions.downloadResults",
    permission: workbenchManagement.opsRunsRead.id, call: { name: "downloadRun" },
  },
  {
    ...download, id: DOWNLOAD_AUTOTEST_CASE_ARTIFACT, objectType: AUTOTEST_CASE_ARTIFACT,
    labelKey: "panels.ops.actions.download", target: { source: "input", input: "caseArtifact" },
    permission: workbenchManagement.opsRunsRead.id, call: { name: "downloadCaseArtifact" },
    availability: { kind: "owner", plan: "downloadCaseArtifact" },
  },
] satisfies readonly DeclaredOperation[];

export const diagnosisArtifactOperationOwner: OperationOwner = {
  operations: artifactOperations,
  text: diagnosisOperationText,
  inputSchemas: { [BUILD_TURN_EVIDENCE]: buildTurnInputSchema },
  calls: {
    reads: { downloadTurn, downloadRun, downloadCaseArtifact },
    writes: {
      collectTurn, refreshTurn, removeTurn, stopAutotest, removeRun,
      keepTurn: setTurnRetention(true), unkeepTurn: setTurnRetention(false),
      keepRun: setRunRetention(true), unkeepRun: setRunRetention(false),
    },
    labels: { turnLabel, runLabel },
    impacts: { removeTurn: inspectTurnDeletion, removeRun: inspectRunDeletion },
    availability: {
      keepTurn: turnRetentionAvailability(true), unkeepTurn: turnRetentionAvailability(false),
      stopRun: runStopAvailability, removeRun: runDeleteAvailability,
      keepRun: runRetentionAvailability(true), unkeepRun: runRetentionAvailability(false),
      downloadTurn: turnDownloadAvailability, downloadCaseArtifact: caseArtifactDownloadAvailability,
    },
  },
};

export const opsDiagnosisReadOperations = [
  {
    handlerRef: EXECUTE_DSL_QUERY,
    labelKey: "panels.ops.actions.executeDsl",
    kind: "action",
    binding: { kind: "PlatformOperation", id: EXECUTE_DSL_QUERY },
    effect: "read",
    batch: false,
    targetType: DSL_QUERY,
    target: { source: "draft" },
    targetSchema: panelFormTargetSchema.optional(),
    inputSchema: panelReadOperationInputSchema,
    resultSchema: panelReadOperationSectionsResultSchema,
    describeResultSections(locale) {
      return [describeDslTable(locale), describeDslMqlSection(locale), describeDslRawResponse(locale)];
    },
    async execute(host, call) {
      await requireDslQueryAccess(workbenchManagement.opsDslExecute, host.executor.owner, host.executor.credentials);
      const locale = host.locale;
      const { draft } = panelReadOperationInputSchema.parse(call.input);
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
    },
  },
] satisfies readonly (PanelReadServerOperation & { labelKey: string })[];

export const opsDiagnosisServerOperations: readonly PanelServerOperation[] = [
  ...opsDiagnosisWriteOperations,
  ...opsDiagnosisReadOperations,
  ...autotestCaseSetServerOperations,
];
