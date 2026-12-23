import { z } from "zod";
import { syncActions, syncFeatures, syncOperationId, syncReads, syncResult, type SyncFeature } from "../sync-features";
import { CANCEL_SYNC_RELEASE, CREATE_SYNC_RELEASE, DELETE_SYNC_BATCH, PREPARE_SYNC_REBUILD_TARGET, SYNC_BATCH, SYNC_MODEL, SYNC_TARGET } from "../platform-object-identifiers";
import { describeType, type OwnerObjectDeclaration } from "../platform-read-declarations";

/**
 * The synchronization service owns the detailed batch and target payloads. These shapes keep the owner's
 * payload intact (new service fields remain readable) while pinning the identity fields panels and agents use.
 */
const syncRecord = z.object({
  id: z.number().int().positive(),
}).passthrough();

const syncBatchRunsSchema = z.object({
  items: z.array(syncRecord),
}).passthrough();

const syncBatchDetailSchema = syncRecord;

const syncBatchProgressSchema = z.object({
  batch_id: z.number().int().positive(),
  status: z.string(),
  progress_percent: z.number(),
}).passthrough();

const syncTargetListSchema = z.object({
  items: z.array(syncRecord),
}).passthrough();

const syncPreflightSchema = z.record(z.string(), z.unknown());
const syncLooseRecord = z.record(z.string(), z.unknown());
const syncModelListSchema = z.array(syncRecord);
const syncReleaseCandidateListSchema = z.array(syncLooseRecord);

export const syncBatchRunsShape = {
  id: "platform:SyncBatch/Runs",
  schema: syncBatchRunsSchema,
  meaning: "Synchronization batches visible to the reader's governance project, with the service's run summary.",
} as const;

export const syncBatchDetailShape = {
  id: "platform:SyncBatch/Detail",
  schema: syncBatchDetailSchema,
  meaning: "One synchronization batch: progress, tasks, results and verification produced by the sync service.",
} as const;

export const syncBatchProgressShape = {
  id: "platform:SyncBatch/Progress",
  schema: syncBatchProgressSchema,
  meaning: "The current progress summary of one synchronization batch.",
} as const;

export const syncTargetListShape = {
  id: "platform:SyncTarget/List",
  schema: syncTargetListSchema,
  meaning: "Publish targets configured for the reader's governance project, as reported by the sync service.",
} as const;

export const syncTargetStructurePreflightShape = {
  id: "platform:SyncTarget/StructurePreflight",
  schema: syncPreflightSchema,
  meaning: "The read-only target structure preflight report: readiness, upgrade hint and required changes for this target.",
} as const;

export const syncBatchPreflightShape = {
  id: "platform:SyncBatch/Preflight",
  schema: syncPreflightSchema,
  meaning: "The read-only release preflight report for a requested synchronization scope: blockers, warnings and selection.",
} as const;

export const syncModelListShape = {
  id: "platform:SyncModel/List",
  schema: syncModelListSchema,
  meaning: "Ontology models of the reader's governance project, as reported by the governance backend.",
} as const;

export const syncReleaseCandidateListShape = {
  id: "platform:SyncModel/ReleaseCandidates",
  schema: syncReleaseCandidateListSchema,
  meaning: "Release candidates of one ontology model, as reported by the governance backend.",
} as const;

export const syncBatchExecutionShape = {
  id: "platform:SyncBatch/Execution",
  schema: syncLooseRecord,
  meaning: "The execution record of one direct synchronization run (ONN sync run) and its current steps.",
} as const;

export const syncTargetSmartqaStatusShape = {
  id: "platform:SyncTarget/SmartqaDomainStatus",
  schema: syncLooseRecord,
  meaning: "Whether the reader's project binds a SmartQA (semantic) target, and that target's configuration summary.",
} as const;

export const syncNativeSemanticStatusShape = {
  id: "platform:SyncTarget/NativeSemanticStatus",
  schema: z.object({ destination: z.literal("ontoplato"), ready: z.boolean(), source_count: z.number().int().nonnegative() }).strict(),
  meaning: "Whether OntoPlato's built-in semantic publication path is available and how many confirmed project terms/rules can be published.",
} as const;

