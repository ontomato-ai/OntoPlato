/**
 * Named platform operations over the governance backend's synchronization data.
 *
 * These are the same operations a panel projection or an agent can call. The platform authenticates the caller and
 * applies its normal impact confirmation; the governance backend still checks the reader's project visibility.
 */
import { z } from "zod";
import type { RuntimeJsonValue } from "@ontomato/contracts/agent-runtime-values";
import { CANCEL_SYNC_RELEASE, CREATE_SYNC_RELEASE, DELETE_SYNC_BATCH, PREPARE_SYNC_REBUILD_TARGET, SYNC_BATCH, SYNC_TARGET } from "@ontomato/contracts/platform-object-types";
import { tForLocale } from "../../i18n";
import { HttpError } from "../../utils/errors";
import type { PanelOperationHost, PanelRecordTarget, PanelWriteServerOperation } from "../product-panels/server-operations";
import { governanceApi } from "./governance-session";
import { featureActions, oncePerIntent } from "./sync-features";

const emptyObjectSchema = z.object({}).strict();
const deleteResultSchema = z.object({ id: z.number().int().positive() }).strict();
const batchTargetSchema = z.object({
  kind: z.literal("object"),
  objectType: z.literal(SYNC_BATCH),
  primaryKey: z.string().min(1),
}).strict();
const targetTargetSchema = z.object({
  kind: z.literal("object"),
  objectType: z.literal(SYNC_TARGET),
  primaryKey: z.string().min(1),
}).strict();
const createRequestSchema = z.object({ request: z.record(z.string(), z.unknown()) }).strict();
const prepareRebuildInputSchema = z.object({ releaseCandidateId: z.number().int().positive() }).strict();
const looseObjectSchema = z.record(z.string(), z.unknown());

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

function targetLabelText(host: PanelOperationHost, labelKey: string, primaryKey: string): string {
  return `${tForLocale(host.locale, labelKey)} #${primaryKey}`;
}

export const createSyncReleaseOperation: PanelWriteServerOperation = {
  handlerRef: CREATE_SYNC_RELEASE,
  binding: { kind: "PlatformOperation", id: CREATE_SYNC_RELEASE },
  labelKey: "panels.dataSync.operations.createRelease",
  kind: "action",
  effect: "write",
  batch: false,
  targetType: SYNC_TARGET,
  targetInput: "target",
  targetSchema: targetTargetSchema,
  targetLabel: async (host, target) => targetLabelText(host, "panels.dataSync.targetLabel", (target as PanelRecordTarget).primaryKey),
  inspectImpact: {
    handlerRef: `${CREATE_SYNC_RELEASE}.inspect-impact`,
    inspect: async (host, [call]) => {
      const target = call!.target as PanelRecordTarget;
      const language = host.locale ?? host.initiator.credentials.locale;
      return {
        summary: tForLocale(language, "panels.dataSync.impact.createRelease"),
        total: 1,
        objects: [{
          target: { objectType: SYNC_TARGET, primaryKey: target.primaryKey },
          label: `${tForLocale(language, "panels.dataSync.targetLabel")} #${target.primaryKey}`,
        }],
      };
    },
  },
  inputSchema: createRequestSchema,
  resultSchema: looseObjectSchema,
  async execute({ locale, executor }, target, input, intentId) {
    const { request } = createRequestSchema.parse(input);
    const selected = (target as PanelRecordTarget).primaryKey;
    if (String(request.target_id) !== selected || !/^[1-9]\d*$/.test(selected) || "target_ids" in request
        || "project_id" in request || "projectId" in request) {
      throw new HttpError(400, "提交范围与已确认的同步目标不符", "SYNC_TARGET_MISMATCH");
    }
    const created = await oncePerIntent(executor.owner, CREATE_SYNC_RELEASE, selected, intentId,
      () => governanceApi(executor.owner, "POST", "/application/onn-sync-runs", { body: request }));
    if (!created || typeof created !== "object" || Array.isArray(created)) {
      throw new HttpError(502, "The governance backend returned an unexpected synchronization run", "SYNC_RUN_RESPONSE_INVALID");
    }
    const language = locale ?? executor.credentials.locale;
    const object = { objectType: SYNC_TARGET, primaryKey: (target as PanelRecordTarget).primaryKey };
    return {
      kind: "success",
      data: created as Record<string, RuntimeJsonValue>,
      message: tForLocale(language, "panels.dataSync.messages.releaseStarted"),
      affected: { objects: [object], objectTypes: [SYNC_TARGET] },
    };
  },
};

export const cancelSyncReleaseOperation: PanelWriteServerOperation = {
  handlerRef: CANCEL_SYNC_RELEASE,
  binding: { kind: "PlatformOperation", id: CANCEL_SYNC_RELEASE },
  labelKey: "panels.dataSync.operations.cancelRelease",
  kind: "action",
  effect: "write",
  batch: false,
  targetType: SYNC_BATCH,
  targetInput: "batchTarget",
  targetSchema: batchTargetSchema,
  targetLabel: async (host, target) => targetLabel(host, target as PanelRecordTarget),
  inspectImpact: {
    handlerRef: `${CANCEL_SYNC_RELEASE}.inspect-impact`,
    inspect: async (host, [call]) => {
      const target = call!.target as PanelRecordTarget;
      const language = host.locale ?? host.initiator.credentials.locale;
      const label = `${tForLocale(language, "panels.dataSync.batchLabel")} #${target.primaryKey}`;
      return {
        summary: tForLocale(language, "panels.dataSync.impact.cancelRelease", { name: label }),
        total: 1,
        objects: [{ target: { objectType: SYNC_BATCH, primaryKey: target.primaryKey }, label }],
      };
    },
  },
  inputSchema: emptyObjectSchema,
  resultSchema: looseObjectSchema,
  async execute({ locale, executor }, target) {
    const { primaryKey } = target as PanelRecordTarget;
    if (!/^[1-9]\d*$/.test(primaryKey)) throw new HttpError(400, "Invalid synchronization run", "SYNC_RUN_REQUIRED");
    const cancelled = await governanceApi(executor.owner, "POST", `/application/onn-sync-runs/${primaryKey}/cancel`, { body: {} });
    const language = locale ?? executor.credentials.locale;
    const object = { objectType: SYNC_BATCH, primaryKey };
    const data = cancelled && typeof cancelled === "object" && !Array.isArray(cancelled) ? cancelled as Record<string, RuntimeJsonValue> : {};
    return {
      kind: "success",
      data,
      message: tForLocale(language, "panels.dataSync.messages.runCancelled"),
      affected: { objects: [object], objectTypes: [SYNC_BATCH] },
    };
  },
};

