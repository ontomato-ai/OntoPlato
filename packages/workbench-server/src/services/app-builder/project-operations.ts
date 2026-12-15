import { z } from "zod";
import {
  APPLICATION_ASSET_MAX_FILE_BYTES,
  APPLICATION_ASSET_UPLOAD_ACCEPT,
  applicationAssetMimeSchema,
  applicationAssetPathSchema,
} from "@ontomato/contracts/application-assets";
import { initialEntryOpeningResultSchema } from "@ontomato/contracts/entry-dependencies";
import { panelFormSaveInputSchema } from "@ontomato/contracts/panel-projection";
import {
  APPLICATION, APPLICATION_EXPORT_PACKAGE, APPLICATION_IMPORT_PACKAGE, APPLICATION_CREATE_DRAFT, APPLICATION_DELETE_DRAFT, APPLICATION_PUBLISH_BUILDER_SOURCE,
  APPLICATION_RESTORE_SOURCE_COMMIT, APPLICATION_ROLLBACK_BUILDER_RELEASE, APPLICATION_SYNC_BUILDER_SOURCE,
  APPLICATION_UPDATE_BUILDER_META, APPLICATION_UPLOAD_BUILDER_ASSET,
} from "@ontomato/contracts/platform-object-types";
import { workspaceIdSchema, workspaceRestoreSchema } from "@ontomato/contracts/workspaces";
import {
  codeRefusal,
  defaultDraftInput,
  draftTargetSchema,
  inspectImpact,
  runWithHttpRefusal,
  selectedTargetSchema,
  targetIdentity,
} from "../product-panels/local-operations";
import type { PanelOperationHost, PanelRecordTarget, PanelServerOperation } from "../product-panels/server-operations";
import {
  builderApplicationLabel,
  builderAvailabilities,
  builderImpacts,
  builderPublishHooks,
  builderWrites,
  formRefusal,
  importPackageRefusal,
  normalizeBuilderImpactError,
  publishRefusal,
  releaseInput,
  uploadAssetRefusal,
} from "./project-operation-calls";

import { panelDownloadReceiptSchema } from "@ontomato/contracts/panel-download";
import { panelFileInputSchema } from "@ontomato/contracts/panel-upload";
import { tForLocale } from "../../i18n";
import { exportBuilderPackage, importBuilderPackage, inspectBuilderPackage } from "./package-service";
import type { PanelUploadedFile } from "../product-panels/upload-store";

const importPackageInput = z.object({ file: panelFileInputSchema }).strict();
const importPackageResult = z.object({ appId: z.string(), name: z.string(), dependencyCount: z.number() }).strict();
const uploadAssetInput = z.object({ file: panelFileInputSchema }).strict();
const uploadAssetResult = z.object({
  path: applicationAssetPathSchema,
  commit: workspaceRestoreSchema.shape.commit,
  size: z.number().int().positive(),
  mime: applicationAssetMimeSchema,
}).strict();
const empty = z.object({}).strict();
const appIdSchema = z.string().min(1).max(128);
const selectedAppTarget = selectedTargetSchema(APPLICATION, appIdSchema);
const createdAppResult = z.object({ id: appIdSchema }).strict();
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

const invalidRequestRefusal = codeRefusal("INVALID_REQUEST");