function featureOwner(key: SyncFeature): OwnerObjectDeclaration {
  const type = syncFeatures[key].type.slice("platform:".length);
  const reads: NonNullable<OwnerObjectDeclaration["reads"]> = Object.fromEntries(
    syncReads.filter(spec => spec.feature === key).map(spec => [spec.name, {
      source: "type", parameterMode: "fixed",
      params: spec.name === "syncContext" ? Object.freeze({}) : { request: "ontologyParameter" as const },
      result: {
        id: syncResult(spec), meaning: "Project-scoped GeWu " + spec.name,
        schema: z.union([syncLooseRecord, z.array(syncLooseRecord)]),
      },
    } as const]),
  );
  return { ...describeType(type.charAt(0).toLowerCase() + type.slice(1), "capability"), reads,
    operations: syncActions.filter(spec => spec.feature === key).map(syncOperationId) };
}
const batches = featureOwner("batches");
const targets = featureOwner("targets");
/** Synchronization reads are declared here so projections can bind them like any other platform object. */
export const dataSyncTypes: Readonly<Record<string, OwnerObjectDeclaration>> = {
  [syncFeatures.api.type]: featureOwner("api"),
  [syncFeatures.flows.type]: featureOwner("flows"),
  [syncFeatures.tools.type]: featureOwner("tools"),
  [SYNC_BATCH]: {
    ...describeType("syncBatch", "capability"),
    operations: [DELETE_SYNC_BATCH, CANCEL_SYNC_RELEASE, ...batches.operations!],
    reads: {
      ...batches.reads,
      taskCounts: {
        source: "type", parameterMode: "fixed", params: { request: "ontologyParameter" }, requiredParams: ["request"],
        result: { id: "platform:SyncBatch/TaskCounts", meaning: "MetricView totals from one project summary, not the visible page.",
          schema: z.object({ active: z.number().int().nonnegative(), failed: z.number().int().nonnegative() }).strict() },
      },
      list: {
        source: "type",
        parameterMode: "fixed",
        params: { status: "keyword", limit: "limit" },
        result: syncBatchRunsShape,
      },
      record: {
        source: "object",
        parameterMode: "fixed",
        params: {},
        result: syncBatchDetailShape,
      },
      progress: {
        source: "object",
        parameterMode: "fixed",
        params: {},
        result: syncBatchProgressShape,
      },
      preflight: {
        source: "type",
        parameterMode: "fixed",
        params: { request: "ontologyParameter" },
        requiredParams: ["request"],
        result: syncBatchPreflightShape,
      },
      execution: {
        source: "object",
        parameterMode: "fixed",
        params: {},
        result: syncBatchExecutionShape,
      },
    },
  },
  [SYNC_TARGET]: {
    ...describeType("syncTarget", "capability"),
    operations: [CREATE_SYNC_RELEASE, PREPARE_SYNC_REBUILD_TARGET, ...targets.operations!],
    reads: {
      ...targets.reads,
      list: {
        source: "type",
        parameterMode: "fixed",
        params: {},
        result: syncTargetListShape,
      },
      structurePreflight: {
        source: "object",
        parameterMode: "fixed",
        params: { refresh: "syncRefresh" },
        result: syncTargetStructurePreflightShape,
      },
      smartqaDomainStatus: {
        source: "type",
        parameterMode: "fixed",
        params: {},
        result: syncTargetSmartqaStatusShape,
      },
      nativeSemanticStatus: {
        source: "type",
        parameterMode: "fixed",
        params: {},
        result: syncNativeSemanticStatusShape,
      },
    },
  },
  [SYNC_MODEL]: {
    ...describeType("syncModel", "capability"),
    reads: {
      list: {
        source: "type",
        parameterMode: "fixed",
        params: {},
        result: syncModelListShape,
      },
      releaseCandidates: {
        source: "object",
        parameterMode: "fixed",
        params: {},
        result: syncReleaseCandidateListShape,
      },
    },
  },
};
