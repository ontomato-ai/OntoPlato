import { z } from "zod";
import { runtimeJsonObjectSchema, runtimeJsonValueSchema, type RuntimeJsonObject } from "@ontomato/contracts/agent-runtime-values";
import { hostedAppIdSchema } from "@ontomato/contracts/workspaces";
import {
  MARKET, MARKET_OPERATIONS, marketApplicationExportRequestSchema, marketApplyRequestSchema,
} from "@ontomato/contracts/market";
import { APPLICATION } from "@ontomato/contracts/platform-object-types";
import { panelDownloadReceiptSchema } from "@ontomato/contracts/panel-download";
import { panelOwnerReceiptSchema } from "@ontomato/contracts/panel-agent";
import { panelReadOperationJsonResultSchema, panelReadOperationResultSchema } from "@ontomato/contracts/panel-operations";
import { panelFilesInputSchema, PANEL_UPLOAD_MAX_FILES, type PanelUploadDeclaration } from "@ontomato/contracts/panel-upload";
import { exportMarketApplication, previewMarketApplicationExport } from "../app-builder/market-export";
import { localReadRegistration } from "../product-panels/registered-data-read";
import type { PanelOperationActor, PanelOperationHost, PanelServerOperation, PanelReadServerOperation } from "../product-panels/server-operations";
import type { PanelUploadedFile } from "../product-panels/upload-store";
import { MARKET_PACKAGE_BYTE_LIMIT } from "./manifest";
import {
  applyMarket, inspectMarketArchives, marketError, preflightMarket, preflightMarketUninstall,
  readMarketInventory, transferMarketApplication, uninstallFromMarket,
} from "./use-cases";

const packages: PanelUploadDeclaration = {
  input: "/packages",
  accept: [{ mime: "application/zip", extension: ".zip" }],
  maxBytes: MARKET_PACKAGE_BYTE_LIMIT,
  maxFiles: PANEL_UPLOAD_MAX_FILES,
  group: "market-packages",
};
const uploadInput = z.object({ packages: panelFilesInputSchema }).strict();
const packageRequest = uploadInput.extend({ request: marketApplyRequestSchema }).strict();
const instance = z.object({ instanceId: z.string().uuid() }).strict();
const app = z.object({ appId: hostedAppIdSchema }).strict();
const exportInput = app.extend({ request: marketApplicationExportRequestSchema }).strict();

function operation(key: keyof typeof MARKET_OPERATIONS) {
  const handlerRef = MARKET_OPERATIONS[key];
  return { handlerRef, binding: { kind: "PlatformOperation" as const, id: handlerRef },
    labelKey: `panels.market.${key}`, kind: "action" as const, batch: false as const, targetSchema: z.null() };
}

function files(input: Record<string, unknown>) {
  return (input.packages as PanelUploadedFile[]).map(file => file.bytes);
}

function caller(executor: PanelOperationActor) {
  return { userId: executor.owner.userId, credentials: executor.credentials };
}

function read(key: keyof typeof MARKET_OPERATIONS, inputSchema: z.ZodType<RuntimeJsonObject>,
  execute: PanelReadServerOperation["execute"], withFiles = false): PanelReadServerOperation {
  return { ...operation(key), effect: "read", target: { source: "none" }, targetSchema: z.undefined(), inputSchema,
    resultSchema: key === "exportApplication" ? panelReadOperationResultSchema : panelReadOperationJsonResultSchema,
    ...(withFiles && { uploads: [packages] }), execute };
}

function json(value: unknown) {
  return { kind: "json" as const, value: runtimeJsonValueSchema.parse(value) };
}

async function readAnswer(action: () => Promise<unknown>) {
  try {
    return json({ success: true, data: await action() });
  } catch (error) {
    const { cause, status, body } = marketError(error);
    if (status >= 500) throw cause;
    return json(body);
  }
}

async function write(action: () => Promise<unknown>) {
  try {
    return panelOwnerReceiptSchema.parse({ kind: "success", data: runtimeJsonObjectSchema.parse(await action()) });
  } catch (error) {
    const { status, body } = marketError(error);
    return panelOwnerReceiptSchema.parse({
      kind: status < 500 ? "refusal" : "failure", code: body.error.code,
      message: body.error.message ?? body.error.code, error: body.error,
      ...(body.details && { details: body.details }),
    });
  }
}

export const marketPanelOperations: readonly PanelServerOperation[] = [
  read("inspect", uploadInput, async ({ executor }, { input }) =>
    readAnswer(() => inspectMarketArchives(caller(executor), files(input))), true),
  read("preflight", packageRequest, async ({ executor }, { input }) =>
    readAnswer(() => preflightMarket(caller(executor), input.request as z.infer<typeof marketApplyRequestSchema>, files(input))), true),
  { ...operation("apply"), effect: "write", uploads: [packages], inputSchema: packageRequest,
    resultSchema: panelOwnerReceiptSchema,
    execute: ({ executor }: PanelOperationHost, _target: null, input: Record<string, unknown>) => write(() =>
      applyMarket(caller(executor), input.request as z.infer<typeof marketApplyRequestSchema>, files(input))) },
  read("uninstallPreflight", instance, async ({ executor }, { input }) =>
    readAnswer(() => preflightMarketUninstall(caller(executor), input.instanceId as string))),
  { ...operation("uninstall"), effect: "write", inputSchema: instance, resultSchema: panelOwnerReceiptSchema,
    execute: ({ executor }: PanelOperationHost, _target: null, input: Record<string, unknown>) => write(() => uninstallFromMarket(caller(executor), input.instanceId as string)) },
  { ...read("exportApplication", exportInput, async ({ executor }, { input }) => {
    const request = input.request as z.infer<typeof marketApplicationExportRequestSchema>;
    const bytes = await exportMarketApplication(executor.owner, executor.credentials, input.appId as string, request);
    return { kind: "file", bytes, mime: "application/zip", suggestedName: `${input.appId}-${request.version}.zip` };
  }), resultSchema: panelDownloadReceiptSchema },
  { ...operation("localMaintenance"), effect: "write", inputSchema: app, resultSchema: panelOwnerReceiptSchema,
    execute: ({ executor }: PanelOperationHost, _target: null, input: Record<string, unknown>) => write(async () => {
      await transferMarketApplication(executor.credentials, input.appId as string);
      return { appId: input.appId };
    }) },
];

export const marketDataReads = [
  localReadRegistration(MARKET, "inventory", {
    read: (_owner, _visibility, _facts, credentials) => readMarketInventory(credentials),
  }),
  localReadRegistration(APPLICATION, "marketExport", {
    read: (owner, _visibility, _facts, credentials, key) => previewMarketApplicationExport(owner, credentials, key!),
  }),
];
