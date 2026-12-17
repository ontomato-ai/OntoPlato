import { isDeepStrictEqual } from "node:util";
import { localizedApplicationText } from "@ontomato/contracts/application-metadata";
import { parseComponentReference } from "@ontomato/contracts/component-reference";
import type {
  MarketAdoptableAsset, MarketInputTarget, MarketInstallation, MarketIssue,
} from "@ontomato/contracts/market";
import {
  isBuiltinProductId, productPanelInputSchema, productProjectionInputSchema,
  type ProductPanelInput, type ProductProjectionInput,
} from "@ontomato/contracts/product-panels";
import { resolveLocale } from "../../i18n";
import { transaction } from "../../infrastructure/postgres-transaction";
import { getStoredProducts, readStoredProductUsedBy } from "../../infrastructure/product-storage-client";
import { lockProducts } from "../../infrastructure/product-write-lock";
import { HttpError } from "../../utils/errors";
import { applicationAssetsStore } from "../application-assets/store";
import { marketRequirementRefusal } from "../market/dependencies";
import { fromJavaMarketInstallation, javaMarketInstallationSchema } from "../market/installation-store";
import { marketKindOf, type MarketManifest, type MarketPackage } from "../market/manifest";
import type { MarketActor, MarketOwnerInputCandidate } from "../market/owners";
import { marketText } from "../market/text";
import { applicationCatalogueClient } from "../product-panels/application-catalogue";
import {
  applyPackageRelocation, inspectApplicationPayload, mapApplicationLiterals, type PackageSource,
} from "./application-package";
import {
  applicationInputSlots, bindApplicationInputs, resolveInstalledApplicationMember,
  resolveInstalledComponentMember, resolveInstalledComponentPackageRoot, resolveInstalledSkillMember,
  validateApplicationInputs, validateApplicationProvides,
} from "./market-inputs";
import { applicationMarketCall, applicationMarketOwner } from "./market-owner";
import { assertNoForeignResourceOwnership } from "./project-service";
import { appBuilderProjectStore, type OwnedResourceRef } from "./project-store";
import { readCurrentAppSdkRelease } from "./sdk";
import { canonicalizeJson, parseApplicationSource } from "./source-codec";

export interface AdoptedApplicationDefinition {
  kind: "PANEL" | "PROJECTION";
  id: string;
  sourceId: string;
  expectedRevision: number;
}

export interface VerifiedApplicationAdoption {
  asset: MarketAdoptableAsset;
  issues: MarketIssue[];
  definitions: AdoptedApplicationDefinition[];
  expectedEntryIds: string[];
  resolvedInputs: MarketInstallation["inputs"];
}

type Row = Record<string, unknown>;

function stripLegacyCommands(definition: unknown): unknown {
  if (
    definition && typeof definition === "object" && !Array.isArray(definition)
    && "manifest" in definition && definition.manifest
    && typeof definition.manifest === "object" && !Array.isArray(definition.manifest)
    && "commands" in definition.manifest
  ) {
    const { commands: _removed, ...restManifest } = definition.manifest as Row;
    return { ...definition, manifest: restManifest };
  }
  return definition;
}

function pointerTokens(pointer: string): string[] {
  return pointer.split("/").slice(1).map(token => token.replaceAll("~1", "/").replaceAll("~0", "~"));
}

function readPointerValue(root: unknown, pointer: string): unknown {
  let current: unknown = root;
  for (const token of pointerTokens(pointer)) {
    if (current === null || current === undefined || typeof current !== "object") return undefined;
    current = (current as Record<string, unknown>)[token];
  }
  return current;
}

function extractScriptLiterals(source: string): Set<string> {
  const literals = new Set<string>();
  mapApplicationLiterals(source, literal => {
    literals.add(literal);
    return literal;
  });
  return literals;
}

function sameScope(a: MarketInputTarget["scope"], b: MarketInputTarget["scope"]): boolean {
  return a.kind === b.kind && (a.kind !== "domain" || (b.kind === "domain" && a.domainId === b.domainId));
}

function sameInputTarget(a: MarketInputTarget, b: MarketInputTarget): boolean {
  if (!sameScope(a.scope, b.scope)) return false;
  if (a.installationId && b.installationId) return a.installationId === b.installationId;
  return a.id === b.id && a.installationId === b.installationId;
}

function normalizePanelForCompare(panel: ProductPanelInput) {
  const { visibility: _visibility, ...rest } = productPanelInputSchema.parse(panel);
  return canonicalizeJson(rest);
}

function normalizeProjectionForCompare(projection: ProductProjectionInput) {
  const { visibility: _visibility, ...rest } = productProjectionInputSchema.parse(projection);
  return canonicalizeJson(rest);
}

function normalizeDeliveryForCompare(delivery: PackageSource["application"]["delivery"]) {
  if (!delivery) return null;
  const normalized = {
    panels: [...(delivery.panels ?? [])].sort(),
    projections: [...(delivery.projections ?? [])].sort(),
    packages: [...(delivery.packages ?? [])].sort(),
    agents: [...(delivery.agents ?? [])].sort(),
    skills: canonicalizeJson(delivery.skills ?? []),
  };
  const empty = normalized.panels.length === 0
    && normalized.projections.length === 0
    && normalized.packages.length === 0
    && normalized.agents.length === 0
    && Array.isArray(normalized.skills) && normalized.skills.length === 0;
  return empty ? null : normalized;
}

