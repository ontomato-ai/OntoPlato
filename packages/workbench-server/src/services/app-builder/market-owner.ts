import { randomUUID } from "node:crypto";
import { z } from "zod";
import {
  applicationCatalogueCreateSchema,
  relocateApplicationSourceRequestSchema, relocateApplicationSourceResultSchema,
} from "@ontomato/contracts/application-catalogue";
import { applicationPanelReferencesRequestSchema } from "@ontomato/contracts/product-panels";
import { extractPanelReferenceEdges, extractProjectionReferenceEdges } from "@ontomato/contracts/product-reference-edges";
import type { ProductStorageBatchUpsertItem } from "@ontomato/contracts/java-product-storage";
import { parseComponentPackageRef, parseComponentReference } from "@ontomato/contracts/component-reference";
import { APPLICATION, AGENT_DEFINITION, OBJECT_TYPE, PRODUCT_PANEL, PRODUCT_PROJECTION, SDK_COMPONENT } from "@ontomato/contracts/platform-object-types";
import type { MarketInputTarget, MarketInstallation, MarketIssue } from "@ontomato/contracts/market";
import { transaction } from "../../infrastructure/postgres-transaction";
import { findCurrentProducts } from "../../infrastructure/product-current";
import { lockProducts } from "../../infrastructure/product-write-lock";
import { postStorage } from "../../infrastructure/product-storage-client";
import type { AssistantCredentials } from "../../utils/assistant-credentials";
import { HttpError } from "../../utils/errors";
import { readObjectActions } from "../action/catalog";
import { applicationAssetsStore } from "../application-assets/store";
import type { AssistantOwner } from "../assistant/store";
import { assistantName } from "../assistant/labels";
import { assistantStore } from "../assistant/store";
import { fromJavaMarketInstallation, javaMarketInstallationSchema, marketDependencyInventory } from "../market/installation-store";
import { marketKindOf, type MarketManifest, type MarketPackageInput } from "../market/manifest";
import { marketText } from "../market/text";
import {
  marketRequestedInput, type MarketActor, type MarketInstallContext, type MarketOwner, type MarketOwnerInputCandidate,
} from "../market/owners";
import { componentPackageDependencyTarget } from "../component-packages/market-owner";
import { createOntologyModelReadAdapter } from "../ontology-model/model-reads";
import { PlatformOntologyOwnerReaders } from "../platform-ontology/owners";
import { decideObjects, readObjectRanges } from "../product-governance/authorization";
import { listVisibleCurrentProducts, readCurrentProductVisibility } from "../product-panels/access";
import { applicationCatalogueClient } from "../product-panels/application-catalogue";
import { readAuthorComponentCatalogue } from "../product-panels/component-catalogue";
import { publishCurrentProductChanges, requireOrdinaryProjection, validateApplicationPanelReferences, validateProjectionForSave } from "../product-panels/current";
import { validateCurrentProductReferences } from "../product-panels/references";
import { skillDependencyTarget } from "../skills/market-owner";
import { skillManager } from "../skills/skill-manager";
import { readSkillView } from "../skills/view";
import { applyPackageRelocation, inspectApplicationPayload, type InspectedApplicationPackage, type PackageSource } from "./application-package";
import { verifyApplicationComponentDependencies } from "./component-dependencies";
import {
  bindApplicationInputs, findComponentPackageRootProduct, installedApplicationMembers,
  validateApplicationInputs, validateApplicationProvides,
} from "./market-inputs";
import { assertNoForeignResourceOwnership, deleteBuilderRecords } from "./project-service";
import { appBuilderProjectStore, type OwnedResourceRef } from "./project-store";
import { readCurrentAppSdkRelease } from "./sdk";
import { parseApplicationSource } from "./source-codec";

export function applicationMarketCall(operation: string, appId: string, credentials: AssistantCredentials, body: unknown) {
  return postStorage(`application-market-${operation}`,
    `/internal/platform/applications/${encodeURIComponent(appId)}/market/${operation}`, body, credentials);
}

