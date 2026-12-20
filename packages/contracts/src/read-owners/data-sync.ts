import { z } from "zod";
import { DELETE_SYNC_BATCH, SYNC_BATCH, SYNC_TARGET } from "../platform-object-identifiers";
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

/** Synchronization reads are declared here so projections can bind them like any other platform object. */
export const dataSyncTypes: Readonly<Record<string, OwnerObjectDeclaration>> = {
  [SYNC_BATCH]: {
    ...describeType("syncBatch", "capability"),
    operations: [DELETE_SYNC_BATCH],
    reads: {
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
    },
  },
  [SYNC_TARGET]: {
    ...describeType("syncTarget", "capability"),
    reads: {
      list: {
        source: "type",
        parameterMode: "fixed",
        params: {},
        result: syncTargetListShape,
      },
    },
  },
};