function normalizeUseForCompare(use: Record<string, unknown>) {
  return canonicalizeJson({
    id: use.id,
    kind: use.kind ?? "panel",
    panelId: use.panelId ?? null,
    defaultAgent: use.defaultAgent ?? null,
    inputs: use.inputs ?? null,
    pageComposer: use.pageComposer ?? null,
  });
}

function isUnavailableBannerProjection(definition: unknown): boolean {
  if (!definition || typeof definition !== "object" || Array.isArray(definition)) return false;
  const row = definition as Row;
  const config = row.config;
  return row.componentId === "@ontomato/sdk:InfoBanner"
    && config !== null && typeof config === "object" && !Array.isArray(config)
    && (config as Row).tone === "warning"
    && typeof (config as Row).textKey === "string";
}

function isUsePointDisabledInLive(
  usePoint: string,
  inputKey: string,
  liveDocs: ReadonlyMap<string, unknown>,
  storedProjectionsById: ReadonlyMap<string, { raw?: unknown }>,
): boolean {
  const [file, pointer] = usePoint.split("#");
  if (!pointer) return false;
  const doc = liveDocs.get(file);
  if (!doc || typeof doc !== "object" || Array.isArray(doc)) return false;
  const path = pointerTokens(pointer);
  if (/^projections\/[^/]+\.json$/u.test(file)) {
    if (isUnavailableBannerProjection(doc)) return true;
    if (path[0] === "operations" && path[1]) {
      const ops = (doc as Row).operations;
      const binding = ops && typeof ops === "object" && !Array.isArray(ops) ? (ops as Row)[path[1]] : undefined;
      if (binding && typeof binding === "object" && !Array.isArray(binding) && (binding as Row).unmappedInput === inputKey) {
        return true;
      }
    }
  }
  if (/^panels\/[^/]+\/panel\.json$/u.test(file) && path[0] === "manifest" && path[1] === "members" && path[2]) {
    const liveProjId = readPointerValue(doc, pointer);
    if (typeof liveProjId === "string" && isUnavailableBannerProjection(storedProjectionsById.get(liveProjId)?.raw)) {
      return true;
    }
  }
  return false;
}

function resolveExpectedPackageUsePoint(
  dependency: MarketInstallation,
  packageKind: ReturnType<typeof marketKindOf>,
  inputType: string,
  sourceIdentifier: string,
): string | null {
  try {
    if (packageKind === "application" && (inputType === "PANEL" || inputType === "PROJECTION")) {
      return resolveInstalledApplicationMember(dependency, inputType, sourceIdentifier);
    }
    if (packageKind === "component-package") {
      if (inputType === "COMPONENT_PACKAGE") return resolveInstalledComponentPackageRoot(dependency);
      if (inputType === "COMPONENT") {
        const ref = parseComponentReference(sourceIdentifier);
        if (ref.source !== "platform-package" && ref.source !== "domain-package") return null;
        return resolveInstalledComponentMember(dependency, sourceIdentifier);
      }
    }
    if (packageKind === "skill" && inputType === "SKILL") {
      return resolveInstalledSkillMember(dependency, sourceIdentifier);
    }
  } catch {
    return null;
  }
  return null;
}

/**
 * Verifies in-place adoption of a live domain application against a market application package:
 * - Maps ONLY definitions truly wired into and owned by the application (never grabs unrelated domain products
 *   and never locks external references or foreign/shared independent products as `installed`).
 * - Reverse-extracts actual live input wiring from live definitions and validates every input against
 *   `applicationMarketOwner.preflight` authorized candidates (reusing owner scope/permission/member checks).
 * - Normalizes the bound + relocated package payload and verifies structural/content/asset equality.
 */
