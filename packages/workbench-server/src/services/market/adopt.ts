import { randomUUID } from "node:crypto";
import { isDeepStrictEqual } from "node:util";
import type { RuntimeJsonObject } from "@ontomato/contracts/agent-runtime-values";
import { componentPackageRef } from "@ontomato/contracts/component-reference";
import {
  JAVA_COMPONENT_PACKAGE_PATHS, JAVA_PLATFORM_COMPONENT_PACKAGE_PATHS, JAVA_SKILL_MARKET_PATHS,
} from "@ontomato/contracts/java-component-packages";
import type {
  MarketAdoptableAsset, MarketAdoptableKind, MarketAdoptPreflightResponse, MarketAdoptRequest,
  MarketAdoptResponse, MarketCatalogCoordinate, MarketInstallation, MarketIssue,
} from "@ontomato/contracts/market";
import { localizedApplicationText } from "@ontomato/contracts/application-metadata";
import type { PanelFileInput } from "@ontomato/contracts/panel-upload";
import { workbenchManagement } from "@ontomato/contracts/workbench-management";
import { formatInvalidSkillPackageMessage } from "../../core/skills/error-message";
import { InvalidSkillPackageError } from "../../core/skills/manifest";
import { resolveLocale } from "../../i18n";
import { assertManagement } from "../../identity/management";
import { getStoredProducts, postStorage } from "../../infrastructure/product-storage-client";
import { HttpError } from "../../utils/errors";
import { inspectApplicationPayload } from "../app-builder/application-package";
import { validateApplicationInputs, validateApplicationProvides } from "../app-builder/market-inputs";
import { applicationMarketCall } from "../app-builder/market-owner";
import { readCurrentAppSdkRelease } from "../app-builder/sdk";
import { retainReferenceDetails } from "../component-packages/domain";
import { listDomainComponentPackages } from "../component-packages/domain-read";
import { inspectMarketComponentPackage } from "../component-packages/market-owner";
import { listComponentPackages, mapPlatformPackageError, readComponentPackage } from "../component-packages/store";
import { applicationCatalogueClient } from "../product-panels/application-catalogue";
import type { PanelUploadedFile } from "../product-panels/upload-store";
import { inspectMarketSkillPackage } from "../skills/market-owner";
import { requireWritableSkill } from "../skills/skill-manager";
import { readSkillView } from "../skills/view";
import { browseMarketCatalog, downloadVerifiedCoordinates, fetchIndexesForRoot } from "./catalog";
import { fromJavaMarketInstallation, javaMarketInstallations, javaMarketInstallationSchema } from "./installation-store";
import type { MarketPackage } from "./manifest";
import type { MarketActor } from "./owners";
import { describeMarketAdopt, describeMarketAdoptSource } from "./panel-forms";
import type { MarketSourceFetchDeps } from "./sources";
import { marketText } from "./text";
import { formatMarketPlanProblem, installerActor, marketArchives, type MarketCaller } from "./use-cases";

interface AdoptedApplicationDefinition {
  kind: "PANEL" | "PROJECTION";
  id: string;
  sourceId: string;
}

interface VerifiedAdoption {
  actor: MarketActor;
  asset: MarketAdoptableAsset;
  pack: MarketPackage;
  acquisition: "file" | "source";
  issues: MarketIssue[];
  impacts: MarketIssue[];
  liveDigest?: string;
  liveRevision?: number;
  applicationDefinitions?: AdoptedApplicationDefinition[];
}

function marketKindLabelKey(kind: MarketAdoptableKind): string {
  if (kind === "component-package") return "kindComponentPackage";
  if (kind === "skill") return "kindSkill";
  return "kindApplication";
}

function managedProductKeys(installations: readonly MarketInstallation[]): Set<string> {
  return new Set(
    installations.flatMap(installation =>
      installation.products
        .filter(product => product.ownership === "installed")
        .map(product => `${product.kind}:${product.id}`)),
  );
}

