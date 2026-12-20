/**
 * Platform projection reads over the governance backend's synchronization data.
 *
 * Reads are exact platform object reads (`platform:SyncBatch`, `platform:SyncTarget`). Each uses the reader's own
 * governance session and the governance project bound to the reader's domain; the browser never supplies a project id
 * or a governance token.
 */
import { SYNC_BATCH, SYNC_TARGET } from "@ontomato/contracts/platform-object-types";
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
];