export async function readApplicationExportDependencies(
  appId: string,
  references: readonly { kind: string; id: string }[],
  draft: boolean,
  credentials: AssistantCredentials,
): Promise<MarketInstallation[]> {
  if (!references.length) return [];
  const raw = await applicationMarketCall("export-dependencies", appId, credentials, { references, draft });
  return z.array(javaMarketInstallationSchema).parse(raw).map(fromJavaMarketInstallation);
}

export function installedApplicationId(products: readonly { kind: string; id: string; ownership: string }[]) {
  return products.find(product => product.kind === "APPLICATION" && product.ownership === "installed")?.id;
}

export function applicationDependencyTarget(installation: MarketInstallation): MarketInputTarget {
  return {
    id: installation.id,
    scope: installation.scope,
    installationId: installation.instanceId,
  };
}

async function resolveInstalledPackageCandidates(
  marketActor: MarketActor,
  packageInputs: readonly MarketPackageInput[],
  preloaded?: {
    components?: ReadonlyMap<string, { label: string; packageName?: string }>;
  },
): Promise<{
  candidates: Map<string, readonly MarketOwnerInputCandidate[]>;
  inventory: readonly MarketInstallation[];
}> {
  const candidates = new Map<string, readonly MarketOwnerInputCandidate[]>();
  if (!packageInputs.length) {
    return { candidates, inventory: [] };
  }
  const actor = requireDomain({ actor: marketActor });
  const inventory = await marketDependencyInventory(marketActor.credentials);
  const needsComponents = packageInputs.some(input => marketKindOf(input.id) === "component-package");
  const components = needsComponents
    ? (preloaded?.components ?? await readAuthorComponentCatalogue(actor, marketActor.credentials))
    : new Map<string, { label: string; packageName?: string }>();
  const componentPackages = new Set(
    [...components.values()].flatMap(entry => entry.packageName ? [entry.packageName] : []),
  );
  const needsSkills = packageInputs.some(input => marketKindOf(input.id) === "skill");
  const visibleSkills = needsSkills
    ? new Set((await readSkillView(actor.domainId, marketActor.credentials)).registry.getSkills().map(entry => entry.skill.name))
    : undefined;

  for (const input of packageInputs) {
    const family = marketKindOf(input.id);
    const choices: MarketOwnerInputCandidate[] = [];
    for (const record of inventory.filter(record => record.id === input.id)) {
      if (family === "component-package") {
        const root = findComponentPackageRootProduct(record.products);
        if (!root || !componentPackages.has(root.id)) continue;
        const provides = [...new Set(record.products
          .filter(product => product.ownership === "installed" && product.kind === "COMPONENT" && components.has(product.id))
          .flatMap(product => {
            const ref = parseComponentReference(product.id);
            return [
              product.id,
              ...(product.sourceId ? [product.sourceId] : []),
              ...(ref.source === "domain-package" || ref.source === "platform-package"
                ? [ref.declarationId, ref.memberName]
                : []),
            ];
          }))];
        const scopeLabel = marketText(marketActor.credentials.locale, record.scope.kind);
        choices.push({
          label: `${parseComponentPackageRef(root.id).name} (${scopeLabel})`,
          target: componentPackageDependencyTarget(record),
          package: { id: record.id, version: record.version, provides },
        });
      } else if (family === "skill" && record.scope.kind === "domain") {
        const skillProduct = record.products.find(product => product.ownership === "installed" && product.kind === "SKILL");
        if (!skillProduct || !visibleSkills?.has(skillProduct.id)) continue;
        const provides = [...new Set([skillProduct.id, ...(skillProduct.sourceId ? [skillProduct.sourceId] : [])])];
        choices.push({
          label: record.title ?? skillProduct.id,
          target: skillDependencyTarget(record),
          package: { id: record.id, version: record.version, provides },
        });
      } else if (family === "application" && record.scope.kind === "domain") {
        const id = installedApplicationId(record.products)!;
        const application = await applicationCatalogueClient(marketActor.credentials).record(id).catch(error => {
          if (error instanceof HttpError && (error.status === 403 || error.status === 404)) return null;
          throw error;
        });
        if (!application) continue;
        choices.push({
          label: application.names[marketActor.credentials.locale ?? "en"] ?? Object.values(application.names)[0] ?? id,
          target: applicationDependencyTarget(record),
          package: { id: record.id, version: record.version, provides: installedApplicationMembers(record.products) },
        });
      }
    }
    candidates.set(input.key, choices);
  }
  return { candidates, inventory };
}