export const prepareSyncRebuildTargetOperation: PanelWriteServerOperation = {
  handlerRef: PREPARE_SYNC_REBUILD_TARGET,
  binding: { kind: "PlatformOperation", id: PREPARE_SYNC_REBUILD_TARGET },
  labelKey: "panels.dataSync.operations.prepareRebuildTarget",
  kind: "action",
  effect: "write",
  batch: false,
  targetType: SYNC_TARGET,
  targetInput: "target",
  targetSchema: targetTargetSchema,
  targetLabel: async (host, target) => targetLabelText(host, "panels.dataSync.targetLabel", (target as PanelRecordTarget).primaryKey),
  inspectImpact: {
    handlerRef: `${PREPARE_SYNC_REBUILD_TARGET}.inspect-impact`,
    inspect: async (host, [call]) => {
      const target = call!.target as PanelRecordTarget;
      const language = host.locale ?? host.initiator.credentials.locale;
      return {
        summary: tForLocale(language, "panels.dataSync.impact.prepareRebuildTarget"),
        total: 1,
        objects: [{
          target: { objectType: SYNC_TARGET, primaryKey: target.primaryKey },
          label: `${tForLocale(language, "panels.dataSync.targetLabel")} #${target.primaryKey}`,
        }],
      };
    },
  },
  inputSchema: prepareRebuildInputSchema,
  resultSchema: looseObjectSchema,
  async execute({ locale, executor }, target, input) {
    const { releaseCandidateId } = prepareRebuildInputSchema.parse(input);
    const primaryKey = (target as PanelRecordTarget).primaryKey;
    if (!/^[1-9]\d*$/.test(primaryKey)) throw new HttpError(400, "Invalid synchronization target", "SYNC_TARGET_REQUIRED");
    const prepared = await governanceApi(executor.owner, "POST", `/application/targets/${primaryKey}/prepare-rebuild`, {
      query: { release_candidate_id: String(releaseCandidateId) },
    });
    if (!prepared || typeof prepared !== "object" || Array.isArray(prepared)) {
      throw new HttpError(502, "The governance backend returned an unexpected rebuild response", "SYNC_REBUILD_RESPONSE_INVALID");
    }
    const language = locale ?? executor.credentials.locale;
    return {
      kind: "success",
      data: prepared as Record<string, RuntimeJsonValue>,
      message: tForLocale(language, "panels.dataSync.messages.rebuildPrepared"),
      affected: { objects: [{ objectType: SYNC_TARGET, primaryKey }], objectTypes: [SYNC_TARGET] },
    };
  },
};

const nativeSemanticInput = z.object({ project_id: z.number().int().positive() }).strict();

export const publishNativeSemanticsOperation: PanelWriteServerOperation = {
  handlerRef: "sync.tools.publishSemantics",
  binding: { kind: "PlatformOperation", id: "sync.tools.publishSemantics" },
  labelKey: "panels.dataSync.operations.publishSemantics",
  kind: "action",
  effect: "write",
  batch: false,
  targetSchema: z.null(),
  inputSchema: nativeSemanticInput,
  resultSchema: looseObjectSchema,
  async execute(host: PanelOperationHost, _target: null, input: Record<string, unknown>, intentId: string) {
    const { locale, executor } = host;
    const { project_id } = nativeSemanticInput.parse(input);
    const { projectId } = await import("./governance-session").then(({ governanceSession }) => governanceSession(executor.owner));
    if (project_id !== projectId) throw new HttpError(403, "问数语义发布项目与当前会话不一致", "SEMANTIC_PROJECT_SCOPE_INVALID");
    const receipt = await oncePerIntent(executor.owner, "sync.tools.publishSemantics", String(projectId), intentId,
      () => governanceApi(executor.owner, "POST", "/analytics-semantics/publish-native", { body: { project_id: projectId } }));
    const data = receipt && typeof receipt === "object" && !Array.isArray(receipt)
      ? receipt as Record<string, RuntimeJsonValue> : {};
    return {
      kind: "success" as const,
      data,
      message: tForLocale(locale ?? executor.credentials.locale, "panels.dataSync.messages.semanticsPublished"),
    };
  },
};

export const dataSyncOperations: readonly PanelWriteServerOperation[] = [
  ...featureActions.filter(operation => operation.binding.id !== "sync.tools.publishSemantics" && operation.binding.id !== "sync.tools.pullSemantics"),
  deleteSyncBatchOperation, createSyncReleaseOperation, cancelSyncReleaseOperation, prepareSyncRebuildTargetOperation,
  publishNativeSemanticsOperation,
];
