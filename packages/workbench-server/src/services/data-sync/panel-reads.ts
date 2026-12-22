/**
 * Platform projection reads over the governance backend's synchronization data.
 *
 * Reads are exact platform object reads (`platform:SyncBatch`, `platform:SyncTarget`). Each uses the reader's own
 * governance session and the governance project bound to the reader's domain; the browser never supplies a project id
 * or a governance token.
 */
import { createHash } from "node:crypto";
import { z } from "zod";
import { METRIC_VIEW, SYNC_BATCH, SYNC_MODEL, SYNC_TARGET } from "@ontomato/contracts/platform-object-types";
import { ownerReadRegistration } from "../product-panels/registered-data-read";
import { HttpError } from "../../utils/errors";
import type { RegisteredDataReadContext, RegisteredDataReadRegistration } from "../product-panels/registered-data-read";
import { clearGovernanceSessionCache, governanceApi } from "./governance-session";
import { featureReads } from "./sync-features";

export { clearGovernanceSessionCache };

function batchId(context: RegisteredDataReadContext): string {
  const primaryKey = context.selection.primaryKey;
  if (!primaryKey || !/^[1-9]\d*$/.test(primaryKey)) {
    throw new HttpError(400, "Select a synchronization batch before reading its data", "SYNC_BATCH_REQUIRED");
  }
  return primaryKey;
}

function queryText(value: unknown): string | undefined {
  return typeof value === "string" && value.trim() ? value.trim() : undefined;
}

function queryLimit(value: unknown): string {
  if (typeof value !== "number" || !Number.isInteger(value) || value < 1 || value > 100) return "20";
  return String(value);
}

// Match GewuCapabilities.id(domain, "sync-task-metric") (Java name UUID).
// A caller cannot choose a different metric or supply another domain's id.
function taskMetricId(domain: string) {
  const bytes = createHash("md5").update("gewu:1:" + domain + ":sync-task-metric").digest();
  bytes[6] = (bytes[6]! & 15) | 48;
  bytes[8] = (bytes[8]! & 63) | 128;
  return bytes.toString("hex").replace(/^(.{8})(.{4})(.{4})(.{4})(.+)$/, "$1-$2-$3-$4-$5");
}
const count = z.number().int().nonnegative().max(Number.MAX_SAFE_INTEGER);
const taskSummary = z.object({ active_count: count, failed_count: count, execution_active_count: count, execution_failed_count: count }).strict();
const taskOutput = z.object({ rows: z.tuple([z.object({ active: count, failed: count }).strict()]), truncation: z.null().optional() });

export const dataSyncDataReadRegistrations: readonly RegisteredDataReadRegistration[] = [
  ownerReadRegistration(SYNC_BATCH, "taskCounts", ({ owner, params }) => ({
    call: { type: METRIC_VIEW, name: "result", parameters: {
      primaryKey: taskMetricId(owner.domainId), parameters: taskSummary.parse(params.request),
    } },
    present: output => taskOutput.parse(output).rows[0],
  })),
  ...featureReads,
  {
    typeId: SYNC_BATCH,
    method: "list",
    plan: context => ({
      reads: [],
      present: async () => governanceApi(context.owner, "GET", "/data-sync/runs", {
        query: {
          limit: queryLimit(context.params.limit),
          include_source_tables: "false",
          ...(queryText(context.params.status) ? { status: queryText(context.params.status) } : {}),
        },
      }),
    }),
  },
  {
    typeId: SYNC_BATCH,
    method: "record",
    plan: context => ({
      reads: [],
      present: async () => governanceApi(context.owner, "GET", `/application/releases/${batchId(context)}`),
    }),
  },
  {
    typeId: SYNC_BATCH,
    method: "progress",
    plan: context => ({
      reads: [],
      present: async () => governanceApi(context.owner, "GET", `/application/releases/${batchId(context)}/progress`),
    }),
  },
  {
    typeId: SYNC_TARGET,
    method: "list",
    plan: context => ({
      reads: [],
      present: async () => governanceApi(context.owner, "GET", "/application/targets"),
    }),
  },
  {
    typeId: SYNC_TARGET,
    method: "structurePreflight",
    plan: context => ({
      reads: [],
      present: async () => {
        const primaryKey = context.selection.primaryKey;
        if (!primaryKey || !/^[1-9]\d*$/.test(primaryKey)) {
          throw new HttpError(400, "Select a synchronization target before checking its structure", "SYNC_TARGET_REQUIRED");
        }
        return governanceApi(context.owner, "GET", `/application/targets/${primaryKey}/structure-preflight`, {
          query: { refresh: context.params.refresh === true ? "1" : "0" },
        });
      },
    }),
  },
  {
    typeId: SYNC_BATCH,
    method: "preflight",
    plan: context => ({
      reads: [],
      present: async () => {
        if (context.params.request === undefined) {
          throw new HttpError(400, "A release preflight request is required", "SYNC_PREFLIGHT_REQUEST_REQUIRED");
        }
        return governanceApi(context.owner, "POST", "/application/onn-sync-runs/preflight", { body: context.params.request });
      },
    }),
  },
  {
    typeId: SYNC_BATCH,
    method: "execution",
    plan: context => ({
      reads: [],
      present: async () => {
        const primaryKey = context.selection.primaryKey;
        if (!primaryKey || !/^[1-9]\d*$/.test(primaryKey)) {
          throw new HttpError(400, "Select a synchronization run before reading it", "SYNC_RUN_REQUIRED");
        }
        return governanceApi(context.owner, "GET", `/application/onn-sync-runs/${primaryKey}`);
      },
    }),
  },
  {
    typeId: SYNC_TARGET,
    method: "nativeSemanticStatus",
    plan: context => ({
      reads: [],
      present: async () => governanceApi(context.owner, "GET", "/analytics-semantics/native-status"),
    }),
  },
  {
    typeId: SYNC_MODEL,
    method: "list",
    plan: context => ({
      reads: [],
      present: async () => governanceApi(context.owner, "GET", "/ontology/"),
    }),
  },
  {
    typeId: SYNC_MODEL,
    method: "releaseCandidates",
    plan: context => ({
      reads: [],
      present: async () => {
        const primaryKey = context.selection.primaryKey;
        if (!primaryKey || !/^[1-9]\d*$/.test(primaryKey)) {
          throw new HttpError(400, "Select an ontology model before reading its release candidates", "SYNC_MODEL_REQUIRED");
        }
        return governanceApi(context.owner, "GET", `/ontology/${primaryKey}/release-candidates`);
      },
    }),
  },
];