function requireDomain(context: Pick<MarketInstallContext, "actor">): AssistantOwner {
  if (context.actor.scope.kind !== "domain") {
    throw new HttpError(422, marketText(context.actor.credentials.locale, "applicationScope"), "MARKET_SCOPE_UNSUPPORTED");
  }
  return { userId: context.actor.userId, domainId: context.actor.scope.domainId };
}

interface PreparedApplicationInstall {
  pack: InspectedApplicationPackage;
  installations: ReadonlyMap<string, MarketInstallation>;
}

async function inspect(context: MarketInstallContext) {
  const { manifest: sdk } = await readCurrentAppSdkRelease();
  const pack = inspectApplicationPayload(context.package.files, sdk, context.actor.credentials.locale);
  validateApplicationProvides(pack, context.package.manifest.provides);
  validateApplicationInputs(pack, context.package.manifest.inputs);
  for (const projection of pack.source.projections) requireOrdinaryProjection(projection.input);
  return pack;
}

type SiteInput = Extract<MarketManifest["inputs"][number], { type: "site" }>;

async function nativeChoices(input: SiteInput, context: MarketInstallContext, actor: AssistantOwner): Promise<Array<{ id: string; label: string; unavailable?: string }>> {
  const credentials = context.actor.credentials;
  const parent = input.dependsOn?.[0];
  switch (input.inputType) {
    case "OBJECT_TYPE": {
      const ontology = createOntologyModelReadAdapter(actor, credentials);
      const sourceId = typeof input.constraints.sourceId === "string" ? input.constraints.sourceId : undefined;
      if (sourceId && await ontology.objectTypeModelLayer(sourceId) === "knowledge") {
        // Explicit built-in knowledge references accept only the same knowledge class when available in the target domain.
        const resolved = await ontology.resolveObjectTypes([sourceId], { modelLayer: "knowledge" });
        return resolved.options
          .filter(item => String(item.value) === sourceId)
          .map(item => ({ id: String(item.value), label: item.label, unavailable: item.unavailable?.reason }));
      }
      return (await ontology.objectTypeOptions({ modelLayer: "business" })).options
        .map(item => ({ id: String(item.value), label: item.label, unavailable: item.unavailable?.reason }));
    }
    case "FIELD": {
      const className = parent && marketRequestedInput(context, parent)?.id;
      if (!className) return [];
      return (await createOntologyModelReadAdapter(actor, credentials).list("platform:Attribute"))
        .filter(row => row.fields.className === className)
        .map(row => ({ id: row.fields.name as string, label: row.label,
          unavailable: input.constraints.fieldType === undefined || row.fields.type === input.constraints.fieldType
            ? undefined : marketText(credentials.locale, "fieldTypeRequired", { type: String(input.constraints.fieldType) }) }));
    }
    case "ACTION": {
      const target = parent && marketRequestedInput(context, parent)?.id;
      const { actions } = await readObjectActions(credentials, target || undefined);
      return actions.map(action => ({ id: action.declaration.id, label: action.name }));
    }
    case "AGENT": {
      const { USE } = await readObjectRanges("AGENT", ["USE"], credentials);
      return (await assistantStore.agentDefinitionSummaries(actor.domainId, USE, { includeSystem: true }))
        .map(agent => ({ id: agent.id, label: assistantName(agent, credentials.locale),
          unavailable: agent.enabled ? undefined : marketText(credentials.locale, "agentDisabled") }));
    }
    case "SKILL": {
      await skillManager.countSkills(actor.domainId, credentials);
      return (await readSkillView(actor.domainId, credentials)).registry.getSkills().map(entry => ({ id: entry.skill.name, label: entry.skill.name }));
    }
    case "PANEL":
    case "PROJECTION": {
      const kind = input.inputType === "PANEL" ? "panel" : "projection";
      const visibility = await readCurrentProductVisibility(kind, actor.domainId, credentials, false);
      return (await listVisibleCurrentProducts(visibility, { includeDefinition: true })).map(row => ({ id: row.id, label: typeof row.definition.name === "string" ? row.definition.name : row.id }));
    }
    case "METRIC": {
      const reply = await new PlatformOntologyOwnerReaders(actor, credentials).metricViews();
      if (!reply.ok) throw new HttpError(reply.status === "refused" ? 403 : 502, reply.reason, "MARKET_INPUT_OWNER_UNAVAILABLE");
      const metrics = reply.data.filter(metric => metric.status === "PUBLISHED");
      const decisions = await decideObjects(metrics.map(metric => ({
        target: { domainId: actor.domainId, kind: "METRIC", id: metric.id },
        ownerFacts: { ownerId: metric.createdBy ?? null, state: "PUBLISHED" },
        verb: "USE",
      })), credentials);
      return metrics.filter((_, index) => decisions[index].allowed).map(metric => ({ id: metric.id, label: metric.name }));
    }
    default:
      throw new HttpError(422, marketText(credentials.locale, "unsupportedInput", { type: input.inputType }), "MARKET_APPLICATION_INPUT_INVALID");
  }
}

