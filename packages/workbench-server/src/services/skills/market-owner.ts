import { z } from "zod";
import { JAVA_SKILL_MARKET_PATHS } from "@ontomato/contracts/java-component-packages";
import { storedProductRecordSchema } from "@ontomato/contracts/java-product-storage";
import type {
  MarketInputTarget, MarketInstallation, MarketIssue, MarketPostInstallGuidance, MarketPostInstallTarget,
} from "@ontomato/contracts/market";
import {
  AGENT_DEFINITION, APPLICATION, OBJECT_TYPE, PRODUCT_PANEL, PRODUCT_PROJECTION, SDK_COMPONENT,
} from "@ontomato/contracts/platform-object-types";
import { workbenchManagement } from "@ontomato/contracts/workbench-management";
import { formatInvalidSkillPackageMessage } from "../../core/skills/error-message";
import { InvalidSkillPackageError } from "../../core/skills/manifest";
import { parseSkillPackage } from "../../core/skills/package";
import { resolveLocale } from "../../i18n";
import { assertManagement } from "../../identity/management";
import {
  evictProductStorageCacheEntry, parseProductStorageConflict, postStorage, readStoredProductUsedBy,
} from "../../infrastructure/product-storage-client";
import { HttpError } from "../../utils/errors";
import { assistantName } from "../assistant/labels";
import { assistantStore } from "../assistant/store";
import {
  fromJavaMarketInstallation, javaMarketInstallations, javaMarketInstallationSchema,
} from "../market/installation-store";
import type { MarketInstaller } from "../market/installer";
import { MarketApplyFailure } from "../market/installer";
import { MarketPackageError, readMarketPackage, type MarketManifest, type MarketPackage } from "../market/manifest";
import type { MarketActor, MarketOwner } from "../market/owners";
import { marketText } from "../market/text";
import { readObjectRanges } from "../product-governance/authorization";
import { withDomainSkills } from "./operations";
import {
  inspectSkillPayloadFiles, requireWritableSkill, skillManager, type InspectedSkillPayload,
} from "./skill-manager";
import { readSkillView } from "./view";

const javaSkillMarketSaveResultSchema = z.object({
  record: storedProductRecordSchema,
  created: z.boolean(),
  installation: javaMarketInstallationSchema,
}).strict();

export interface PreparedSkillInstall {
  inspected: InspectedSkillPayload;
  expectedRevision: number;
}

export function validateSkillManifest(
  skillId: string,
  manifest: Pick<MarketManifest, "provides" | "inputs">,
): void {
  if (manifest.inputs.length > 0) {
    throw new HttpError(400, "Skill packages cannot declare market inputs", "MARKET_PACKAGE_INVALID");
  }
  const seen = new Set<string>();
  for (const member of manifest.provides) {
    if (seen.has(member)) {
      throw new HttpError(400, `Duplicate provided skill member: ${member}`, "MARKET_PACKAGE_INVALID");
    }
    if (member !== skillId) {
      throw new HttpError(
        400,
        `Provided skill member '${member}' does not match skill '${skillId}'`,
        "MARKET_PACKAGE_INVALID",
      );
    }
    seen.add(member);
  }
}

export function inspectMarketSkillPackage(pack: MarketPackage): InspectedSkillPayload {
  const inspected = inspectSkillPayloadFiles(pack.files);
  validateSkillManifest(inspected.id, pack.manifest);
  return inspected;
}

export function installedSkillId(installation: Pick<MarketInstallation, "products">): string | undefined {
  return installation.products.find(product => product.ownership === "installed" && product.kind === "SKILL")?.id;
}

export function skillDependencyTarget(installation: MarketInstallation): MarketInputTarget {
  return {
    id: installedSkillId(installation) ?? installation.id,
    scope: installation.scope,
    installationId: installation.instanceId,
  };
}

function requireDomainScope(actor: MarketActor): string {
  if (actor.scope.kind !== "domain") {
    throw new HttpError(422, marketText(actor.credentials.locale, "skillScope"), "MARKET_SCOPE_UNSUPPORTED");
  }
  return actor.scope.domainId;
}