export async function listAdoptableAssets(
  caller: MarketCaller,
  kindFilter?: MarketAdoptableKind,
): Promise<MarketAdoptableAsset[]> {
  const actor = await installerActor(caller);
  const installations = (await javaMarketInstallations.list(actor.credentials)).installations;
  const managed = managedProductKeys(installations);
  const assets: MarketAdoptableAsset[] = [];

  if (actor.scope.kind === "deployment") {
    if (kindFilter && kindFilter !== "component-package") return [];
    const releases = await listComponentPackages();
    for (const release of releases) {
      if (managed.has(`PLATFORM_COMPONENT_PACKAGE:${release.name}`)
          || managed.has(`COMPONENT_PACKAGE:${release.name}`)) continue;
      assets.push({
        kind: "component-package",
        assetId: release.name,
        label: release.name,
        version: release.version,
        digest: release.digest,
        members: release.components.map(component => component.componentId),
      });
    }
    return assets.sort((left, right) => left.label.localeCompare(right.label));
  }

  const domainId = actor.scope.domainId;
  const locale = resolveLocale(actor.credentials.locale);

  if (!kindFilter || kindFilter === "component-package") {
    const releases = await listDomainComponentPackages(domainId, actor.credentials);
    for (const release of releases) {
      const ref = componentPackageRef("domain", release.name);
      if (managed.has(`DOMAIN_COMPONENT_PACKAGE:${ref}`) || managed.has(`COMPONENT_PACKAGE:${ref}`)) continue;
      assets.push({
        kind: "component-package",
        assetId: release.name,
        label: release.name,
        version: release.version,
        digest: release.digest,
        members: release.components.map(component => component.componentId),
      });
    }
  }

  if (!kindFilter || kindFilter === "skill") {
    const { registry } = await readSkillView(domainId, actor.credentials);
    for (const entry of registry.getSkills()) {
      if (entry.source.kind !== "domain") continue;
      if (managed.has(`SKILL:${entry.skill.name}`)) continue;
      assets.push({
        kind: "skill",
        assetId: entry.skill.name,
        label: entry.displayTitle ?? entry.skill.name,
        revision: entry.source.revision,
      });
    }
  }

  if (!kindFilter || kindFilter === "application") {
    const page = await applicationCatalogueClient(actor.credentials).query({ scope: "maintainable", size: 100 });
    for (const row of page.rows) {
      if (row.source !== "domain" || !row.canMaintain) continue;
      if (managed.has(`APPLICATION:${row.id}`)) continue;
      assets.push({
        kind: "application",
        assetId: row.id,
        label: localizedApplicationText(row.names, locale) || row.id,
      });
    }
  }

  return assets.sort((left, right) =>
    left.kind.localeCompare(right.kind) || left.label.localeCompare(right.label, locale),
  );
}

async function resolveAdoptionArtifact(
  request: MarketAdoptRequest,
  files: readonly Buffer[] | undefined,
  locale: string | undefined,
  deps: MarketSourceFetchDeps,
): Promise<{ pack: MarketPackage; acquisition: "file" | "source" }> {
  if (files && files.length > 0) {
    const parsed = marketArchives(files, locale);
    const matching = parsed.filter(item => item.manifest.kind === request.kind);
    if (matching.length === 1) return { pack: matching[0]!, acquisition: "file" };
    if (parsed.length === 1) return { pack: parsed[0]!, acquisition: "file" };
    throw new HttpError(400, marketText(locale, "rootMissing"), "MARKET_PACKAGE_MISSING");
  }
  if (request.source) {
    const { indexes } = await fetchIndexesForRoot(request.source.source, locale, deps);
    const [downloaded] = await downloadVerifiedCoordinates(indexes, [request.source], locale, deps);
    return { pack: downloaded!.package, acquisition: "source" };
  }
  throw new HttpError(400, marketText(locale, "rootMissing"), "MARKET_PACKAGE_MISSING");
}

