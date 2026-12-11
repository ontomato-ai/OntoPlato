import { z } from "zod";
import { initialEntryOpeningResultSchema } from "@ontomato/contracts/entry-dependencies";
import { panelFormSaveInputSchema } from "@ontomato/contracts/panel-projection";
import {
  APPLICATION, APPLICATION_EXPORT_PACKAGE, APPLICATION_IMPORT_PACKAGE, APPLICATION_CREATE_DRAFT, APPLICATION_DELETE_DRAFT, APPLICATION_PUBLISH_BUILDER_SOURCE,
  APPLICATION_RESTORE_SOURCE_COMMIT, APPLICATION_ROLLBACK_BUILDER_RELEASE, APPLICATION_SYNC_BUILDER_SOURCE,
  APPLICATION_UPDATE_BUILDER_META,
} from "@ontomato/contracts/platform-object-types";
import { workspaceIdSchema, workspaceRestoreSchema } from "@ontomato/contracts/workspaces";
import { cachedZodToRuntimeJsonSchema } from "../../utils/zod-json-schema";
import type { DeclaredOperation, OperationOwner } from "../product-panels/owner-operation";
import { builderFormHooks, builderOperationCalls, releaseInput } from "./project-operation-calls";
import { builderOperationText } from "./project-operation-locales";

import { panelDownloadReceiptSchema } from "@ontomato/contracts/panel-download";
import { panelFileInputSchema } from "@ontomato/contracts/panel-upload";

const importPackageInput = z.object({ file: panelFileInputSchema }).strict();
const empty = z.object({}).strict();
const publicationResult = z.object({
  appId: z.string(),
  releaseId: workspaceIdSchema,
  commit: workspaceRestoreSchema.shape.commit,
  openingAccess: initialEntryOpeningResultSchema.optional(),
}).strict();

const syncResult = z.object({
  commit: z.string(),
  hasConflicts: z.boolean(),
  conflictFiles: z.array(z.string()),
  mergedPaths: z.array(z.string()),
}).strict();

const schema = (value: z.ZodTypeAny) => cachedZodToRuntimeJsonSchema(value, { effectStrategy: "input" });
const base = { objectType: APPLICATION, effect: "write", batch: false, permission: [] } as const;
const targetKey = { maxLength: 128 };
const action = {
  ...base, kind: "action", target: { source: "input", input: "app" }, targetKey, targetLabelCall: "application",
} as const;
const affectedApplication = { objects: [{ from: "target" }], objectTypes: [APPLICATION] };
const form = {
  ...base, kind: "form.save", target: { source: "draft" }, formBinding: "operation", inputSchema: schema(panelFormSaveInputSchema),
} as const;

const operations = [
  {
    ...action, id: APPLICATION_EXPORT_PACKAGE, effect: "read", labelKey: "panels.appBuilder.exportPackage",
    inputSchema: schema(empty), resultSchema: schema(panelDownloadReceiptSchema), call: { name: "exportPackage" },
  },
  {
    ...base, kind: "action", id: APPLICATION_IMPORT_PACKAGE, target: { source: "none" }, labelKey: "panels.appBuilder.importPackage",
    inputSchema: schema(importPackageInput),
    resultSchema: schema(z.object({ appId: z.string(), name: z.string(), dependencyCount: z.number() }).strict()),
    uploads: [{ input: "/file", accept: [{ mime: "application/zip", extension: ".zip" }], maxBytes: 20 * 1024 * 1024 }],
    call: { name: "importPackage", refusalCode: "APPLICATION_PACKAGE_INVALID" }, impact: { call: "importPackage" },
    result: { objects: [{ from: "data.appId", objectType: APPLICATION }], objectTypes: [APPLICATION], message: { key: "panels.appBuilder.packageImported" } },
  },
  {
    ...form, formTarget: "draft", create: true,
    id: APPLICATION_CREATE_DRAFT, labelKey: "panels.appBuilder.createDraft",
    resultSchema: schema(z.object({ id: z.string().min(1).max(128) }).strict()),
    call: { name: "createDraft", refusal: "form" },
    result: { objects: [{ from: "data.id", objectType: APPLICATION }], objectTypes: [APPLICATION] },
  },
  {
    ...form, targetKey, id: APPLICATION_UPDATE_BUILDER_META, labelKey: "panels.appBuilder.updateMeta",
    resultSchema: schema(empty), call: { name: "updateMeta", refusal: "form" },
    result: { ...affectedApplication, value: {} },
  },
  {
    ...action, id: APPLICATION_DELETE_DRAFT, labelKey: "panels.appBuilder.deleteDraft",
    inputSchema: schema(empty), resultSchema: schema(empty),
    availability: { kind: "owner", plan: "deleteDraft" }, impact: { call: "deleteDraft" },
    call: { name: "deleteDraft", refusalCode: "INVALID_REQUEST" },
    result: { value: {}, objects: [], objectTypes: [APPLICATION], removed: [{ from: "target" }] },
  },
  {
    ...action, id: APPLICATION_RESTORE_SOURCE_COMMIT, labelKey: "panels.appBuilder.restoreCommit",
    inputSchema: schema(workspaceRestoreSchema), resultSchema: schema(empty),
    availability: { kind: "owner", plan: "restore" }, impact: { call: "restore" },
    call: { name: "restore", refusalCode: "INVALID_REQUEST" },
    result: { ...affectedApplication, value: {} },
  },
  {
    ...action, id: APPLICATION_SYNC_BUILDER_SOURCE, labelKey: "panels.appBuilder.syncSource",
    inputSchema: schema(empty), resultSchema: schema(syncResult),
    availability: { kind: "owner", plan: "sync" }, impact: { call: "sync" },
    call: { name: "sync", refusalCode: "INVALID_REQUEST" },
    result: affectedApplication,
  },
  {
    ...form, id: APPLICATION_PUBLISH_BUILDER_SOURCE, labelKey: "panels.appBuilder.publish", formTarget: "draft", create: true,
    resultSchema: schema(publicationResult), call: { name: "publish", refusal: "publish", response: "ownerReceipt" },
    result: { created: false, objects: [{ from: "data.appId", objectType: APPLICATION }], objectTypes: [APPLICATION] },
  },
  {
    ...action, id: APPLICATION_ROLLBACK_BUILDER_RELEASE, labelKey: "panels.appBuilder.rollbackRelease",
    inputSchema: schema(releaseInput), resultSchema: schema(publicationResult),
    availability: { kind: "owner", plan: "rollback" }, impact: { call: "rollback" },
    call: { name: "rollback", refusalCode: "INVALID_REQUEST" },
    result: affectedApplication,
  },
] satisfies DeclaredOperation[];

export const builderProjectOperationOwner: OperationOwner = {
  operations, text: builderOperationText, calls: builderOperationCalls,
  formHooks: builderFormHooks,
  inputSchemas: {
    [APPLICATION_IMPORT_PACKAGE]: importPackageInput,
    [APPLICATION_CREATE_DRAFT]: panelFormSaveInputSchema,
    [APPLICATION_UPDATE_BUILDER_META]: panelFormSaveInputSchema,
    [APPLICATION_PUBLISH_BUILDER_SOURCE]: panelFormSaveInputSchema,
    [APPLICATION_RESTORE_SOURCE_COMMIT]: workspaceRestoreSchema,
  },
};