function registrationOf(source: PackageSource, open: boolean) {
  const { application } = source;
  return applicationCatalogueCreateSchema.parse({
    ...application,
    initialOpenEntryIds: open ? application.panelUses.map(use => use.id) : [],
  });
}

const nativeUse = z.object({
  productId: z.string(),
  references: z.object({
    applications: z.array(z.object({ applicationId: z.string(), entryId: z.string(), path: z.string() })),
    frames: z.array(z.object({ id: z.string() })),
    panels: z.array(z.object({ id: z.string() })),
    projections: z.array(z.object({ id: z.string() })),
    objectDetails: z.array(z.object({ className: z.string() })),
    components: z.array(z.object({ id: z.string() })),
    agents: z.array(z.object({ id: z.string() })),
  }),
});

async function useIssues(credentials: AssistantCredentials, appId: string,
  products: readonly { id: string; ownership: string }[], removing?: ReadonlySet<string>): Promise<MarketIssue[]> {
  const usages = z.array(nativeUse).parse(await applicationMarketCall("uninstall-preflight", appId, credentials, {}));
  const owned = new Set(products.filter(product => product.ownership === "installed").map(product => product.id));
  const issues: MarketIssue[] = [];
  for (const { productId, references } of usages) {
    if (removing && !removing.has(productId)) continue;
    const users = [
      ...references.applications.filter(use => use.applicationId !== appId)
        .map(use => ({ className: APPLICATION, primaryKey: use.applicationId, location: use.path })),
      ...references.frames.filter(use => use.id !== appId)
        .map(use => ({ className: APPLICATION, primaryKey: use.id, location: use.id })),
      ...([
        [PRODUCT_PANEL, references.panels], [PRODUCT_PROJECTION, references.projections],
        [SDK_COMPONENT, references.components], [AGENT_DEFINITION, references.agents],
      ] as const).flatMap(([className, definitions]) => definitions
        .filter(use => !owned.has(use.id)).map(use => ({ className, primaryKey: use.id, location: use.id }))),
      ...references.objectDetails.map(use => ({ className: OBJECT_TYPE, primaryKey: use.className, location: use.className })),
    ];
    for (const use of users) issues.push({
      code: "OBJECT_IN_USE", message: marketText(credentials.locale, "productInUse"),
      reference: use.location,
      entry: { className: use.className, primaryKey: use.primaryKey },
      resolution: marketText(credentials.locale, "removeReference"),
    });
  }
  return issues;
}

function definitionChanges(products: readonly { kind: string; id: string }[]) {
  return [...new Map(products.flatMap(product => product.kind === "PANEL" || product.kind === "PROJECTION"
    ? [[product.id, { kind: product.kind === "PANEL" ? "panel" as const : "projection" as const, id: product.id }] as const]
    : [])).values()];
}