function buildAdoptedInputs(
  pack: MarketPackage,
  provided: MarketAdoptRequest["inputs"],
): MarketInstallation["inputs"] {
  if (!provided) return {};
  const declarations = new Map(pack.manifest.inputs.map(input => [input.key, input]));
  const result: MarketInstallation["inputs"] = {};
  for (const [key, target] of Object.entries(provided)) {
    const declaration = declarations.get(key);
    if (!declaration) {
      throw new HttpError(400, `Unknown market input: ${key}`, "INVALID_REQUEST");
    }
    if (!target) continue;
    result[key] = {
      ...target,
      inputType: declaration.type === "site" ? declaration.inputType : "PACKAGE",
      usePoints: declaration.usePoints,
    };
  }
  return result;
}

function panelProjectionTargets(definition: Record<string, unknown> | null | undefined): Map<string, string> {
  const result = new Map<string, string>();
  const manifest = definition?.manifest;
  if (!manifest || typeof manifest !== "object" || Array.isArray(manifest)) return result;
  const members = (manifest as Record<string, unknown>).members;
  if (!members || typeof members !== "object" || Array.isArray(members)) return result;
  for (const [memberKey, member] of Object.entries(members as Record<string, unknown>)) {
    if (!member || typeof member !== "object" || Array.isArray(member)) continue;
    const target = (member as Record<string, unknown>).target;
    if (!target || typeof target !== "object" || Array.isArray(target)) continue;
    const projectionId = (target as Record<string, unknown>).projectionId;
    if (typeof projectionId === "string" && projectionId.length > 0) {
      result.set(memberKey, projectionId);
    }
  }
  return result;
}

