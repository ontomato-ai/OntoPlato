import path from "node:path";
import { z } from "zod";
import { runtimeJsonObjectSchema } from "@ontomato/contracts/agent-runtime-values";
import { panelDownloadBasenameSchema, panelDownloadReceiptSchema } from "@ontomato/contracts/panel-download";
import { panelReadParameterSchemas } from "@ontomato/contracts/panel-projection";
import { panelFileInputSchema } from "@ontomato/contracts/panel-upload";
import { MARKET } from "@ontomato/contracts/market";
import {
  AGENT_DEFINITION,
  DELETE_SKILL,
  DOWNLOAD_PLATFORM_SKILLS,
  DOWNLOAD_SKILL_FILE,
  EXPORT_SKILL,
  IMPORT_SKILL,
  SKILL,
} from "@ontomato/contracts/platform-object-types";
import type { SkillWriteRestriction } from "@ontomato/contracts/skills";
import { workbenchManagement } from "@ontomato/contracts/workbench-management";
import { formatInvalidSkillPackageMessage } from "../../core/skills/error-message";
import { InvalidSkillPackageError } from "../../core/skills/manifest";
import { skillWriteRestriction } from "../../core/skills/types";
import { HttpError } from "../../utils/errors";
import { tForLocale as text } from "../../i18n";
import { objectDecisionSchema, type Decision } from "../product-governance/authorization";
import {
  doneMessage,
  httpRefusal,
  inspectImpact,
  runWithHttpRefusal,
  selectedTargetSchema,
  targetIdentity,
} from "../product-panels/local-operations";
import { readyPayload } from "../product-panels/registered-data-read";
import type {
  PanelImpactInspector, PanelOperationActor, PanelOperationAvailability, PanelOperationHost, PanelRecordTarget, PanelServerOperation,
} from "../product-panels/server-operations";
import { readPanelUploadedBytes, type PanelUploadedFile } from "../product-panels/upload-store";
import { hasMarketManifest } from "../market/manifest";
import { marketInstaller } from "../market/use-cases";
import { importMarketSkillArchive } from "./market-owner";
import {
  canSelfIssueApiKey,
  defaultPlatformSkillLanguage,
  finalizePlatformSkillBundle,
  PLATFORM_SKILL_LANGUAGES,
  preparePlatformSkillBundle,
} from "./platform-packages";

const empty = z.object({}).strict();
const downloadFileInput = z.object({
  path: panelReadParameterSchemas.skillFilePath,
}).strict();
const downloadPlatformBundleInput = z.object({
  language: z.enum(PLATFORM_SKILL_LANGUAGES).optional(),
  includeApiKey: z.boolean().optional(),
}).strict();
const createdOwnApiKeyResponse = z.object({
  success: z.boolean().optional(),
  message: z.string().nullish(),
  data: z.object({ apiKey: z.string().min(1) }).nullish(),
});
const importInput = z.object({
  file: panelFileInputSchema,
  overwrite: z.boolean().optional(),
}).strict();
const importResult = z.object({ id: z.string(), title: z.string() }).strict();
const selectedSkillTarget = selectedTargetSchema(SKILL);
const loadSkillManager = async () => (await import("./skill-manager")).skillManager;

function downloadSuggestedName(requestedPath: string): string {
  const base = path.posix.basename(requestedPath).replace(/^\.+/, "");
  const candidate = base.length > 0 ? base : "download.bin";
  const parsed = panelDownloadBasenameSchema.safeParse(candidate);
  return parsed.success ? parsed.data : "download.bin";
}

function readOnlyReason(restriction: Exclude<SkillWriteRestriction, null>, locale?: string) {
  return restriction.kind === "public"
    ? text(locale, "panels.skill.readOnlyPublic")
    : text(locale, "panels.skill.readOnlyProvider", { provider: restriction.providerName });
}

export function skillDeleteRefusal(restriction: SkillWriteRestriction, locale?: string) {
  if (restriction) return { reason: readOnlyReason(restriction, locale) };
}

