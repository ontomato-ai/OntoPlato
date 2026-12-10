import { z } from "zod";
import { runtimeJsonObjectSchema } from "@ontomato/contracts/agent-runtime-values";
import { panelDownloadReceiptSchema } from "@ontomato/contracts/panel-download";
import { panelFileInputSchema } from "@ontomato/contracts/panel-upload";
import { AGENT_DEFINITION, DELETE_SKILL, EXPORT_SKILL, IMPORT_SKILL, SKILL } from "@ontomato/contracts/platform-object-types";
import type { SkillWriteRestriction } from "@ontomato/contracts/skills";
import { workbenchManagement } from "@ontomato/contracts/workbench-management";
import { InvalidSkillPackageError } from "../../core/skills/manifest";
import { skillWriteRestriction } from "../../core/skills/types";
import { HttpError } from "../../utils/errors";
import { cachedZodToRuntimeJsonSchema } from "../../utils/zod-json-schema";
import { objectDecisionSchema, type Decision } from "../product-governance/authorization";
import type { OperationOwner } from "../product-panels/owner-operation";
import { readyPayload } from "../product-panels/registered-data-read";
import type {
  PanelImpactInspector, PanelOperationActor, PanelOperationAvailability, PanelOperationHost, PanelRecordTarget,
} from "../product-panels/server-operations";
import type { PanelUploadedFile } from "../product-panels/upload-store";
import { skillOperationText as text } from "./panel-operation-locales";

const empty = z.object({}).strict();
const importInput = z.object({
  file: panelFileInputSchema,
  overwrite: z.boolean().optional(),
}).strict();
const importResult = z.object({ id: z.string(), title: z.string() }).strict();
const inputSchemas = { [IMPORT_SKILL]: importInput, [DELETE_SKILL]: empty };
const loadSkillManager = async () => (await import("./skill-manager")).skillManager;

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
  let existing;
  try {
    existing = await (await loadSkillManager()).inspectImport(owner.domainId, file.bytes, credentials, overwrite === true);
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
  let message = error.message;
  if (error.code === "PUBLIC_SKILL_READ_ONLY") message = readOnlyReason({ kind: "public" }, locale);
  if (error.code === "SKILL_PROVIDER_READ_ONLY") {
    const details = error.details as { providerId: string; providerName: string };
    message = readOnlyReason({ kind: "provider", ...details }, locale);
    return { kind: "refusal" as const, code: error.code, message };
  }
  const parsedDetails = error.details !== undefined ? runtimeJsonObjectSchema.safeParse(error.details) : undefined;
  return {
    kind: "refusal" as const,
    code: error.code ?? defaultCode,
    message,
    ...(parsedDetails?.success ? { details: parsedDetails.data } : {}),
  };
}

function importRefusal(error: HttpError, { executor: { credentials: { locale } } }: PanelOperationHost) {
  if (error.code === "INVALID_SKILL_PACKAGE") return {
    kind: "refusal" as const, code: error.code,
    message: text(locale, "panels.skill.invalidPackage", { reason: error.message }),
  };
  if (error.code === "SKILL_EXISTS") {
    const { skillId } = error.details as { skillId: string };
    return {
      kind: "refusal" as const, code: error.code, details: { skillId },
      message: text(locale, "panels.skill.importExists", { skill: skillId }),
    };
  }
  return writeRefusal(error, locale, "SKILL_IMPORT_REFUSED");
}

const jsonSchema = (schema: z.ZodTypeAny) => cachedZodToRuntimeJsonSchema(schema, { effectStrategy: "input" });
const skillAction = { objectType: SKILL, kind: "action", batch: false } as const;
const selectedSkill = { source: "input", input: "skill" } as const;

export const skillOperationOwner: OperationOwner = {
  operations: [
    {
      ...skillAction,
      id: IMPORT_SKILL,
      effect: "write",
      target: { source: "none" },
      uploads: [{ input: "/file", accept: [{ mime: "application/zip", extension: ".zip" }], maxBytes: 20 * 1024 * 1024 }],
      permission: workbenchManagement.skillLibraryChange.id,
      labelKey: "panels.skill.import",
      inputSchema: jsonSchema(importInput),
      resultSchema: jsonSchema(importResult),
      call: { name: "importSkill", refusal: "importSkill" },
      impact: { call: "importSkill" },
      result: {
        objects: [{ from: "data.id", objectType: SKILL }], objectTypes: [SKILL],
        message: { key: "panels.skill.imported", params: { skill: { from: "data.title" } } },
      },
    },
    {
      ...skillAction,
      id: DELETE_SKILL,
      effect: "write",
      target: selectedSkill,
      permission: workbenchManagement.skillLibraryChange.id,
      labelKey: "panels.skill.delete",
      inputSchema: jsonSchema(empty),
      resultSchema: jsonSchema(empty),
      call: { name: "deleteSkill", refusal: "deleteSkill" },
      targetLabelCall: "skillId",
      doneKey: "panels.skill.deleted",
      availability: { kind: "owner", plan: "deleteSkill" },
      impact: { call: "deleteSkill" },
      result: {
        fields: [],
        objects: [{ from: "target" }, { from: "data.agentIds", objectType: AGENT_DEFINITION }],
        objectTypes: "affected",
        removed: [{ from: "target" }],
      },
    },
    {
      ...skillAction,
      id: EXPORT_SKILL,
      effect: "read",
      target: selectedSkill,
      permission: workbenchManagement.skillLibraryRead.id,
      labelKey: "panels.skill.export",
      inputSchema: jsonSchema(empty),
      resultSchema: jsonSchema(panelDownloadReceiptSchema),
      call: { name: "exportSkill" },
    },
  ],
  text,
  inputSchemas,
  calls: {
    writes: {
      async importSkill({ executor: { owner, credentials } }, _target: null, input) {
        const { file, overwrite } = input as ImportedSkillInput;
        const manager = await loadSkillManager();
        try {
          const { id, title } = await manager.importSkill(owner.domainId, file.bytes, credentials, overwrite === true, owner.userId);
          return { id, title };
        } catch (error) {
          if (error instanceof InvalidSkillPackageError) throw new HttpError(error.status, error.message, error.code);
          throw error;
        }
      },
      async deleteSkill({ executor }, { primaryKey }: PanelRecordTarget) {
        const { affectedAgents } = await (await loadSkillManager()).deleteSkill(
          executor.owner.domainId, primaryKey, await referenceAccess(executor),
        );
        return { agentIds: affectedAgents.map(agent => agent.id) };
      },
    },
    reads: {
      async exportSkill({ executor: { owner, credentials } }, call) {
        const { primaryKey } = call.target as PanelRecordTarget;
        const bytes = await (await loadSkillManager()).exportSkill(owner.domainId, primaryKey, credentials);
        return { kind: "file", bytes: new Uint8Array(bytes), suggestedName: `${primaryKey}.zip`, mime: "application/zip" };
      },
    },
    labels: { skillId: async (_host, { primaryKey }) => primaryKey },
    availability: { deleteSkill: deleteAvailability },
    impacts: { importSkill: inspectImport, deleteSkill: inspectDelete },
    refusals: {
      importSkill: importRefusal,
      deleteSkill: (error, { executor }) => writeRefusal(error, executor.credentials.locale, "SKILL_DELETE_REFUSED"),
    },
  },
};