async function verifyAdoption(
  caller: MarketCaller,
  request: MarketAdoptRequest,
  files: readonly Buffer[] | undefined,
  deps: MarketSourceFetchDeps = {},
): Promise<VerifiedAdoption> {
  const actor = await installerActor(caller);
  const locale = actor.credentials.locale;
  const scoped = (await javaMarketInstallations.list(actor.credentials)).installations;
  const managed = managedProductKeys(scoped);
  const { pack, acquisition } = await resolveAdoptionArtifact(request, files, locale, deps);
  const issues: MarketIssue[] = [];
  const impacts: MarketIssue[] = [];

  if (request.kind === "component-package") {
    const live = actor.scope.kind === "deployment"
      ? await readComponentPackage(request.assetId)
      : (await listDomainComponentPackages(actor.scope.domainId, actor.credentials))
        .find(release => release.name === request.assetId) ?? null;
    if (!live) {
      throw new HttpError(404, `Component package '${request.assetId}' is not found`, "COMPONENT_PACKAGE_NOT_FOUND");
    }
    const asset: MarketAdoptableAsset = {
      kind: "component-package",
      assetId: live.name,
      label: live.name,
      version: live.version,
      digest: live.digest,
      members: live.components.map(component => component.componentId),
    };
    const productKey = actor.scope.kind === "deployment"
      ? `PLATFORM_COMPONENT_PACKAGE:${live.name}`
      : `DOMAIN_COMPONENT_PACKAGE:${componentPackageRef("domain", live.name)}`;
    const legacyKey = actor.scope.kind === "deployment"
      ? `COMPONENT_PACKAGE:${live.name}`
      : `COMPONENT_PACKAGE:${componentPackageRef("domain", live.name)}`;
    if (managed.has(productKey) || managed.has(legacyKey)) {
      issues.push({ code: "MARKET_ALREADY_MANAGED", message: marketText(locale, "adoptAlreadyManaged"), reference: live.name });
    }
    if (pack.manifest.kind !== "component-package") {
      issues.push({ code: "MARKET_ADOPT_KIND_MISMATCH", message: marketText(locale, "adoptKindMismatch"), reference: pack.manifest.id });
    } else {
      if (scoped.some(item => item.id === pack.manifest.id)) {
        issues.push({
          code: "MARKET_ALREADY_INSTALLED",
          message: marketText(locale, "adoptAlreadyInstalled", { id: pack.manifest.id }),
          reference: pack.manifest.id,
        });
      }
      const { release: candidate } = await inspectMarketComponentPackage(pack);
      if (candidate.name !== live.name) {
        issues.push({
          code: "MARKET_ADOPT_MISMATCH",
          message: marketText(locale, "adoptMismatchName", { actual: candidate.name, expected: live.name }),
          reference: live.name,
        });
      } else if (candidate.version !== live.version) {
        issues.push({
          code: "MARKET_ADOPT_MISMATCH",
          message: marketText(locale, "adoptMismatchVersion", { actual: candidate.version, expected: live.version }),
          reference: live.name,
        });
      } else if (candidate.digest !== live.digest) {
        issues.push({
          code: "MARKET_ADOPT_MISMATCH",
          message: marketText(locale, "adoptMismatchPayload"),
          reference: live.name,
        });
      }
    }
    if (!issues.length) {
      impacts.push({
        code: "MARKET_ADOPT_READY",
        message: marketText(locale, "adoptReady", {
          kind: marketText(locale, marketKindLabelKey(request.kind)),
          asset: asset.label,
          artifact: `${pack.manifest.id}@${pack.manifest.version}`,
        }),
        reference: asset.assetId,
      });
    }
    return { actor, asset, pack, acquisition, issues, impacts, liveDigest: live.digest };
  }

  if (actor.scope.kind !== "domain") {
    throw new HttpError(
      422,
      marketText(locale, request.kind === "skill" ? "skillScope" : "applicationScope"),
      "MARKET_SCOPE_UNSUPPORTED",
    );
  }
  const domainId = actor.scope.domainId;

  if (request.kind === "skill") {
    await assertManagement(workbenchManagement.skillLibraryChange, { domainId }, actor.credentials);
    const { registry } = await readSkillView(domainId, actor.credentials);
    const entry = registry.getSkillById(request.assetId);
    if (!entry) {
      throw new HttpError(404, `Skill '${request.assetId}' not found`, "SKILL_NOT_FOUND");
    }
    const source = requireWritableSkill(entry);
    const asset: MarketAdoptableAsset = {
      kind: "skill",
      assetId: entry.skill.name,
      label: entry.displayTitle ?? entry.skill.name,
      revision: source.revision,
    };
    if (managed.has(`SKILL:${entry.skill.name}`)) {
      issues.push({ code: "MARKET_ALREADY_MANAGED", message: marketText(locale, "adoptAlreadyManaged"), reference: entry.skill.name });
    }
    if (pack.manifest.kind !== "skill") {
      issues.push({ code: "MARKET_ADOPT_KIND_MISMATCH", message: marketText(locale, "adoptKindMismatch"), reference: pack.manifest.id });
    } else {
      if (scoped.some(item => item.id === pack.manifest.id)) {
        issues.push({
          code: "MARKET_ALREADY_INSTALLED",
          message: marketText(locale, "adoptAlreadyInstalled", { id: pack.manifest.id }),
          reference: pack.manifest.id,
        });
      }
      let inspected;
      try {
        inspected = inspectMarketSkillPackage(pack);
      } catch (error) {
        if (error instanceof InvalidSkillPackageError) {
          throw new HttpError(error.status, formatInvalidSkillPackageMessage(error, locale), error.code);
        }
        throw error;
      }
      if (inspected.id !== entry.skill.name) {
        issues.push({
          code: "MARKET_ADOPT_MISMATCH",
          message: marketText(locale, "adoptMismatchName", { actual: inspected.id, expected: entry.skill.name }),
          reference: entry.skill.name,
        });
      } else {
        const liveFiles = [...(await entry.provide()).files]
          .map(({ path, content }) => ({ path, content }))
          .sort((left, right) => left.path.localeCompare(right.path));
        const candidateFiles = [...inspected.files]
          .map(({ path, content }) => ({ path, content }))
          .sort((left, right) => left.path.localeCompare(right.path));
        if (!isDeepStrictEqual(liveFiles, candidateFiles)) {
          issues.push({
            code: "MARKET_ADOPT_MISMATCH",
            message: marketText(locale, "adoptMismatchPayload"),
            reference: entry.skill.name,
          });
        }
      }
    }
    if (!issues.length) {
      impacts.push({
        code: "MARKET_ADOPT_READY",
        message: marketText(locale, "adoptReady", {
          kind: marketText(locale, marketKindLabelKey(request.kind)),
          asset: asset.label,
          artifact: `${pack.manifest.id}@${pack.manifest.version}`,
        }),
        reference: asset.assetId,
      });
    }
    return { actor, asset, pack, acquisition, issues, impacts, liveRevision: source.revision };
  }

  // Application adoption
  const app = await applicationCatalogueClient(actor.credentials).record(request.assetId);
  if (app.source !== "domain" || !app.canMaintain) {
    throw new HttpError(403, "Application maintenance permission is required", "FORBIDDEN");
  }
  const asset: MarketAdoptableAsset = {
    kind: "application",
    assetId: app.id,
    label: localizedApplicationText(app.names, resolveLocale(locale)) || app.id,
  };
  if (managed.has(`APPLICATION:${app.id}`)) {
    issues.push({ code: "MARKET_ALREADY_MANAGED", message: marketText(locale, "adoptAlreadyManaged"), reference: app.id });
  }
  const definitions: AdoptedApplicationDefinition[] = [];
  if (pack.manifest.kind !== "application") {
    issues.push({ code: "MARKET_ADOPT_KIND_MISMATCH", message: marketText(locale, "adoptKindMismatch"), reference: pack.manifest.id });
  } else {
    const { manifest: sdk } = await readCurrentAppSdkRelease();
    const inspected = inspectApplicationPayload(pack.files, sdk, locale);
    validateApplicationProvides(inspected, pack.manifest.provides);
    validateApplicationInputs(inspected, pack.manifest.inputs);

    const ownedSourcePanels = new Set(inspected.source.panels.map(panel => panel.id));
    const ownedSourceProjections = new Set(inspected.source.projections.map(projection => projection.id));
    const panelMap = new Map<string, string>();
    const liveUsesById = new Map(app.panelUses.map(use => [use.id, use]));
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
        const mapped = panelMap.get(sourceUse.panelId);
        if (mapped && mapped !== liveUse.panelId) {
          issues.push({
            code: "MARKET_ADOPT_MISMATCH",
            message: marketText(locale, "adoptMismatchMembers", { detail: `panel '${sourceUse.panelId}'` }),
            reference: sourceUse.panelId,
          });
        } else {
          panelMap.set(sourceUse.panelId, liveUse.panelId);
        }
      }
    }
    if (inspected.source.application.framePanelId && ownedSourcePanels.has(inspected.source.application.framePanelId)) {
      if (!app.framePanelId) {
        issues.push({
          code: "MARKET_ADOPT_MISMATCH",
          message: marketText(locale, "adoptMismatchMembers", { detail: `framePanelId '${inspected.source.application.framePanelId}'` }),
          reference: inspected.source.application.framePanelId,
        });
      } else {
        panelMap.set(inspected.source.application.framePanelId, app.framePanelId);
      }
    }
    // Fall back to direct ID lookup for any owned panel not mounted directly on an entry.
    const unmappedPanels = [...ownedSourcePanels].filter(sourceId => !panelMap.has(sourceId));
    if (unmappedPanels.length) {
      const direct = await getStoredProducts(domainId, "PANEL", unmappedPanels);
      for (const sourceId of unmappedPanels) {
        if (direct.has(sourceId)) panelMap.set(sourceId, sourceId);
      }
    }

    const livePanelIds = [...new Set(panelMap.values())];
    const storedPanels = livePanelIds.length ? await getStoredProducts(domainId, "PANEL", livePanelIds) : new Map();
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

    const projectionMap = new Map<string, string>();
    for (const sourcePanel of inspected.source.panels) {
      const livePanelId = panelMap.get(sourcePanel.id);
      const livePanel = livePanelId ? storedPanels.get(livePanelId) : undefined;
      if (!livePanel) continue;
      const liveTargets = panelProjectionTargets(livePanel.definition);
      for (const [memberKey, member] of Object.entries(sourcePanel.input.manifest.members)) {
        if (!("projectionId" in member.target)) continue;
        const sourceProjectionId = member.target.projectionId;
        if (!ownedSourceProjections.has(sourceProjectionId)) continue;
        const liveProjectionId = liveTargets.get(memberKey);
        if (liveProjectionId) {
          projectionMap.set(sourceProjectionId, liveProjectionId);
        }
      }
    }
    const unmappedProjections = [...ownedSourceProjections].filter(sourceId => !projectionMap.has(sourceId));
    if (unmappedProjections.length) {
      const direct = await getStoredProducts(domainId, "PROJECTION", unmappedProjections);
      for (const sourceId of unmappedProjections) {
        if (direct.has(sourceId)) projectionMap.set(sourceId, sourceId);
      }
    }
    const liveProjectionIds = [...new Set(projectionMap.values())];
    const storedProjections = liveProjectionIds.length
      ? await getStoredProducts(domainId, "PROJECTION", liveProjectionIds)
      : new Map();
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

    if (!issues.length) {
      for (const [sourceId, liveId] of panelMap) {
        definitions.push({ kind: "PANEL", id: liveId, sourceId });
      }
      for (const [sourceId, liveId] of projectionMap) {
        definitions.push({ kind: "PROJECTION", id: liveId, sourceId });
      }
    }
  }

  if (!issues.length) {
    impacts.push({
      code: "MARKET_ADOPT_READY",
      message: marketText(locale, "adoptReady", {
        kind: marketText(locale, marketKindLabelKey(request.kind)),
        asset: asset.label,
        artifact: `${pack.manifest.id}@${pack.manifest.version}`,
      }),
      reference: asset.assetId,
    });
  }
  return { actor, asset, pack, acquisition, issues, impacts, applicationDefinitions: definitions };
}