const deleteAvailability: PanelOperationAvailability<Decision, SkillWriteRestriction> = {
  shared: {
    reads: [{ call: { type: SKILL, name: "deleteAccess", parameters: {} } }],
    facts: ([result]) => objectDecisionSchema.parse(readyPayload(result).payload),
  },
  async local(targets, { owner, credentials }, decision) {
    if (!decision.allowed) return targets.map(() => null);
    const { readSkillView } = await import("./view");
    const { registry } = await readSkillView(owner.domainId, credentials);
    return targets.map(target => {
      const skill = registry.getSkillById(target!.primaryKey);
      return skill ? skillWriteRestriction(skill) : null;
    });
  },
  refuse: ({ shared: decision, facts: restriction, locale }) =>
    decision.allowed ? skillDeleteRefusal(restriction, locale) : { reason: decision.reason },
};

async function referenceAccess({ owner, credentials }: PanelOperationActor) {
  const { filterReadableAgentDefinitions } = await import("../assistant/definitions");
  return {
    credentials,
    readableAgentIds: (ids: readonly string[]) => filterReadableAgentDefinitions(owner, credentials, ids),
  };
}

// The panel host resolves the public file reference against the staging store before calling the owner.
type ImportedSkillInput = Omit<z.infer<typeof importInput>, "file"> & { file: PanelUploadedFile };

const inspectImport: PanelImpactInspector["inspect"] = async ({ initiator: { owner, credentials }, locale }, [call]) => {
  const { file, overwrite } = call.input as ImportedSkillInput;
  const bytes = await readPanelUploadedBytes(file, locale);
  let existing;
  try {
    existing = await (await loadSkillManager()).inspectImport(owner.domainId, bytes, credentials, overwrite === true);
  } catch (error) {
    // The write reports an invalid package as a refusal. There is nothing to confirm.
    if (error instanceof InvalidSkillPackageError) return null;
    throw error;
  }
  if (!existing) return null;
  return {
    summary: text(locale, "panels.confirmation.overwriteSkillImpact", { skill: existing.title }),
    objects: [{ target: { objectType: SKILL, primaryKey: existing.id }, label: existing.title }],
    total: 1,
  };
};

const inspectDelete: PanelImpactInspector["inspect"] = async ({ initiator, locale }, [call]) => {
  const { primaryKey } = call.target as PanelRecordTarget;
  const agents = await (await loadSkillManager()).getDeleteSkillReferences(
    initiator.owner.domainId, primaryKey, await referenceAccess(initiator),
  );
  if (agents === null) return null;
  return {
    summary: text(locale, "panels.confirmation.deleteSkillImpact", { count: agents.length }),
    objects: agents.map(agent => ({
      target: { objectType: AGENT_DEFINITION, primaryKey: agent.id },
      label: agent.name,
    })),
    total: agents.length,
  };
};

function writeRefusal(error: HttpError, locale: string | undefined, defaultCode: string) {
  const message = error.code === "PUBLIC_SKILL_READ_ONLY" ? readOnlyReason({ kind: "public" }, locale) : error.message;
  if (error.code === "SKILL_PROVIDER_READ_ONLY") {
    const details = error.details as { providerId: string; providerName: string };
    const message = readOnlyReason({ kind: "provider", ...details }, locale);
    return { kind: "refusal" as const, code: error.code, message };
  }
  const parsedDetails = error.details !== undefined ? runtimeJsonObjectSchema.safeParse(error.details) : undefined;
  return {
    ...(error.status === 403 && error.code !== "PUBLIC_SKILL_READ_ONLY"
      ? httpRefusal(error, error.code ?? defaultCode)
      : { kind: "refusal" as const, code: error.code ?? defaultCode, message }),
    ...(parsedDetails?.success ? { details: parsedDetails.data } : {}),
  };
}

function importRefusal(error: HttpError, host: PanelOperationHost) {
  const locale = host.locale ?? host.executor.credentials.locale;
  if (error.code === "INVALID_SKILL_PACKAGE") return {
    kind: "refusal" as const, code: error.code,
    message: error.message,
  };
  if (error.code === "SKILL_EXISTS") {
    const { skillId } = error.details as { skillId: string };
    return {
      kind: "refusal" as const, code: error.code, details: { skillId },
      message: text(locale, "panels.skill.importExists", { skill: skillId }),
    };
  }
  if (error.code === "SKILL_NAME_UNAVAILABLE") return {
    kind: "refusal" as const, code: error.code,
    message: text(locale, "panels.skill.nameUnavailable"),
  };
  if (error.code === "SKILL_CONFLICT") return {
    kind: "refusal" as const, code: error.code,
    message: text(locale, "panels.skill.importConflict"),
  };
  return writeRefusal(error, locale, "SKILL_IMPORT_REFUSED");
}