export async function verifyApplicationAdoption(
  actor: MarketActor & { scope: { kind: "domain"; domainId: string } },
  appId: string,
  pack: MarketPackage,
  requestedInputs: Readonly<Record<string, MarketInputTarget | null>> | undefined,
  managed: ReadonlySet<string>,
): Promise<VerifiedApplicationAdoption> {
  const domainId = actor.scope.domainId;
  const locale = actor.credentials.locale;
  const app = await applicationCatalogueClient(actor.credentials).record(appId);
  if (app.source !== "domain" || !app.canMaintain) {
    throw new HttpError(403, "Application maintenance permission is required", "FORBIDDEN");
  }
  const asset: MarketAdoptableAsset = {
    kind: "application",
    assetId: app.id,
    label: localizedApplicationText(app.names, resolveLocale(locale)) || app.id,
  };
  const issues: MarketIssue[] = [];
  const definitions: AdoptedApplicationDefinition[] = [];
  const expectedEntryIds = app.panelUses.map(use => use.id);
  const resolvedInputs: MarketInstallation["inputs"] = {};

  if (managed.has(`APPLICATION:${app.id}`)) {
    issues.push({ code: "MARKET_ALREADY_MANAGED", message: marketText(locale, "adoptAlreadyManaged"), reference: app.id });
  }
  if (pack.manifest.kind !== "application") {
    issues.push({ code: "MARKET_ADOPT_KIND_MISMATCH", message: marketText(locale, "adoptKindMismatch"), reference: pack.manifest.id });
    return { asset, issues, definitions, expectedEntryIds, resolvedInputs };
  }

  const { manifest: sdk } = await readCurrentAppSdkRelease();
  const inspected = inspectApplicationPayload(pack.files, sdk, locale);
  validateApplicationProvides(inspected, pack.manifest.provides);
  validateApplicationInputs(inspected, pack.manifest.inputs);

  const sourcePanelsById = new Map(inspected.source.panels.map(panel => [panel.id, panel.input] as const));
  const sourceProjectionsById = new Map(inspected.source.projections.map(proj => [proj.id, proj.input] as const));
  const ownedSourcePanels = new Set(sourcePanelsById.keys());
  const ownedSourceProjections = new Set(sourceProjectionsById.keys());

  const panelMap = new Map<string, string>();
  const livePanelToSource = new Map<string, string>();
  const projectionMap = new Map<string, string>();
  const liveProjectionToSource = new Map<string, string>();
  const panelQueue: Array<{ sourceId: string; liveId: string }> = [];

  const bindPanel = (sourceId: string, liveId: string): boolean => {
    if (isBuiltinProductId(liveId)) {
      issues.push({
        code: "MARKET_ADOPT_MISMATCH",
        message: marketText(locale, "adoptMismatchMembers", { detail: `panel '${sourceId}'` }),
        reference: sourceId,
      });
      return false;
    }
    const prevLive = panelMap.get(sourceId);
    const prevSource = livePanelToSource.get(liveId);
    if ((prevLive && prevLive !== liveId) || (prevSource && prevSource !== sourceId)) {
      issues.push({
        code: "MARKET_ADOPT_MISMATCH",
        message: marketText(locale, "adoptMismatchMembers", { detail: `panel '${sourceId}'` }),
        reference: sourceId,
      });
      return false;
    }
    if (!prevLive) {
      panelMap.set(sourceId, liveId);
      livePanelToSource.set(liveId, sourceId);
      panelQueue.push({ sourceId, liveId });
    }
    return true;
  };

  const bindProjection = (sourceId: string, liveId: string): boolean => {
    if (isBuiltinProductId(liveId)) {
      issues.push({
        code: "MARKET_ADOPT_MISMATCH",
        message: marketText(locale, "adoptMismatchMembers", { detail: `projection '${sourceId}'` }),
        reference: sourceId,
      });
      return false;
    }
    const prevLive = projectionMap.get(sourceId);
    const prevSource = liveProjectionToSource.get(liveId);
    if ((prevLive && prevLive !== liveId) || (prevSource && prevSource !== sourceId)) {
      issues.push({
        code: "MARKET_ADOPT_MISMATCH",
        message: marketText(locale, "adoptMismatchMembers", { detail: `projection '${sourceId}'` }),
        reference: sourceId,
      });
      return false;
    }
    if (!prevLive) {
      projectionMap.set(sourceId, liveId);
      liveProjectionToSource.set(liveId, sourceId);
    }
    return true;
  };

  // 1. Entry correspondence (no extra or missing entries).
  const liveUsesById = new Map(app.panelUses.map(use => [use.id, use] as const));
  const sourceUseIds = new Set(inspected.source.application.panelUses.map(use => use.id));
  for (const liveUse of app.panelUses) {
    if (!sourceUseIds.has(liveUse.id)) {
      issues.push({
        code: "MARKET_ADOPT_MISMATCH",
        message: marketText(locale, "adoptMismatchMembers", { detail: `entry '${liveUse.id}'` }),
        reference: liveUse.id,
      });
    }
  }
  for (const sourceUse of inspected.source.application.panelUses) {
    const liveUse = liveUsesById.get(sourceUse.id);
    if (!liveUse) {
      issues.push({
        code: "MARKET_ADOPT_MISMATCH",
        message: marketText(locale, "adoptMismatchMembers", { detail: `entry '${sourceUse.id}'` }),
        reference: sourceUse.id,
      });
      continue;
    }
    if ("panelId" in sourceUse && ownedSourcePanels.has(sourceUse.panelId)) {
      if (!("panelId" in liveUse)) {
        issues.push({
          code: "MARKET_ADOPT_MISMATCH",
          message: marketText(locale, "adoptMismatchMembers", { detail: `entry '${sourceUse.id}'` }),
          reference: sourceUse.id,
        });
        continue;
      }
      bindPanel(sourceUse.panelId, liveUse.panelId);
    }
  }

  // Frame panel correspondence.
  const sourceFrame = inspected.source.application.framePanelId;
  if (sourceFrame && ownedSourcePanels.has(sourceFrame)) {
    if (!app.framePanelId) {
      issues.push({
        code: "MARKET_ADOPT_MISMATCH",
        message: marketText(locale, "adoptMismatchMembers", { detail: `framePanelId '${sourceFrame}'` }),
        reference: sourceFrame,
      });
    } else {
      bindPanel(sourceFrame, app.framePanelId);
    }
  } else if (!sourceFrame && app.framePanelId) {
    issues.push({
      code: "MARKET_ADOPT_MISMATCH",
      message: marketText(locale, "adoptMismatchMembers", { detail: `framePanelId '${app.framePanelId}'` }),
      reference: app.framePanelId,
    });
  }

  // Delivery panels declared explicitly on application.delivery.
  const sourceDeliveryPanels = inspected.source.application.delivery?.panels ?? [];
  const liveDeliveryPanels = app.delivery?.panels ?? [];
  if (sourceDeliveryPanels.length === liveDeliveryPanels.length) {
    sourceDeliveryPanels.forEach((sourceId, index) => {
      if (ownedSourcePanels.has(sourceId)) bindPanel(sourceId, liveDeliveryPanels[index]!);
    });
  }

  // 2. BFS walk strictly through mapped live panel definitions to discover owned nested panels and projections.
  const storedPanels = new Map<string, { revision: number; input: ProductPanelInput }>();
  while (panelQueue.length > 0) {
    const batch = panelQueue.splice(0, panelQueue.length);
    const missingIds = batch.map(item => item.liveId).filter(id => !storedPanels.has(id));
    if (missingIds.length) {
      const fetched = await getStoredProducts(domainId, "PANEL", missingIds);
      for (const id of missingIds) {
        const record = fetched.get(id);
        if (!record?.definition) continue;
        const parsed = productPanelInputSchema.safeParse(stripLegacyCommands(record.definition));
        if (!parsed.success) {
          issues.push({
            code: "MARKET_ADOPT_MISMATCH",
            message: marketText(locale, "adoptMismatchPayload"),
            reference: id,
          });
          continue;
        }
        storedPanels.set(id, { revision: record.revision, input: parsed.data });
      }
    }
    for (const { sourceId, liveId } of batch) {
      const sourcePanel = sourcePanelsById.get(sourceId);
      const livePanel = storedPanels.get(liveId);
      if (!sourcePanel || !livePanel) continue;
      for (const [memberKey, sourceMember] of Object.entries(sourcePanel.manifest.members)) {
        const liveMember = livePanel.input.manifest.members[memberKey];
        if (!liveMember) continue;
        if ("panelId" in sourceMember.target && ownedSourcePanels.has(sourceMember.target.panelId)) {
          if ("panelId" in liveMember.target) bindPanel(sourceMember.target.panelId, liveMember.target.panelId);
        } else if ("projectionId" in sourceMember.target && ownedSourceProjections.has(sourceMember.target.projectionId)) {
          if ("projectionId" in liveMember.target) bindProjection(sourceMember.target.projectionId, liveMember.target.projectionId);
        } else if ("candidates" in sourceMember.target && "candidates" in liveMember.target) {
          const srcCandidates = sourceMember.target.candidates;
          const liveCandidates = liveMember.target.candidates;
          if ("panelIds" in srcCandidates && "panelIds" in liveCandidates
              && srcCandidates.panelIds.length === liveCandidates.panelIds.length) {
            srcCandidates.panelIds.forEach((srcId, idx) => {
              if (ownedSourcePanels.has(srcId)) bindPanel(srcId, liveCandidates.panelIds[idx]!);
            });
          } else if ("projectionIds" in srcCandidates && "projectionIds" in liveCandidates
              && srcCandidates.projectionIds.length === liveCandidates.projectionIds.length) {
            srcCandidates.projectionIds.forEach((srcId, idx) => {
              if (ownedSourceProjections.has(srcId)) bindProjection(srcId, liveCandidates.projectionIds[idx]!);
            });
          }
        }
      }
    }
  }

  // Delivery projections declared explicitly on application.delivery.
  const sourceDeliveryProjections = inspected.source.application.delivery?.projections ?? [];
  const liveDeliveryProjections = app.delivery?.projections ?? [];
  if (sourceDeliveryProjections.length === liveDeliveryProjections.length) {
    sourceDeliveryProjections.forEach((sourceId, index) => {
      if (ownedSourceProjections.has(sourceId)) bindProjection(sourceId, liveDeliveryProjections[index]!);
    });
  }

  for (const sourceId of ownedSourcePanels) {
    const liveId = panelMap.get(sourceId);
    if (!liveId || !storedPanels.has(liveId)) {
      issues.push({
        code: "MARKET_ADOPT_MISMATCH",
        message: marketText(locale, "adoptMismatchMembers", { detail: `panel '${sourceId}'` }),
        reference: sourceId,
      });
    } else if (managed.has(`PANEL:${liveId}`)) {
      issues.push({ code: "MARKET_ALREADY_MANAGED", message: marketText(locale, "adoptAlreadyManaged"), reference: liveId });
    }
  }

  const liveProjectionIds = [...new Set(projectionMap.values())];
  const storedProjections = new Map<string, { revision: number; input: ProductProjectionInput; raw: unknown }>();
  if (liveProjectionIds.length) {
    const fetched = await getStoredProducts(domainId, "PROJECTION", liveProjectionIds);
    for (const id of liveProjectionIds) {
      const record = fetched.get(id);
      if (!record?.definition) continue;
      const parsed = productProjectionInputSchema.safeParse(record.definition);
      if (!parsed.success) {
        issues.push({
          code: "MARKET_ADOPT_MISMATCH",
          message: marketText(locale, "adoptMismatchPayload"),
          reference: id,
        });
        continue;
      }
      storedProjections.set(id, { revision: record.revision, input: parsed.data, raw: record.definition });
    }
  }
  for (const sourceId of ownedSourceProjections) {
    const liveId = projectionMap.get(sourceId);
    if (!liveId || !storedProjections.has(liveId)) {
      issues.push({
        code: "MARKET_ADOPT_MISMATCH",
        message: marketText(locale, "adoptMismatchMembers", { detail: `projection '${sourceId}'` }),
        reference: sourceId,
      });
    } else if (managed.has(`PROJECTION:${liveId}`)) {
      issues.push({ code: "MARKET_ALREADY_MANAGED", message: marketText(locale, "adoptAlreadyManaged"), reference: liveId });
    }
  }

  // 3. True ownership check: never lock resources owned by another app or unclaimed shared independent products.
  const mappedLivePanelIds = [...storedPanels.keys()];
  const mappedLiveProjectionIds = [...storedProjections.keys()];
  const ownedLivePanelSet = new Set(mappedLivePanelIds);
  const [panelOwners, projectionOwners] = await Promise.all([
    appBuilderProjectStore.findResourceOwners(domainId, "panel", mappedLivePanelIds),
    appBuilderProjectStore.findResourceOwners(domainId, "projection", mappedLiveProjectionIds),
  ]);
  for (const liveId of mappedLivePanelIds) {
    const ownerAppId = panelOwners.get(liveId);
    if (ownerAppId && ownerAppId !== appId) {
      issues.push({
        code: "MARKET_ADOPT_MISMATCH",
        message: marketText(locale, "adoptMismatchMembers", { detail: `panel '${liveId}' is owned by application '${ownerAppId}'` }),
        reference: liveId,
      });
    } else if (!ownerAppId) {
      const usedBy = await readStoredProductUsedBy({
        domainId, targetKind: "PANEL", targetId: liveId, allDomains: false, filterByViewer: false,
      });
      const sharedExternally = usedBy.applications.some(use => use.applicationId !== appId)
        || usedBy.frames.some(frame => frame.id !== appId)
        || usedBy.objectDetails.length > 0
        || usedBy.components.length > 0
        || usedBy.agents.length > 0
        || usedBy.panels.some(panel => !ownedLivePanelSet.has(panel.id));
      if (sharedExternally) {
        issues.push({
          code: "MARKET_ADOPT_MISMATCH",
          message: marketText(locale, "adoptMismatchMembers", { detail: `panel '${liveId}' is shared outside application '${appId}'` }),
          reference: liveId,
        });
      }
    }
  }
  for (const liveId of mappedLiveProjectionIds) {
    const ownerAppId = projectionOwners.get(liveId);
    if (ownerAppId && ownerAppId !== appId) {
      issues.push({
        code: "MARKET_ADOPT_MISMATCH",
        message: marketText(locale, "adoptMismatchMembers", { detail: `projection '${liveId}' is owned by application '${ownerAppId}'` }),
        reference: liveId,
      });
    } else if (!ownerAppId) {
      const usedBy = await readStoredProductUsedBy({
        domainId, targetKind: "PROJECTION", targetId: liveId, allDomains: false, filterByViewer: false,
      });
      const sharedExternally = usedBy.applications.some(use => use.applicationId !== appId)
        || usedBy.frames.some(frame => frame.id !== appId)
        || usedBy.objectDetails.length > 0
        || usedBy.components.length > 0
        || usedBy.agents.length > 0
        || usedBy.panels.some(panel => !ownedLivePanelSet.has(panel.id));
      if (sharedExternally) {
        issues.push({
          code: "MARKET_ADOPT_MISMATCH",
          message: marketText(locale, "adoptMismatchMembers", { detail: `projection '${liveId}' is shared outside application '${appId}'` }),
          reference: liveId,
        });
      }
    }
  }

  if (issues.length > 0) {
    return { asset, issues, definitions, expectedEntryIds, resolvedInputs };
  }

  // 4. Reverse-extract live input bindings and verify them via applicationMarketOwner.preflight.
  const liveDocs = new Map<string, unknown>();
  const liveScripts = new Map<string, Set<string>>();
  liveDocs.set("application.json", {
    declaration: {
      names: app.names,
      descriptions: app.descriptions,
      icon: app.icon,
      groups: app.groups,
      ...(app.includePlatformAgentsInChat !== undefined && { includePlatformAgentsInChat: app.includePlatformAgentsInChat }),
    },
    entry: { path: app.entry.path, renderer: "panels" },
    panelUses: inspected.source.application.panelUses.map(sourceUse => liveUsesById.get(sourceUse.id)!),
    ...(app.framePanelId && { framePanelId: app.framePanelId }),
    ...(app.delivery && { delivery: app.delivery }),
  });
  for (const [sourceId, liveId] of panelMap) {
    const live = storedPanels.get(liveId)!.input;
    liveDocs.set(`panels/${sourceId}/panel.json`, {
      name: live.name,
      description: live.description,
      visibility: live.visibility,
      ...(live.template !== undefined && { template: live.template }),
      ...(live.theme !== undefined && { theme: live.theme }),
      manifest: live.manifest,
      ...(live.content.messages !== undefined && { content: { messages: live.content.messages } }),
    });
    if (live.content.module !== undefined) {
      liveScripts.set(`panels/${sourceId}/panel.mjs`, extractScriptLiterals(live.content.module));
    }
  }
  for (const [sourceId, liveId] of projectionMap) {
    liveDocs.set(`projections/${sourceId}.json`, storedProjections.get(liveId)!.raw);
  }

  // Fetch any synthetic disabled-placement projections referenced by live panels when optional inputs exist.
  const extraLiveProjections = new Map<string, { revision: number; input: ProductProjectionInput; raw: unknown }>(
    storedProjections,
  );
  if (pack.manifest.inputs.some(input => !input.required && input.disableWhenMissing?.length)) {
    const extraProjIds: string[] = [];
    for (const [, live] of storedPanels) {
      for (const member of Object.values(live.input.manifest.members)) {
        if ("projectionId" in member.target && !extraLiveProjections.has(member.target.projectionId)) {
          extraProjIds.push(member.target.projectionId);
        }
      }
    }
    if (extraProjIds.length) {
      const fetched = await getStoredProducts(domainId, "PROJECTION", extraProjIds);
      for (const [id, rec] of fetched) {
        if (!rec.definition) continue;
        const parsed = productProjectionInputSchema.safeParse(rec.definition);
        if (parsed.success) {
          extraLiveProjections.set(id, { revision: rec.revision, input: parsed.data, raw: rec.definition });
        }
      }
    }
  }

  const resolvedTargets: Record<string, MarketInputTarget> = {};
  const resolvedDependencies = new Map<string, MarketInstallation>();

  if (requestedInputs) {
    const declaredKeys = new Set(pack.manifest.inputs.map(input => input.key));
    for (const key of Object.keys(requestedInputs)) {
      if (!declaredKeys.has(key)) {
        issues.push({
          code: "MARKET_ADOPT_INPUT_INVALID",
          input: key,
          message: `Unknown market input: ${key}`,
          reference: key,
        });
      }
    }
  }

  if (pack.manifest.inputs.length > 0) {
    const referenceSlots = new Map(applicationInputSlots(inspected).flatMap(slot => slot.usePoints.map(use => [use, slot] as const)));
    const firstPreflight = await applicationMarketOwner.preflight({
      actor,
      package: pack,
      choices: {},
      available: [],
    });
    const preparedInstall = firstPreflight.prepared as { installations: ReadonlyMap<string, MarketInstallation> };
    const installationsById = preparedInstall.installations;
    const candidateCache = new Map<string, readonly MarketOwnerInputCandidate[]>(firstPreflight.candidates);

    const resolveInput = async (input: MarketManifest["inputs"][number]) => {
      const requested = requestedInputs?.[input.key];
      const disablePoints = new Set(input.disableWhenMissing ?? []);
      const allDisabled = !input.required
        && disablePoints.size > 0
        && input.usePoints.every(use => disablePoints.has(use) && isUsePointDisabledInLive(use, input.key, liveDocs, extraLiveProjections));

      if (allDisabled) {
        if (requested) {
          issues.push({
            code: "MARKET_ADOPT_INPUT_INVALID",
            input: input.key,
            usePoints: input.usePoints,
            message: marketText(locale, "inputUnavailable"),
          });
        }
        return;
      }

      // Refresh dependent candidates (e.g. FIELD/ACTION depending on OBJECT_TYPE) with resolved parent targets.
      if (input.type === "site" && input.dependsOn?.length) {
        const parentBindings: Record<string, MarketInputTarget> = {};
        for (const depKey of input.dependsOn) {
          if (resolvedTargets[depKey]) parentBindings[depKey] = resolvedTargets[depKey]!;
        }
        if (Object.keys(parentBindings).length === input.dependsOn.length) {
          const dependentPreflight = await applicationMarketOwner.preflight({
            actor,
            package: pack,
            choices: { inputs: parentBindings },
            available: [],
          });
          candidateCache.set(input.key, dependentPreflight.candidates.get(input.key) ?? []);
        }
      }

      const rawCandidates = candidateCache.get(input.key) ?? [];
      if (input.type === "site") {
        const jsonValues = new Set<string>();
        const scriptFiles: string[] = [];
        for (const usePoint of input.usePoints) {
          const [file, pointer] = usePoint.split("#");
          if (file.endsWith("/panel.mjs")) {
            scriptFiles.push(file);
            continue;
          }
          const liveVal = readPointerValue(liveDocs.get(file), pointer);
          if (typeof liveVal === "string" && liveVal.length > 0) {
            jsonValues.add(liveVal);
          } else {
            issues.push({
              code: "MARKET_ADOPT_INPUT_INVALID",
              input: input.key,
              usePoints: [usePoint],
              message: marketText(locale, "inputUnavailable"),
            });
            return;
          }
        }
        if (jsonValues.size > 1) {
          issues.push({
            code: "MARKET_ADOPT_INPUT_INVALID",
            input: input.key,
            usePoints: input.usePoints,
            message: marketText(locale, "inputUnavailable"),
          });
          return;
        }
        const validCandidates = rawCandidates.filter(candidate => !candidate.unavailable);
        let liveId: string | undefined = [...jsonValues][0];
        if (!liveId && scriptFiles.length > 0) {
          const matchedFromScripts = validCandidates.filter(candidate =>
            scriptFiles.every(file => liveScripts.get(file)?.has(candidate.target.id)));
          if (requested) {
            const explicit = matchedFromScripts.find(candidate => sameInputTarget(candidate.target, requested));
            liveId = explicit?.target.id;
          } else if (matchedFromScripts.length === 1) {
            liveId = matchedFromScripts[0]!.target.id;
          }
        } else if (liveId && scriptFiles.some(file => !liveScripts.get(file)?.has(liveId!))) {
          liveId = undefined;
        }
        const matched = liveId ? validCandidates.find(candidate => candidate.target.id === liveId) : undefined;
        if (!matched || (requested && !sameInputTarget(matched.target, requested))) {
          issues.push({
            code: "MARKET_ADOPT_INPUT_INVALID",
            input: input.key,
            usePoints: input.usePoints,
            message: marketText(locale, "inputUnavailable"),
          });
          return;
        }
        const depKey = input.dependsOn?.[0];
        const objectType = depKey ? resolvedTargets[depKey]?.id : undefined;
        resolvedTargets[input.key] = matched.target;
        resolvedInputs[input.key] = {
          ...matched.target,
          inputType: input.inputType,
          ...(objectType && { objectType }),
          usePoints: input.usePoints,
        };
        return;
      }

      // Package input: match an authorized installed package candidate against EVERY live usePoint.
      const packageKind = marketKindOf(input.id);
      const validCandidates = rawCandidates.filter(candidate =>
        !candidate.unavailable
        && candidate.package?.id === input.id
        && marketRequirementRefusal(candidate.package, input, candidate.target.scope.kind) === undefined
        && candidate.target.installationId !== undefined
        && installationsById.has(candidate.target.installationId));

      const matching = validCandidates.filter(candidate => {
        const dep = installationsById.get(candidate.target.installationId!)!;
        return input.usePoints.every(usePoint => {
          const slot = referenceSlots.get(usePoint);
          if (!slot) return false;
          const expectedNativeId = resolveExpectedPackageUsePoint(
            dep, packageKind, slot.inputType, String(slot.constraints.sourceId),
          );
          if (!expectedNativeId) return false;
          const [file, pointer] = usePoint.split("#");
          if (file.endsWith("/panel.mjs")) {
            return liveScripts.get(file)?.has(expectedNativeId) === true;
          }
          return readPointerValue(liveDocs.get(file), pointer) === expectedNativeId;
        });
      });

      const chosen = requested
        ? matching.find(candidate => sameInputTarget(candidate.target, requested))
        : matching.length === 1
          ? matching[0]
          : undefined;
      if (!chosen) {
        issues.push({
          code: matching.length > 1 && !requested ? "MARKET_INPUT_CHOICE_REQUIRED" : "MARKET_ADOPT_INPUT_INVALID",
          input: input.key,
          usePoints: input.usePoints,
          message: marketText(locale, matching.length > 1 && !requested ? "inputChoiceRequired" : "inputUnavailable"),
        });
        return;
      }
      const dep = installationsById.get(chosen.target.installationId!)!;
      resolvedTargets[input.key] = chosen.target;
      resolvedDependencies.set(input.key, dep);
      resolvedInputs[input.key] = {
        ...chosen.target,
        inputType: "PACKAGE",
        usePoints: input.usePoints,
      };
    };

    for (const input of pack.manifest.inputs) {
      await resolveInput(input);
    }
  }

  if (issues.length > 0) {
    return { asset, issues, definitions, expectedEntryIds, resolvedInputs };
  }

  // 5. Normalized bound + relocated payload & asset equality check.
  const boundFiles = bindApplicationInputs(inspected, pack.manifest.inputs, resolvedTargets, resolvedDependencies);
  const boundSource = parseApplicationSource(boundFiles, locale);
  if (boundSource.kind !== "panel-app") {
    issues.push({ code: "MARKET_ADOPT_MISMATCH", message: marketText(locale, "adoptMismatchPayload"), reference: app.id });
    return { asset, issues, definitions, expectedEntryIds, resolvedInputs };
  }
  // Map any synthetic disabled-placement projections generated by bindApplicationInputs.
  for (const syntheticProj of boundSource.projections) {
    if (projectionMap.has(syntheticProj.id)) continue;
    let liveProjId: string | undefined;
    for (const boundPanel of boundSource.panels) {
      const livePanelId = panelMap.get(boundPanel.id);
      const livePanel = livePanelId ? storedPanels.get(livePanelId) : undefined;
      if (!livePanel) continue;
      for (const [memberKey, boundMember] of Object.entries(boundPanel.input.manifest.members)) {
        if ("projectionId" in boundMember.target && boundMember.target.projectionId === syntheticProj.id) {
          const liveMember = livePanel.input.manifest.members[memberKey];
          if (liveMember && "projectionId" in liveMember.target) {
            liveProjId = liveMember.target.projectionId;
            break;
          }
        }
      }
      if (liveProjId) break;
    }
    if (!liveProjId || !extraLiveProjections.has(liveProjId) || !bindProjection(syntheticProj.id, liveProjId)) {
      issues.push({
        code: "MARKET_ADOPT_MISMATCH",
        message: marketText(locale, "adoptMismatchPayload"),
        reference: syntheticProj.id,
      });
      continue;
    }
    if (managed.has(`PROJECTION:${liveProjId}`)) {
      issues.push({ code: "MARKET_ALREADY_MANAGED", message: marketText(locale, "adoptAlreadyManaged"), reference: liveProjId });
      continue;
    }
    const syntheticOwner = (await appBuilderProjectStore.findResourceOwners(domainId, "projection", [liveProjId])).get(liveProjId);
    if (syntheticOwner && syntheticOwner !== appId) {
      issues.push({
        code: "MARKET_ADOPT_MISMATCH",
        message: marketText(locale, "adoptMismatchMembers", { detail: `projection '${liveProjId}' is owned by application '${syntheticOwner}'` }),
        reference: liveProjId,
      });
      continue;
    }
    storedProjections.set(liveProjId, extraLiveProjections.get(liveProjId)!);
  }
  if (issues.length > 0) {
    return { asset, issues, definitions, expectedEntryIds, resolvedInputs };
  }
  const panelIdMap = Object.fromEntries(panelMap);
  const projectionIdMap = Object.fromEntries(projectionMap);
  const pathMap: Record<string, string> = { [boundSource.application.entry.path]: app.entry.path };
  const pageKeyMap: Record<string, string> = {};
  const relocatedPanelUses = boundSource.application.panelUses.map(use => {
    const liveUse = liveUsesById.get(use.id)!;
    pathMap[use.path] = liveUse.path;
    pageKeyMap[use.pageKey] = liveUse.pageKey;
    return {
      ...use,
      path: liveUse.path,
      pageKey: liveUse.pageKey,
      ...("panelId" in use ? { panelId: panelMap.get(use.panelId) ?? use.panelId } : {}),
    };
  });
  const boundDelivery = boundSource.application.delivery;
  const relocatedDelivery = boundDelivery
    ? {
        ...boundDelivery,
        panels: boundDelivery.panels.map(id => panelMap.get(id) ?? id),
        projections: boundDelivery.projections.map(id => projectionMap.get(id) ?? id),
      }
    : undefined;
  const relocatedFrame = boundSource.application.framePanelId
    ? (panelMap.get(boundSource.application.framePanelId) ?? boundSource.application.framePanelId)
    : undefined;
  const relocatedFiles = applyPackageRelocation(boundSource, appId, {
    panelIdMap,
    projectionIdMap,
    pathMap,
    pageKeyMap,
    entry: { path: app.entry.path, renderer: "panels" },
    initialOpenEntryIds: boundSource.application.initialOpenEntryIds ?? [],
    panelUses: relocatedPanelUses,
    ...(relocatedFrame && { framePanelId: relocatedFrame }),
    ...(relocatedDelivery && { delivery: relocatedDelivery }),
  });
  const expectedSource = parseApplicationSource(relocatedFiles, locale);
  if (expectedSource.kind !== "panel-app") {
    issues.push({ code: "MARKET_ADOPT_MISMATCH", message: marketText(locale, "adoptMismatchPayload"), reference: app.id });
    return { asset, issues, definitions, expectedEntryIds, resolvedInputs };
  }

  // Compare application structural entries & delivery.
  const expectedUsesById = new Map(expectedSource.application.panelUses.map(use => [use.id, use] as const));
  for (const [useId, expUse] of expectedUsesById) {
    const liveUse = liveUsesById.get(useId)!;
    if (!isDeepStrictEqual(normalizeUseForCompare(expUse as unknown as Row), normalizeUseForCompare(liveUse as unknown as Row))) {
      issues.push({
        code: "MARKET_ADOPT_MISMATCH",
        message: marketText(locale, "adoptMismatchPayload"),
        reference: `entry:${useId}`,
      });
    }
  }
  if ((expectedSource.application.framePanelId ?? null) !== (app.framePanelId ?? null)) {
    issues.push({ code: "MARKET_ADOPT_MISMATCH", message: marketText(locale, "adoptMismatchPayload"), reference: app.id });
  }
  if (!isDeepStrictEqual(
    normalizeDeliveryForCompare(expectedSource.application.delivery),
    normalizeDeliveryForCompare(app.delivery),
  )) {
    issues.push({ code: "MARKET_ADOPT_MISMATCH", message: marketText(locale, "adoptMismatchPayload"), reference: app.id });
  }

  // Compare every owned panel definition (normalized, ignoring visibility).
  for (const expPanel of expectedSource.panels) {
    const live = storedPanels.get(expPanel.id);
    if (!live || !isDeepStrictEqual(normalizePanelForCompare(expPanel.input), normalizePanelForCompare(live.input))) {
      issues.push({
        code: "MARKET_ADOPT_MISMATCH",
        message: marketText(locale, "adoptMismatchPayload"),
        reference: expPanel.id,
      });
    }
  }

  // Compare every owned projection definition (normalized, ignoring visibility).
  for (const expProj of expectedSource.projections) {
    const live = storedProjections.get(expProj.id);
    if (!live || !isDeepStrictEqual(normalizeProjectionForCompare(expProj.input), normalizeProjectionForCompare(live.input))) {
      issues.push({
        code: "MARKET_ADOPT_MISMATCH",
        message: marketText(locale, "adoptMismatchPayload"),
        reference: expProj.id,
      });
    }
  }

  // Compare static assets.
  const liveAssets = await applicationAssetsStore.listAll(domainId, appId);
  const expectedAssets = [...expectedSource.assets]
    .map(item => ({ path: item.path, base64: item.bytes.toString("base64") }))
    .sort((a, b) => a.path.localeCompare(b.path));
  const actualAssets = [...liveAssets]
    .map(item => ({ path: item.path, base64: item.bytes.toString("base64") }))
    .sort((a, b) => a.path.localeCompare(b.path));
  if (!isDeepStrictEqual(expectedAssets, actualAssets)) {
    issues.push({ code: "MARKET_ADOPT_MISMATCH", message: marketText(locale, "adoptMismatchPayload"), reference: app.id });
  }

  if (!issues.length) {
    for (const [sourceId, liveId] of panelMap) {
      definitions.push({
        kind: "PANEL",
        id: liveId,
        sourceId,
        expectedRevision: storedPanels.get(liveId)!.revision,
      });
    }
    for (const [sourceId, liveId] of projectionMap) {
      definitions.push({
        kind: "PROJECTION",
        id: liveId,
        sourceId,
        expectedRevision: storedProjections.get(liveId)!.revision,
      });
    }
  }

  return { asset, issues, definitions, expectedEntryIds, resolvedInputs };
}

export async function commitApplicationAdoption(
  actor: MarketActor & { scope: { kind: "domain"; domainId: string } },
  appId: string,
  artifact: Record<string, unknown>,
  definitions: readonly AdoptedApplicationDefinition[],
  expectedEntryIds: readonly string[],
): Promise<MarketInstallation> {
  const domainId = actor.scope.domainId;
  const owner = { domainId, userId: actor.userId };
  const owned: OwnedResourceRef[] = definitions.map(def => ({
    kind: def.kind === "PANEL" ? "panel" : "projection",
    resourceId: def.id,
  }));
  return transaction(async client => {
    await lockProducts(client, owner);
    if (owned.length > 0) {
      const owners = await appBuilderProjectStore.claimUnclaimedResources(domainId, appId, owned, client);
      assertNoForeignResourceOwnership(appId, owners.panels, owners.projections, actor.credentials.locale);
    }
    const raw = await applicationMarketCall("adopt", appId, actor.credentials, {
      artifact,
      definitions,
      expectedEntryIds,
    });
    return fromJavaMarketInstallation(javaMarketInstallationSchema.parse(raw));
  });
}