export async function preflightMarketAdopt(
  caller: MarketCaller,
  request: MarketAdoptRequest,
  files?: readonly Buffer[],
  deps: MarketSourceFetchDeps = {},
): Promise<MarketAdoptPreflightResponse> {
  const verified = await verifyAdoption(caller, request, files, deps);
  const { id, version, kind, title, description } = verified.pack.manifest;
  return {
    ok: verified.issues.length === 0,
    asset: verified.asset,
    artifact: { id, version, kind, title, description },
    issues: verified.issues,
    impacts: verified.impacts,
  };
}

export async function adoptMarketAsset(
  caller: MarketCaller,
  request: MarketAdoptRequest,
  files?: readonly Buffer[],
  deps: MarketSourceFetchDeps = {},
): Promise<MarketAdoptResponse> {
  const verified = await verifyAdoption(caller, request, files, deps);
  const { actor, pack, acquisition, issues, liveDigest, liveRevision, applicationDefinitions } = verified;
  const locale = actor.credentials.locale;
  if (issues.length > 0) {
    throw new HttpError(409, issues[0]!.message, issues[0]!.code, {
      asset: verified.asset,
      issues,
      impacts: verified.impacts,
    });
  }

  const { id, title, version, platformRange, checksum, sourceLevel } = pack.manifest;
  const artifact = {
    instanceId: randomUUID(),
    id,
    title,
    version,
    platformRange,
    checksum,
    sourceLevel,
    acquisition,
    inputs: buildAdoptedInputs(pack, request.inputs),
  };

  if (request.kind === "component-package") {
    if (actor.scope.kind === "deployment") {
      const raw = await postStorage(
        "platform-package-market-adopt",
        JAVA_PLATFORM_COMPONENT_PACKAGE_PATHS.marketAdopt,
        { name: request.assetId, expectedDigest: liveDigest, artifact },
        actor.credentials,
      ).catch(mapPlatformPackageError);
      return { installation: fromJavaMarketInstallation(javaMarketInstallationSchema.parse(raw)) };
    }
    const raw = await postStorage(
      "package-market-adopt",
      JAVA_COMPONENT_PACKAGE_PATHS.marketAdopt,
      { domainId: actor.scope.domainId, name: request.assetId, expectedDigest: liveDigest, artifact },
      actor.credentials,
    ).catch(retainReferenceDetails);
    return { installation: fromJavaMarketInstallation(javaMarketInstallationSchema.parse(raw)) };
  }

  if (request.kind === "skill") {
    if (actor.scope.kind !== "domain") {
      throw new HttpError(422, marketText(locale, "skillScope"), "MARKET_SCOPE_UNSUPPORTED");
    }
    const raw = await postStorage(
      "skill-market-adopt",
      JAVA_SKILL_MARKET_PATHS.adopt,
      { domainId: actor.scope.domainId, id: request.assetId, expectedRevision: liveRevision, artifact },
      actor.credentials,
    );
    return { installation: fromJavaMarketInstallation(javaMarketInstallationSchema.parse(raw)) };
  }

  const raw = await applicationMarketCall("adopt", request.assetId, actor.credentials, {
    artifact,
    definitions: applicationDefinitions ?? [],
  });
  return { installation: fromJavaMarketInstallation(javaMarketInstallationSchema.parse(raw)) };
}