export const skillMarketOwner: MarketOwner = {
  recording: "transactional",
  dependencyTarget: skillDependencyTarget,

  async preflight(context) {
    const { actor, package: pack, previous } = context;
    const domainId = requireDomainScope(actor);
    const locale = actor.credentials.locale;
    await assertManagement(workbenchManagement.skillLibraryChange, { domainId }, actor.credentials);

    let inspected: InspectedSkillPayload;
    try {
      inspected = inspectMarketSkillPackage(pack);
    } catch (error) {
      if (error instanceof InvalidSkillPackageError) {
        throw new HttpError(error.status, formatInvalidSkillPackageMessage(error, locale), error.code);
      }
      throw error;
    }

    const { registry } = await readSkillView(domainId, actor.credentials);
    const existing = registry.getSkillById(inspected.id);
    if (!existing && registry.hasRegisteredName(inspected.id)) {
      throw new HttpError(409, "This skill name is unavailable", "SKILL_NAME_UNAVAILABLE");
    }

    let expectedRevision = 0;
    if (existing) {
      expectedRevision = requireWritableSkill(existing).revision;
    }

    const issues: MarketIssue[] = [];
    const impacts: MarketIssue[] = [];
    const scoped = (await javaMarketInstallations.list(actor.credentials)).installations;

    if (previous) {
      const prevSkill = installedSkillId(previous);
      if (prevSkill && prevSkill !== inspected.id) {
        issues.push({
          code: "MARKET_UPGRADE_MISMATCH",
          message: marketText(locale, "upgradeMismatch"),
          reference: inspected.id,
        });
      }
    }

    const slotOwner = scoped.find(item =>
      item.products.some(product => product.kind === "SKILL" && product.id === inspected.id));
    if (slotOwner && slotOwner.id !== pack.manifest.id) {
      issues.push({
        code: "MARKET_SLOT_CONFLICT",
        message: marketText(locale, "slotConflict", { slot: inspected.id, owner: slotOwner.id }),
        reference: inspected.id,
      });
    } else if (!slotOwner && existing) {
      impacts.push({
        code: "MARKET_LOCAL_REPLACE",
        message: marketText(locale, "localReplaceImpact", {
          kind: marketText(locale, "kindSkill"),
          name: inspected.displayTitle ?? inspected.id,
        }),
        reference: inspected.id,
      });
    }

    const prepared: PreparedSkillInstall = { inspected, expectedRevision };
    return { prepared, candidates: new Map(), issues, impacts };
  },

  async installOrReplace(command) {
    const domainId = requireDomainScope(command.actor);
    const locale = command.actor.credentials.locale;
    const { inspected, expectedRevision } = command.prepared as PreparedSkillInstall;

    const record = await withDomainSkills(domainId, async () => {
      await assertManagement(workbenchManagement.skillLibraryChange, { domainId }, command.actor.credentials);
      parseSkillPackage(inspected.files, { namespace: { kind: "domain", domainId }, name: inspected.id });
      const { scope: _scope, ...artifact } = command.installation;
      try {
        const raw = await postStorage(
          "skill-market-save",
          JAVA_SKILL_MARKET_PATHS.save,
          {
            domainId,
            id: inspected.id,
            ownerId: command.actor.userId,
            name: inspected.displayTitle ?? inspected.id,
            expectedRevision,
            definition: { files: inspected.files },
            artifact,
          },
          command.actor.credentials,
        );
        const saved = javaSkillMarketSaveResultSchema.parse(raw);
        evictProductStorageCacheEntry(domainId, "SKILL", inspected.id);
        return fromJavaMarketInstallation(saved.installation);
      } catch (error) {
        const conflict = parseProductStorageConflict(error);
        if (conflict?.kind === "REVISION_CONFLICT") {
          throw new HttpError(409, "Skill changed concurrently; retry import", "SKILL_CONFLICT");
        }
        throw error;
      }
    });

    const { VIEW, EDIT } = await readObjectRanges("AGENT", ["VIEW", "EDIT"], command.actor.credentials);
    const agents = await assistantStore.agentDefinitionSummaries(domainId, VIEW, {
      includeSystem: false,
      editRange: EDIT,
    });
    const editable = agents.filter(agent => agent.editable);
    const selectable = editable.length > 0 ? editable : agents;
    const targets: MarketPostInstallTarget[] = selectable.map(agent => ({
      className: AGENT_DEFINITION,
      primaryKey: agent.id,
      label: assistantName(agent, locale),
      editable: agent.editable,
    }));
    const skillLabel = inspected.displayTitle ?? inspected.id;
    const settingsPath = marketText(locale, "skillSettingsPath");
    const message = targets.length > 0
      ? marketText(locale, "skillInstalledGuidance", {
          skill: skillLabel,
          agents: new Intl.ListFormat(resolveLocale(locale), { type: "conjunction" }).format(
            targets.map(target => target.label),
          ),
        })
      : marketText(locale, "skillInstalledGuidanceNoAgents", { skill: skillLabel });
    const guidance: MarketPostInstallGuidance = { message, settingsPath, targets };

    return { products: record.products, grants: record.grants, restartRequired: false, guidance };
  },

  async preflightUninstall({ actor, installation }) {
    const domainId = requireDomainScope(actor);
    const locale = actor.credentials.locale;
    await assertManagement(workbenchManagement.skillLibraryChange, { domainId }, actor.credentials);
    const skillId = installedSkillId(installation);
    if (!skillId) {
      throw new HttpError(409, "Installation does not own a domain skill", "MARKET_UPGRADE_MISMATCH");
    }

    const usedBy = await readStoredProductUsedBy({
      domainId,
      targetKind: "SKILL",
      targetId: skillId,
      allDomains: false,
      filterByViewer: true,
    }, actor.credentials);

    const issues: MarketIssue[] = [];
    const agentResolution = marketText(locale, "removeSkillFromAgent");
    const genericResolution = marketText(locale, "removeReference");

    for (const agent of usedBy.agents) {
      issues.push({
        code: "OBJECT_IN_USE",
        message: marketText(locale, "skillInUseByAgent", { agent: agent.name || agent.id }),
        reference: agent.name || agent.id,
        entry: { className: AGENT_DEFINITION, primaryKey: agent.id },
        resolution: agentResolution,
      });
    }
    for (const app of usedBy.applications) {
      issues.push({
        code: "OBJECT_IN_USE",
        message: marketText(locale, "productInUse"),
        reference: app.path || app.applicationId,
        entry: { className: APPLICATION, primaryKey: app.applicationId },
        resolution: genericResolution,
      });
    }
    for (const frame of usedBy.frames) {
      issues.push({
        code: "OBJECT_IN_USE",
        message: marketText(locale, "productInUse"),
        reference: frame.id,
        entry: { className: APPLICATION, primaryKey: frame.id },
        resolution: genericResolution,
      });
    }
    for (const panel of usedBy.panels) {
      issues.push({
        code: "OBJECT_IN_USE",
        message: marketText(locale, "productInUse"),
        reference: panel.name || panel.id,
        entry: { className: PRODUCT_PANEL, primaryKey: panel.id },
        resolution: genericResolution,
      });
    }
    for (const projection of usedBy.projections) {
      issues.push({
        code: "OBJECT_IN_USE",
        message: marketText(locale, "productInUse"),
        reference: projection.name || projection.id,
        entry: { className: PRODUCT_PROJECTION, primaryKey: projection.id },
        resolution: genericResolution,
      });
    }
    for (const detail of usedBy.objectDetails) {
      issues.push({
        code: "OBJECT_IN_USE",
        message: marketText(locale, "productInUse"),
        reference: detail.className,
        entry: { className: OBJECT_TYPE, primaryKey: detail.className },
        resolution: genericResolution,
      });
    }
    for (const component of usedBy.components) {
      issues.push({
        code: "OBJECT_IN_USE",
        message: marketText(locale, "productInUse"),
        reference: component.name || component.id,
        entry: { className: SDK_COMPONENT, primaryKey: component.id },
        resolution: genericResolution,
      });
    }
    const hidden = usedBy.hiddenCounts.agents + usedBy.hiddenCounts.panels
      + usedBy.hiddenCounts.projections + usedBy.hiddenCounts.components;
    if (hidden > 0) {
      issues.push({
        code: "OBJECT_IN_USE",
        message: marketText(locale, "hiddenReferences", { count: String(hidden) }),
        reference: skillId,
        resolution: agentResolution,
      });
    }
    return { issues, impacts: [] };
  },

  async uninstall({ actor, installation }) {
    const domainId = requireDomainScope(actor);
    const skillId = installedSkillId(installation);
    if (!skillId) {
      throw new HttpError(409, "Installation does not own a domain skill", "MARKET_UPGRADE_MISMATCH");
    }

    await withDomainSkills(domainId, async () => {
      await assertManagement(workbenchManagement.skillLibraryChange, { domainId }, actor.credentials);
      try {
        await postStorage(
          "skill-market-delete",
          JAVA_SKILL_MARKET_PATHS.delete,
          {
            domainId,
            instanceId: installation.instanceId,
            id: skillId,
            expectedRevision: null,
          },
          actor.credentials,
        );
      } catch (error) {
        const conflict = parseProductStorageConflict(error);
        if (conflict?.kind === "OBJECT_NOT_FOUND") {
          throw new HttpError(404, "Skill not found", "SKILL_NOT_FOUND");
        }
        if (conflict?.kind === "OBJECT_IN_USE") {
          throw new HttpError(409, conflict.error.message, "OBJECT_IN_USE", {
            usedBy: conflict.error.usedBy,
          });
        }
        throw error;
      }
      evictProductStorageCacheEntry(domainId, "SKILL", skillId);
    });

    return { restartRequired: false };
  },
};