export const builderProjectOperations: readonly PanelServerOperation[] = [
  {
    handlerRef: APPLICATION_EXPORT_PACKAGE, binding: { kind: "PlatformOperation", id: APPLICATION_EXPORT_PACKAGE },
    labelKey: "panels.appBuilder.exportPackage", kind: "action", effect: "read", batch: false,
    target: { source: "input", input: "app" }, targetType: APPLICATION, targetSchema: selectedAppTarget,
    inputSchema: empty, resultSchema: panelDownloadReceiptSchema,
    execute({ executor }, call) { return exportBuilderPackage(executor.owner, executor.credentials, (call.target as PanelRecordTarget).primaryKey); },
  },
  {
    handlerRef: APPLICATION_IMPORT_PACKAGE, binding: { kind: "PlatformOperation", id: APPLICATION_IMPORT_PACKAGE },
    labelKey: "panels.appBuilder.importPackage", kind: "action", effect: "write", batch: false,
    targetType: APPLICATION, targetSchema: z.null(), inputSchema: importPackageInput, resultSchema: importPackageResult,
    uploads: [{ input: "/file", accept: [{ mime: "application/zip", extension: ".zip" }], maxBytes: 20 * 1024 * 1024 }],
    inspectImpact: inspectImpact(APPLICATION_IMPORT_PACKAGE, async ({ initiator, locale }, [call]) => {
      try {
        const inspected = await inspectBuilderPackage(initiator.owner, initiator.credentials, (call.input.file as PanelUploadedFile).bytes, locale);
        const dependencies = inspected.dependencyChecks
          .map(item => `${item.kind}${item.source ? `(${item.source})` : ""}: ${item.id} [${item.state}]`)
          .join("; ") || tForLocale(locale, "panels.appBuilder.packageNoDependencies");
        return { summary: tForLocale(locale, "panels.appBuilder.packageImportImpact", { name: inspected.manifest.name, count: inspected.dependencies.length, dependencies }), total: 1, objects: [] };
      } catch (error) {
        normalizeBuilderImpactError(error, locale ?? initiator.credentials.locale, "APPLICATION_PACKAGE_INVALID");
      }
    }),
    execute(host: PanelOperationHost, _target: null, input: Record<string, unknown>) {
      return runWithHttpRefusal(async () => {
        const data = importPackageResult.parse(await importBuilderPackage(host.executor.owner, host.executor.credentials, (input.file as PanelUploadedFile).bytes, host.locale));
        const created = { objectType: APPLICATION, primaryKey: data.appId };
        return { kind: "success", data, created, affected: { objects: [created], objectTypes: [APPLICATION] }, message: tForLocale(host.locale, "panels.appBuilder.packageImported") };
      }, error => importPackageRefusal(error, host));
    },
  },
  {
    handlerRef: APPLICATION_CREATE_DRAFT,
    binding: { kind: "PlatformOperation", id: APPLICATION_CREATE_DRAFT },
    labelKey: "panels.appBuilder.createDraft",
    kind: "form.save",
    effect: "write",
    batch: false,
    create: true,
    targetType: APPLICATION,
    targetSchema: draftTargetSchema,
    inputSchema: panelFormSaveInputSchema,
    resultSchema: createdAppResult,
    draftInput: defaultDraftInput,
    execute(host, _target, input) {
      return runWithHttpRefusal(async () => {
        const data = createdAppResult.parse(await builderWrites.createDraft(host, panelFormSaveInputSchema.parse(input)));
        const created = { objectType: APPLICATION, primaryKey: data.id };
        return { kind: "success", data, created, affected: { objects: [created], objectTypes: [APPLICATION] } };
      }, formRefusal);
    },
  },
  {
    handlerRef: APPLICATION_UPDATE_BUILDER_META,
    binding: { kind: "PlatformOperation", id: APPLICATION_UPDATE_BUILDER_META },
    labelKey: "panels.appBuilder.updateMeta",
    kind: "form.save",
    effect: "write",
    batch: false,
    targetType: APPLICATION,
    targetSchema: selectedAppTarget,
    inputSchema: panelFormSaveInputSchema,
    resultSchema: empty,
    draftInput: defaultDraftInput,
    execute(host, target, input) {
      return runWithHttpRefusal(async () => {
        const recordTarget = target as PanelRecordTarget;
        await builderWrites.updateMeta(host, recordTarget, panelFormSaveInputSchema.parse(input));
        return {
          kind: "success",
          data: {},
          affected: { objects: [targetIdentity(recordTarget)], objectTypes: [APPLICATION] },
        };
      }, formRefusal);
    },
  },
  {
    handlerRef: APPLICATION_DELETE_DRAFT,
    binding: { kind: "PlatformOperation", id: APPLICATION_DELETE_DRAFT },
    labelKey: "panels.appBuilder.deleteDraft",
    kind: "action",
    effect: "write",
    batch: false,
    targetType: APPLICATION,
    targetInput: "app",
    targetSchema: selectedAppTarget,
    targetLabel: builderApplicationLabel,
    availability: builderAvailabilities.deleteDraft,
    inspectImpact: inspectImpact(APPLICATION_DELETE_DRAFT, builderImpacts.deleteDraft),
    inputSchema: empty,
    resultSchema: empty,
    execute(host, target) {
      return runWithHttpRefusal(async () => {
        const recordTarget = target as PanelRecordTarget;
        await builderWrites.deleteDraft(host, recordTarget);
        return {
          kind: "success",
          data: {},
          affected: { objects: [], objectTypes: [APPLICATION], removed: [targetIdentity(recordTarget)] },
        };
      }, invalidRequestRefusal);
    },
  },
  {
    handlerRef: APPLICATION_RESTORE_SOURCE_COMMIT,
    binding: { kind: "PlatformOperation", id: APPLICATION_RESTORE_SOURCE_COMMIT },
    labelKey: "panels.appBuilder.restoreCommit",
    kind: "action",
    effect: "write",
    batch: false,
    targetType: APPLICATION,
    targetInput: "app",
    targetSchema: selectedAppTarget,
    targetLabel: builderApplicationLabel,
    availability: builderAvailabilities.restore,
    inspectImpact: inspectImpact(APPLICATION_RESTORE_SOURCE_COMMIT, builderImpacts.restore),
    inputSchema: workspaceRestoreSchema,
    resultSchema: empty,
    execute(host, target, input, _intentId, basis) {
      return runWithHttpRefusal(async () => {
        const recordTarget = target as PanelRecordTarget;
        await builderWrites.restore(host, recordTarget, workspaceRestoreSchema.parse(input), basis);
        return {
          kind: "success",
          data: {},
          affected: { objects: [targetIdentity(recordTarget)], objectTypes: [APPLICATION] },
        };
      }, invalidRequestRefusal);
    },
  },
  {
    handlerRef: APPLICATION_SYNC_BUILDER_SOURCE,
    binding: { kind: "PlatformOperation", id: APPLICATION_SYNC_BUILDER_SOURCE },
    labelKey: "panels.appBuilder.syncSource",
    kind: "action",
    effect: "write",
    batch: false,
    targetType: APPLICATION,
    targetInput: "app",
    targetSchema: selectedAppTarget,
    targetLabel: builderApplicationLabel,
    availability: builderAvailabilities.sync,
    inspectImpact: inspectImpact(APPLICATION_SYNC_BUILDER_SOURCE, builderImpacts.sync),
    inputSchema: empty,
    resultSchema: syncResult,
    execute(host, target, _input, _intentId, basis) {
      return runWithHttpRefusal(async () => {
        const recordTarget = target as PanelRecordTarget;
        const data = syncResult.parse(await builderWrites.sync(host, recordTarget, basis));
        return {
          kind: "success",
          data,
          affected: { objects: [targetIdentity(recordTarget)], objectTypes: [APPLICATION] },
        };
      }, invalidRequestRefusal);
    },
  },
  {
    handlerRef: APPLICATION_PUBLISH_BUILDER_SOURCE,
    binding: { kind: "PlatformOperation", id: APPLICATION_PUBLISH_BUILDER_SOURCE },
    labelKey: "panels.appBuilder.publish",
    kind: "form.save",
    effect: "write",
    batch: false,
    create: true,
    targetType: APPLICATION,
    targetSchema: draftTargetSchema,
    inputSchema: panelFormSaveInputSchema,
    resultSchema: publicationResult,
    draftInput: defaultDraftInput,
    ...builderPublishHooks,
    execute(host, _target, input) {
      return runWithHttpRefusal(async () => {
        const receipt = await builderWrites.publish(host, panelFormSaveInputSchema.parse(input));
        if (receipt.kind !== "success") return receipt;
        const data = publicationResult.parse(receipt.data);
        return {
          kind: "success",
          data,
          ...(receipt.message !== undefined && { message: receipt.message }),
          affected: { objects: [{ objectType: APPLICATION, primaryKey: data.appId }], objectTypes: [APPLICATION] },
        };
      }, error => publishRefusal(error, host));
    },
  },
  {
    handlerRef: APPLICATION_ROLLBACK_BUILDER_RELEASE,
    binding: { kind: "PlatformOperation", id: APPLICATION_ROLLBACK_BUILDER_RELEASE },
    labelKey: "panels.appBuilder.rollbackRelease",
    kind: "action",
    effect: "write",
    batch: false,
    targetType: APPLICATION,
    targetInput: "app",
    targetSchema: selectedAppTarget,
    targetLabel: builderApplicationLabel,
    availability: builderAvailabilities.rollback,
    inspectImpact: inspectImpact(APPLICATION_ROLLBACK_BUILDER_RELEASE, builderImpacts.rollback),
    inputSchema: releaseInput,
    resultSchema: publicationResult,
    execute(host, target, input) {
      return runWithHttpRefusal(async () => {
        const recordTarget = target as PanelRecordTarget;
        const data = publicationResult.parse(await builderWrites.rollback(host, recordTarget, releaseInput.parse(input)));
        return {
          kind: "success",
          data,
          affected: { objects: [targetIdentity(recordTarget)], objectTypes: [APPLICATION] },
        };
      }, invalidRequestRefusal);
    },
  },
  {
    handlerRef: APPLICATION_UPLOAD_BUILDER_ASSET,
    binding: { kind: "PlatformOperation", id: APPLICATION_UPLOAD_BUILDER_ASSET },
    labelKey: "panels.appBuilder.uploadAsset",
    kind: "action",
    effect: "write",
    batch: false,
    targetType: APPLICATION,
    targetInput: "app",
    targetSchema: selectedAppTarget,
    targetLabel: builderApplicationLabel,
    availability: builderAvailabilities.uploadAsset,
    uploads: [{ input: "/file", accept: [...APPLICATION_ASSET_UPLOAD_ACCEPT], maxBytes: APPLICATION_ASSET_MAX_FILE_BYTES }],
    inputSchema: uploadAssetInput,
    resultSchema: uploadAssetResult,
    execute(host: PanelOperationHost, target, input: Record<string, unknown>) {
      return runWithHttpRefusal(async () => {
        const recordTarget = target as PanelRecordTarget;
        const data = uploadAssetResult.parse(
          await builderWrites.uploadAsset(host, recordTarget, input.file as PanelUploadedFile),
        );
        return {
          kind: "success",
          data,
          affected: { objects: [targetIdentity(recordTarget)], objectTypes: [APPLICATION] },
          message: tForLocale(host.locale, "panels.appBuilder.assetUploaded", { path: data.path }),
        };
      }, error => uploadAssetRefusal(error, host));
    },
  },
];
