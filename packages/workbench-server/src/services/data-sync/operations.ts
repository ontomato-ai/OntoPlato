/**
 * Named platform operations over the governance backend's synchronization data.
 *
 * These are the same operations a panel projection or an agent can call. The platform authenticates the caller and
 * applies its normal impact confirmation; the governance backend still checks the reader's project visibility.
 */
import { z } from "zod";
import { DELETE_SYNC_BATCH, SYNC_BATCH } from "@ontomato/contracts/platform-object-types";
import { tForLocale } from "../../i18n";
import { HttpError } from "../../utils/errors";
import type { PanelOperationHost, PanelRecordTarget, PanelWriteServerOperation } from "../product-panels/server-operations";
import { governanceApi } from "./governance-session";

const emptyObjectSchema = z.object({}).strict();
const deleteResultSchema = z.object({ id: z.number().int().positive() }).strict();
const batchTargetSchema = z.object({
  kind: z.literal("object"),
  objectType: z.literal(SYNC_BATCH),
  primaryKey: z.string().min(1),
}).strict();

interface SyncBatchSummary {
  id: number;
  name?: string;
  batch_code?: string;
}

function batchName(record: SyncBatchSummary): string {
  return record.name?.trim() || record.batch_code?.trim() || `#${record.id}`;
}

async function readBatch(host: PanelOperationHost, primaryKey: string): Promise<SyncBatchSummary> {
  if (!/^[1-9]\d*$/.test(primaryKey)) throw new HttpError(400, "Invalid synchronization batch", "SYNC_BATCH_REQUIRED");
  return await governanceApi(host.initiator.owner, "GET", `/application/releases/${primaryKey}`) as SyncBatchSummary;
}

function targetLabel(host: PanelOperationHost, target: PanelRecordTarget): string {
  return `${tForLocale(host.locale, "panels.dataSync.batchLabel")} #${target.primaryKey}`;
}

export const deleteSyncBatchOperation: PanelWriteServerOperation = {
  handlerRef: DELETE_SYNC_BATCH,
  binding: { kind: "PlatformOperation", id: DELETE_SYNC_BATCH },
  labelKey: "panels.dataSync.operations.deleteRecord",
  kind: "action",
  effect: "write",
  batch: false,
  targetType: SYNC_BATCH,
  targetInput: "batch",
  targetSchema: batchTargetSchema,
  targetLabel: async (host, target) => targetLabel(host, target as PanelRecordTarget),
  inspectImpact: {
    handlerRef: `${DELETE_SYNC_BATCH}.inspect-impact`,
    inspect: async (host, [call]) => {
      const target = call!.target as PanelRecordTarget;
      const batch = await readBatch(host, target.primaryKey);
      const name = batchName(batch);
      const language = host.locale ?? host.initiator.credentials.locale;
      return {
        summary: tForLocale(language, "panels.dataSync.impact.deleteRecord", { name }),
        total: 1,
        objects: [{ target: { objectType: SYNC_BATCH, primaryKey: target.primaryKey }, label: name }],
      };
    },
  },
  inputSchema: emptyObjectSchema,
  resultSchema: deleteResultSchema,
  async execute({ locale, executor }, target) {
    const { primaryKey } = target as PanelRecordTarget;
    const batch = await readBatch({ initiator: executor, executor } as PanelOperationHost, primaryKey);
    const name = batchName(batch);
    await governanceApi(executor.owner, "DELETE", `/application/releases/${primaryKey}`);
    const language = locale ?? executor.credentials.locale;
    const object = { objectType: SYNC_BATCH, primaryKey };
    return {
      kind: "success",
      data: { id: Number(primaryKey) },
      message: tForLocale(language, "panels.dataSync.messages.recordDeleted", { name }),
      affected: { objects: [object], objectTypes: [SYNC_BATCH], removed: [object] },
    };
  },
};

export const dataSyncOperations: readonly PanelWriteServerOperation[] = [deleteSyncBatchOperation];