export async function importMarketSkillArchive(
  installer: Pick<MarketInstaller, "apply">,
  domainId: string,
  userId: string,
  bytes: Buffer,
  credentials: MarketActor["credentials"],
  overwrite: boolean,
) {
  let pack: MarketPackage;
  try {
    pack = readMarketPackage(bytes);
  } catch (error) {
    if (error instanceof MarketPackageError) {
      throw new HttpError(400, error.message, "MARKET_PACKAGE_INVALID");
    }
    throw error;
  }
  if (pack.manifest.kind !== "skill") {
    throw new HttpError(400, "Expected a skill market archive", "MARKET_PACKAGE_INVALID");
  }
  const inspected = inspectMarketSkillPackage(pack);
  if (!overwrite) {
    const existing = (await readSkillView(domainId, credentials)).registry.getSkillById(inspected.id);
    if (existing) {
      requireWritableSkill(existing);
      throw new HttpError(
        409,
        `Skill already exists: ${inspected.id}`,
        "SKILL_EXISTS",
        { skillId: inspected.id },
        { params: { skillId: inspected.id } },
      );
    }
  }
  let result;
  try {
    result = await installer.apply(
      { userId, credentials, scope: { kind: "domain", domainId } },
      { operation: "install", artifact: { id: pack.manifest.id, version: pack.manifest.version } },
      [pack],
      "file",
    );
  } catch (error) {
    if (error instanceof MarketApplyFailure) throw error.cause;
    throw error;
  }
  const receipt = result.completed[0]!;
  const skillProduct = receipt.installation.products.find(product => product.kind === "SKILL");
  const revision = Number(skillProduct?.version ?? "1") || 1;
  const skillRef = { namespace: { kind: "domain" as const, domainId }, name: inspected.id };
  const skill = skillManager.describeSkill({
    skill: skillRef,
    manifest: inspected.manifest,
    ...(inspected.displayTitle ? { displayTitle: inspected.displayTitle } : {}),
    config: inspected.config,
    source: { kind: "domain", revision },
    provide: () => Promise.resolve(parseSkillPackage(inspected.files, skillRef)),
  });
  return { skill, installation: receipt.installation, guidance: receipt.guidance };
}