export const skillOperations: readonly PanelServerOperation[] = [
  {
    handlerRef: IMPORT_SKILL,
    binding: { kind: "PlatformOperation", id: IMPORT_SKILL },
    labelKey: "panels.skill.import",
    kind: "action",
    effect: "write",
    batch: false,
    targetType: SKILL,
    targetSchema: z.null(),
    uploads: [{ input: "/file", accept: [{ mime: "application/zip", extension: ".zip" }], maxBytes: 20 * 1024 * 1024 }],
    managementPermissions: [workbenchManagement.skillLibraryChange.id],
    inputSchema: importInput,
    resultSchema: importResult,
    inspectImpact: inspectImpact(IMPORT_SKILL, inspectImport),
    execute(host: PanelOperationHost, _target: null, input: Record<string, unknown>) {
      return runWithHttpRefusal(async () => {
        const { owner, credentials } = host.executor;
        const { file, overwrite } = input as ImportedSkillInput;
        const locale = host.locale ?? credentials.locale;
        const manager = await loadSkillManager();
        let data: z.infer<typeof importResult>;
        let message: string | undefined;
        let marketManaged = false;
        try {
          const bytes = await readPanelUploadedBytes(file, locale);
          if (hasMarketManifest(bytes)) {
            const imported = await importMarketSkillArchive(
              marketInstaller, owner.domainId, owner.userId, bytes, credentials, overwrite === true,
            );
            data = importResult.parse({ id: imported.skill.id, title: imported.skill.title });
            message = imported.guidance?.message;
            marketManaged = true;
          } else {
            const { id, title } = await manager.importSkill(owner.domainId, bytes, credentials, overwrite === true, owner.userId);
            data = importResult.parse({ id, title });
          }
        } catch (error) {
          if (error instanceof InvalidSkillPackageError) {
            throw new HttpError(error.status, formatInvalidSkillPackageMessage(error, locale), error.code);
          }
          throw error;
        }
        return {
          kind: "success",
          data,
          message: message ?? text(locale, "panels.skill.imported", { skill: data.title }),
          affected: {
            objects: [{ objectType: SKILL, primaryKey: data.id }],
            objectTypes: marketManaged ? [SKILL, MARKET] : [SKILL],
          },
        };
      }, error => importRefusal(error, host));
    },
  },
  {
    handlerRef: DELETE_SKILL,
    binding: { kind: "PlatformOperation", id: DELETE_SKILL },
    labelKey: "panels.skill.delete",
    kind: "action",
    effect: "write",
    batch: false,
    targetType: SKILL,
    targetInput: "skill",
    targetSchema: selectedSkillTarget,
    targetLabel: async (_host, { primaryKey }) => primaryKey,
    done: doneMessage("panels.skill.deleted"),
    managementPermissions: [workbenchManagement.skillLibraryChange.id],
    availability: deleteAvailability,
    inspectImpact: inspectImpact(DELETE_SKILL, inspectDelete),
    inputSchema: empty,
    resultSchema: empty,
    execute(host, target) {
      return runWithHttpRefusal(async () => {
        const recordTarget = target as PanelRecordTarget;
        const { affectedAgents } = await (await loadSkillManager()).deleteSkill(
          host.executor.owner.domainId, recordTarget.primaryKey, await referenceAccess(host.executor),
        );
        const removed = targetIdentity(recordTarget);
        const objects = [
          removed,
          ...affectedAgents.map(agent => ({ objectType: AGENT_DEFINITION, primaryKey: agent.id })),
        ];
        return {
          kind: "success",
          data: {},
          affected: {
            objects,
            objectTypes: [...new Set(objects.map(item => item.objectType))],
            removed: [removed],
          },
        };
      }, error => writeRefusal(error, host.executor.credentials.locale, "SKILL_DELETE_REFUSED"));
    },
  },
  {
    handlerRef: EXPORT_SKILL,
    binding: { kind: "PlatformOperation", id: EXPORT_SKILL },
    labelKey: "panels.skill.export",
    kind: "action",
    effect: "read",
    batch: false,
    target: { source: "input", input: "skill" },
    targetType: SKILL,
    targetSchema: selectedSkillTarget,
    managementPermissions: [workbenchManagement.skillLibraryRead.id],
    inputSchema: empty,
    resultSchema: panelDownloadReceiptSchema,
    async execute({ executor: { owner, credentials } }, call) {
      const { primaryKey } = call.target as PanelRecordTarget;
      const bytes = await (await loadSkillManager()).exportSkill(owner.domainId, primaryKey, credentials);
      return { kind: "file", bytes: new Uint8Array(bytes), suggestedName: `${primaryKey}.zip`, mime: "application/zip" };
    },
  },
  {
    handlerRef: DOWNLOAD_SKILL_FILE,
    binding: { kind: "PlatformOperation", id: DOWNLOAD_SKILL_FILE },
    labelKey: "panels.skill.downloadFile",
    kind: "action",
    effect: "read",
    batch: false,
    target: { source: "input", input: "skill" },
    targetType: SKILL,
    targetSchema: selectedSkillTarget,
    managementPermissions: [workbenchManagement.skillLibraryRead.id],
    inputSchema: downloadFileInput,
    resultSchema: panelDownloadReceiptSchema,
    async execute({ executor: { owner, credentials } }, call) {
      const { primaryKey } = call.target as PanelRecordTarget;
      const { path: filePath } = downloadFileInput.parse(call.input);
      const bytes = await (await loadSkillManager()).readSkillFileBytes(owner.domainId, primaryKey, filePath, credentials);
      return {
        kind: "file",
        bytes: new Uint8Array(bytes),
        suggestedName: downloadSuggestedName(filePath),
        mime: "application/octet-stream",
      };
    },
  },
  {
    handlerRef: DOWNLOAD_PLATFORM_SKILLS,
    binding: { kind: "PlatformOperation", id: DOWNLOAD_PLATFORM_SKILLS },
    labelKey: "panels.skill.downloadPlatformBundle",
    kind: "action",
    effect: "read",
    batch: false,
    target: { source: "none" },
    targetType: SKILL,
    targetSchema: z.undefined(),
    inputSchema: downloadPlatformBundleInput,
    describeLocalInputSchema: (locale, context) => ({
      type: "object",
      additionalProperties: false,
      properties: {
        language: {
          type: "string",
          enum: [...PLATFORM_SKILL_LANGUAGES],
          default: defaultPlatformSkillLanguage(locale ?? context?.credentials.locale),
        },
        ...(context && canSelfIssueApiKey(context.owner, context.credentials)
          ? { includeApiKey: { type: "boolean" } }
          : {}),
      },
    }),
    resultSchema: panelDownloadReceiptSchema,
    async execute(host, call) {
      const { language, includeApiKey } = call.input as z.infer<typeof downloadPlatformBundleInput>;
      const effectiveLocale = host.locale ?? host.initiator.credentials.locale;
      const resolved = language ?? defaultPlatformSkillLanguage(effectiveLocale);
      if (includeApiKey && !canSelfIssueApiKey(host.initiator.owner, host.initiator.credentials)) {
        throw new HttpError(403, text(effectiveLocale, "panels.skill.bundleApiKeyForbidden"), "FORBIDDEN");
      }
      // Prepare and validate the instance URL and every skill package before issuing a single-display API key.
      const prepared = await preparePlatformSkillBundle(resolved, host.location);
      let apiKey: string | undefined;
      if (includeApiKey) {
        const date = new Date().toISOString().slice(0, 10);
        const name = text(effectiveLocale, "panels.skill.bundleApiKeyName", { date });
        const response = await host.request(
          "/api/data-query/user/apiKeys/create",
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ name }),
          },
          "initiator",
        );
        const body = createdOwnApiKeyResponse.safeParse(await response.json().catch(() => null));
        if (!response.ok || !body.success || body.data.success === false || !body.data.data?.apiKey) {
          throw new HttpError(
            response.ok ? 502 : response.status,
            (body.success ? body.data.message : undefined) || text(effectiveLocale, "panels.skill.bundleApiKeyFailed"),
            "SKILL_BUNDLE_API_KEY_FAILED",
          );
        }
        apiKey = body.data.data.apiKey;
      }
      const { filename, bytes } = finalizePlatformSkillBundle(prepared, apiKey);
      return {
        kind: "file",
        bytes: new Uint8Array(bytes),
        suggestedName: filename,
        mime: "application/zip",
      };
    },
  },
];
