/**
 * Platform projection reads over the governance backend's synchronization data.
 *
 * Reads are exact platform object reads (`platform:SyncBatch`, `platform:SyncTarget`). Each uses the reader's own
 * governance session and the governance project bound to the reader's domain; the browser never supplies a project id
 * or a governance token.
 */
import { SYNC_BATCH, SYNC_MODEL, SYNC_TARGET } from "@ontomato/contracts/platform-object-types";
import { HttpError } from "../../utils/errors";
import type { RegisteredDataReadContext, RegisteredDataReadRegistration } from "../product-panels/registered-data-read";
import { clearGovernanceSessionCache, governanceApi } from "./governance-session";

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

export const dataSyncDataReadRegistrations: readonly RegisteredDataReadRegistration[] = [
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
    method: "smartqaDomainStatus",
    plan: context => ({
      reads: [],
      present: async () => governanceApi(context.owner, "GET", "/application/smartqa/domain-status"),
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