export async function prepareMarketAdoptForm(
  caller: MarketCaller,
  target: { kind: MarketAdoptableKind; assetId: string },
  selection: { references: PanelFileInput[]; files: PanelUploadedFile[] },
  incoming: RuntimeJsonObject,
) {
  const actor = await installerActor(caller);
  const locale = actor.credentials.locale;
  let preflight: MarketAdoptPreflightResponse | undefined;
  let problem: string | undefined;
  if (selection.files.length > 0) {
    try {
      preflight = await preflightMarketAdopt(
        caller,
        { kind: target.kind, assetId: target.assetId },
        selection.files.map(file => file.bytes),
      );
    } catch (error) {
      problem = formatMarketPlanProblem(error, locale);
    }
  }
  return describeMarketAdopt({
    kind: target.kind,
    assetId: target.assetId,
    references: selection.references,
    incoming,
    preflight,
    problem,
    locale,
  });
}

export async function prepareMarketAdoptSourceForm(
  caller: MarketCaller,
  target: { kind: MarketAdoptableKind; assetId: string },
  incoming: RuntimeJsonObject,
  deps: MarketSourceFetchDeps = {},
) {
  const actor = await installerActor(caller);
  const locale = actor.credentials.locale;
  const catalog = await browseMarketCatalog(actor.credentials, { kind: target.kind }, deps);
  const coordinates: Array<MarketCatalogCoordinate & { title: string; description: string }> = catalog.items.map(item => ({
    source: item.source,
    id: item.id,
    version: item.version,
    title: item.title,
    description: item.description,
  }));
  const requested = incoming.coordinate && typeof incoming.coordinate === "object" && !Array.isArray(incoming.coordinate)
    ? incoming.coordinate as Record<string, unknown>
    : undefined;
  const selected = requested
    ? coordinates.find(item =>
      item.source === requested.source && item.id === requested.id && item.version === requested.version)
    : undefined;

  let preflight: MarketAdoptPreflightResponse | undefined;
  let problem: string | undefined;
  if (selected) {
    try {
      preflight = await preflightMarketAdopt(
        caller,
        { kind: target.kind, assetId: target.assetId, source: { source: selected.source, id: selected.id, version: selected.version } },
        undefined,
        deps,
      );
    } catch (error) {
      problem = formatMarketPlanProblem(error, locale);
    }
  }
  return describeMarketAdoptSource({
    kind: target.kind,
    assetId: target.assetId,
    coordinates,
    selected: selected ? { source: selected.source, id: selected.id, version: selected.version } : undefined,
    preflight,
    problem,
    diagnostics: catalog.diagnostics,
    locale,
  });
}