export const applicationMarketOwner: MarketOwner = {
  recording: "transactional",
  dependencyTarget: applicationDependencyTarget,

  async installedPackageCandidates(marketActor, inputs) {
    return (await resolveInstalledPackageCandidates(marketActor, inputs)).candidates;
  },

  async preflight(context) {
    const actor = requireDomain(context);
    const prepared = await inspect(context);
    const packageInputs = context.package.manifest.inputs.filter(
      (input): input is MarketPackageInput => input.type === "package",
    );
    const componentInputs = context.package.manifest.inputs.some(input =>
      (input.type === "package" && marketKindOf(input.id) === "component-package")
      || (input.type === "site" && ["COMPONENT", "COMPONENT_PACKAGE"].includes(input.inputType)));
    const components = componentInputs ? await readAuthorComponentCatalogue(actor, context.actor.credentials) : new Map();
    const componentPackages = new Set([...components.values()].flatMap(entry => entry.packageName ? [entry.packageName] : []));
    const { candidates: packageCandidates, inventory } = await resolveInstalledPackageCandidates(
      context.actor,
      packageInputs,
      { components },
    );
    const candidates = new Map<string, readonly MarketOwnerInputCandidate[]>(packageCandidates);
    for (const input of context.package.manifest.inputs) {
      if (input.type !== "site") continue;
      const options = input.inputType === "COMPONENT" ? [...components].map(([id, entry]) => ({ id, label: entry.label }))
        : input.inputType === "COMPONENT_PACKAGE" ? [...componentPackages].map(id => ({ id, label: parseComponentPackageRef(id).name }))
        : await nativeChoices(input, context, actor);
      candidates.set(input.key, options.map(({ id, label, ...availability }) => {
        const deployment = input.inputType === "COMPONENT_PACKAGE" && parseComponentPackageRef(id).scope === "platform" ||
          input.inputType === "COMPONENT" && parseComponentReference(id).source === "platform-package";
        return { label, ...availability, target: { id, scope: deployment ? { kind: "deployment" } : context.actor.scope } };
      }));
    }
    const issues: MarketIssue[] = [];
    if (context.previous) {
      const panelIds = new Set(prepared.source.panels.map(panel => panel.id));
      const projectionIds = new Set(prepared.source.projections.map(projection => projection.id));
      const removed = new Set(context.previous.products.filter(product => product.ownership === "installed" &&
        (product.kind === "PANEL" ? !panelIds.has(product.sourceId!) :
          product.kind === "PROJECTION" && !projectionIds.has(product.sourceId!))).map(product => product.id));
      if (removed.size) issues.push(...await useIssues(context.actor.credentials,
        installedApplicationId(context.previous.products)!, context.previous.products, removed));
    }
    const preparedInstall: PreparedApplicationInstall = {
      pack: prepared,
      installations: new Map(inventory.map(record => [record.instanceId, record])),
    };
    return { prepared: preparedInstall, candidates, issues, impacts: [] };
  },

  async installOrReplace(command) {
    const actor = requireDomain(command);
    const { credentials } = command.actor;
    const { pack, installations } = command.prepared as PreparedApplicationInstall;
    const deps = new Map(command.dependencies);
    for (const input of command.package.manifest.inputs) {
      if (input.type !== "package" || deps.has(input.key)) continue;
      const installationId = command.installation.inputs[input.key]?.installationId;
      const installed = installationId ? installations.get(installationId) : undefined;
      if (installed) deps.set(input.key, installed);
    }
    const files = bindApplicationInputs(pack, command.package.manifest.inputs, command.installation.inputs, deps);
    const source = parseApplicationSource(files, credentials.locale);
    if (source.kind !== "panel-app") throw new HttpError(400, "Missing application source", "MARKET_PACKAGE_INVALID");
    const appId = command.previous ? installedApplicationId(command.previous.products)! : `app-${randomUUID()}`;
    const previousVersion = command.previous?.version;
    const { entry, panelUses, framePanelId, delivery } = source.application;
    const relocation = relocateApplicationSourceRequestSchema.parse({
      entry, panelUses, framePanelId, delivery, ownedPanelIds: source.panels.map(panel => panel.id),
      ownedProjectionIds: source.projections.map(projection => projection.id),
    });
    const plan = relocateApplicationSourceResultSchema.parse(await applicationMarketCall(
      "relocate", appId, credentials, { source: relocation, previousVersion }));
    const relocated = parseApplicationSource(applyPackageRelocation(source, appId, plan), credentials.locale) as PackageSource;
    const selection = command.choices.publicationAccess;
    const registration = registrationOf(relocated, selection !== undefined && selection.kind !== "self");
    await verifyApplicationComponentDependencies(actor, credentials, relocated);

    const record = await transaction(async client => {
      await lockProducts(client, actor);
      const panels = new Map(relocated.panels.map(row => [row.id, row.input]));
      const projections = new Map(relocated.projections.map(row => [row.id, row.input]));
      const proposed = { panels, projections };
      const owned: OwnedResourceRef[] = [
        ...[...panels.keys()].map(resourceId => ({ kind: "panel" as const, resourceId })),
        ...[...projections.keys()].map(resourceId => ({ kind: "projection" as const, resourceId })),
      ];
      const owners = await appBuilderProjectStore.claimUnclaimedResources(actor.domainId, appId, owned, client);
      assertNoForeignResourceOwnership(appId, owners.panels, owners.projections, credentials.locale);
      const removed = (command.previous?.products ?? []).filter(product => product.ownership === "installed" &&
        (product.kind === "PANEL" ? !panels.has(product.id) : product.kind === "PROJECTION" && !projections.has(product.id)));
      await appBuilderProjectStore.removeOwnedResources(actor.domainId, appId, removed.map(product => product.id), client);
      for (const [id, input] of projections) {
        await validateProjectionForSave(client, actor, credentials, id, input);
        await validateCurrentProductReferences(actor, credentials, "projection", id, input, client, proposed);
      }
      for (const [id, input] of panels) {
        await validateCurrentProductReferences(actor, credentials, "panel", id, input, client, proposed);
      }
      const references = z.object({ references: applicationPanelReferencesRequestSchema }).parse(await applicationMarketCall(
        "prepare", appId, credentials, { registration, previousVersion })).references;
      await applicationAssetsStore.replaceAll(actor.domainId, appId, relocated.assets, client);
      await validateApplicationPanelReferences({ ...references, registrant: credentials }, credentials.locale, client, proposed);
      const [existingPanels, existingProjections] = await Promise.all([
        findCurrentProducts(actor.domainId, "panel", [...panels.keys()]),
        findCurrentProducts(actor.domainId, "projection", [...projections.keys()]),
      ]);
      const definitions: Array<{ sourceId: string; product: ProductStorageBatchUpsertItem }> = [];
      for (const [sourceId, id] of Object.entries(plan.panelIdMap)) {
        const input = panels.get(id)!;
        definitions.push({ sourceId, product: { id, kind: "PANEL", ownerId: actor.userId, status: "ACTIVE",
          name: input.name ?? "", expectedRevision: existingPanels.get(id)?.revision ?? 0,
          definition: { ...input }, references: extractPanelReferenceEdges(input), enforceUserAuthorization: true } });
      }
      for (const [sourceId, id] of Object.entries(plan.projectionIdMap)) {
        const input = projections.get(id)!;
        definitions.push({ sourceId, product: { id, kind: "PROJECTION", ownerId: actor.userId, status: "ACTIVE",
          name: input.name ?? "", expectedRevision: existingProjections.get(id)?.revision ?? 0,
          definition: { ...input }, references: extractProjectionReferenceEdges(input), enforceUserAuthorization: true } });
      }
      const { scope: _scope, ...artifact } = command.installation;
      return fromJavaMarketInstallation(javaMarketInstallationSchema.parse(await applicationMarketCall(
        "publish", appId, credentials, { artifact, registration, references, definitions, publicationAccess: selection, previousVersion },
      )));
    });

    await publishCurrentProductChanges(actor.domainId, definitionChanges([
      ...(command.previous?.products ?? []), ...record.products,
    ]));
    return { products: record.products, grants: record.grants, restartRequired: false };
  },

  async preflightUninstall({ actor, installation }) {
    return { issues: await useIssues(actor.credentials, installedApplicationId(installation.products)!, installation.products),
      impacts: [] };
  },

  async uninstall({ actor, installation }) {
    const appId = installedApplicationId(installation.products)!;
    await applicationMarketCall("uninstall", appId, actor.credentials, {});
    const owner = requireDomain({ actor });
    await deleteBuilderRecords(owner.domainId, appId);
    await publishCurrentProductChanges(owner.domainId, definitionChanges(installation.products));
    return { restartRequired: false };
  },
};
