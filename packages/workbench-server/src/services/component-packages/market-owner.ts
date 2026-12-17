import { rm } from "node:fs/promises";
import { z } from "zod";
import {
  COMPONENT_PACKAGE_INCOMPATIBLE, domainPackageReleaseSchema,
  type ComponentPackageResponse, type DomainPackageRelease,
} from "@ontomato/contracts/component-packages";
import {
  componentPackageRef, packageComponentId, parseComponentPackageRef, type ComponentPackageScope,
} from "@ontomato/contracts/component-reference";
import { domainPackageSummarySchema } from "@ontomato/contracts/domain-component-packages";
import {
  JAVA_COMPONENT_PACKAGE_PATHS, JAVA_PLATFORM_COMPONENT_PACKAGE_PATHS,
} from "@ontomato/contracts/java-component-packages";
import type { MarketInputTarget, MarketInstallation, MarketIssue } from "@ontomato/contracts/market";
import {
  AGENT_DEFINITION, APPLICATION, OBJECT_TYPE, PRODUCT_PANEL, PRODUCT_PROJECTION, SDK_COMPONENT,
} from "@ontomato/contracts/platform-object-types";
import { postStorage, readStoredProductUsedBy } from "../../infrastructure/product-storage-client";
import { HttpError } from "../../utils/errors";
import {
  fromJavaMarketInstallation, javaMarketInstallations, javaMarketInstallationSchema,
} from "../market/installation-store";
import type { MarketManifest, MarketPackage } from "../market/manifest";
import type { MarketActor, MarketOwner } from "../market/owners";
import { marketText } from "../market/text";
import { prepareDomainPackage, retainReferenceDetails } from "./domain";
import { inspectComponentPackage } from "./release";
import {
  changeInstalledPackage, componentPackageArtifactDirectory, ensureReleaseAssets, mapPlatformPackageError,
  packageRoot, readComponentPackage, stageReleaseAssets, toPackageResponse,
  type CheckComponentPackageUpgrade, type ComponentPackageUpgradeChange,
} from "./store";
import { checkComponentPackageUpgrade } from "./upgrade";

const javaPlatformMarketSaveResultSchema = z.object({
  release: domainPackageReleaseSchema,
  installation: javaMarketInstallationSchema,
}).strict();

const javaDomainMarketSaveResultSchema = z.object({
  summary: domainPackageSummarySchema,
  installation: javaMarketInstallationSchema,
}).strict();

export interface PreparedComponentPackageInstall {
  release: ComponentPackageResponse;
  files: ReadonlyMap<string, Uint8Array>;
  memberFiles: Readonly<Record<string, string[]>>;
  current: DomainPackageRelease | null;
  upgradeChanges: readonly ComponentPackageUpgradeChange[];
}

export function validateComponentPackageManifest(
  release: { name: string; version: string; components: readonly { componentId: string }[] },
  manifest: Pick<MarketManifest, "version" | "provides" | "inputs">,
): void {
  if (manifest.version !== release.version) {
    throw new HttpError(
      400,
      `Component package version '${release.version}' does not match market version '${manifest.version}'`,
      "MARKET_PACKAGE_INVALID",
    );
  }
  if (manifest.inputs.length > 0) {
    throw new HttpError(400, "Component packages cannot declare market inputs", "MARKET_PACKAGE_INVALID");
  }
  const declared = new Set(release.components.map(component => component.componentId));
  const seen = new Set<string>();
  for (const member of manifest.provides) {
    if (seen.has(member)) {
      throw new HttpError(400, `Duplicate provided component member: ${member}`, "MARKET_PACKAGE_INVALID");
    }
    if (!declared.has(member)) {
      throw new HttpError(400, `Provided component member does not exist in package: ${member}`, "MARKET_PACKAGE_INVALID");
    }
    seen.add(member);
  }
}

export async function inspectMarketComponentPackage(pack: MarketPackage) {
  const entries = [...pack.files].map(([filePath, bytes]) => ({ path: filePath, bytes: new Uint8Array(bytes) }));
  if (!entries.length) {
    throw new HttpError(400, "Component package payload is empty", "COMPONENT_PACKAGE_INVALID");
  }
  const [first, ...rest] = entries;
  const inspected = await inspectComponentPackage({ mode: "inspect", files: [first, ...rest] });
  validateComponentPackageManifest(inspected.release, pack.manifest);
  return inspected;
}

export function installedComponentPackageName(installation: Pick<MarketInstallation, "products">): string | undefined {
  const root = installation.products.find(product =>
    product.ownership === "installed" &&
    (product.kind === "PLATFORM_COMPONENT_PACKAGE" || product.kind === "DOMAIN_COMPONENT_PACKAGE"
      || product.kind === "COMPONENT_PACKAGE"));
  if (!root) return undefined;
  return root.sourceId ?? parseComponentPackageRef(root.id).name;
}

export function componentPackageDependencyTarget(installation: MarketInstallation): MarketInputTarget {
  const root = installation.products.find(product =>
    product.ownership === "installed" &&
    (product.kind === "PLATFORM_COMPONENT_PACKAGE" || product.kind === "DOMAIN_COMPONENT_PACKAGE"
      || product.kind === "COMPONENT_PACKAGE"));
  return {
    id: root?.id ?? installation.id,
    scope: installation.scope,
    installationId: installation.instanceId,
  };
}

function packageScopeOf(actor: MarketActor): ComponentPackageScope {
  return actor.scope.kind === "deployment" ? "platform" : "domain";
}

function upgradeCallerOf(actor: MarketActor): Parameters<CheckComponentPackageUpgrade>[2] {
  return actor.scope.kind === "deployment"
    ? { userId: actor.userId, userName: actor.userId, roles: [], credentials: actor.credentials, diagnosticsScope: "deployment" }
    : {
        userId: actor.userId,
        userName: actor.userId,
        roles: [],
        domainId: actor.scope.domainId,
        credentials: actor.credentials,
        diagnosticsScope: "domain",
      };
}

function domainActorOf(actor: MarketActor & { scope: { kind: "domain"; domainId: string } }) {
  return {
    userId: actor.userId,
    userName: actor.userId,
    roles: [] as string[],
    domainId: actor.scope.domainId,
    credentials: actor.credentials,
    diagnosticsScope: "domain" as const,
  };
}

function formatScopedRef(id: string, domainId: string | null, deployment: boolean): string {
  return deployment && domainId ? `${domainId}/${id}` : id;
}

function appendUniqueIssue(issues: MarketIssue[], seen: Set<string>, issue: MarketIssue): void {
  const key = JSON.stringify([
    issue.code,
    issue.entry?.className ?? "",
    issue.entry?.primaryKey ?? "",
    issue.reference ?? "",
    issue.message,
  ]);
  if (seen.has(key)) return;
  seen.add(key);
  issues.push(issue);
}

function issuesFromUpgradeChanges(
  changes: readonly ComponentPackageUpgradeChange[],
  code: string,
  locale: string | undefined,
  deployment: boolean,
): MarketIssue[] {
  const issues: MarketIssue[] = [];
  const seen = new Set<string>();
  const resolution = marketText(locale, "removeComponentReference");
  for (const change of changes) {
    const message = marketText(locale, "componentInUse", { component: change.component });
    let addedSpecific = false;
    for (const projection of change.projections) {
      addedSpecific = true;
      appendUniqueIssue(issues, seen, {
        code,
        message,
        reference: formatScopedRef(projection.id, projection.domainId, deployment),
        entry: { className: PRODUCT_PROJECTION, primaryKey: projection.id },
        resolution,
      });
    }
    for (const panel of change.panels) {
      addedSpecific = true;
      appendUniqueIssue(issues, seen, {
        code,
        message,
        reference: formatScopedRef(panel.id, panel.domainId, deployment),
        entry: { className: PRODUCT_PANEL, primaryKey: panel.id },
        resolution,
      });
    }
    const hidden = (change.hiddenPanelCount ?? 0) + (change.hiddenProjectionCount ?? 0);
    if (hidden > 0) {
      addedSpecific = true;
      appendUniqueIssue(issues, seen, {
        code,
        message: marketText(locale, "hiddenReferences", { count: String(hidden) }),
        reference: change.component,
        resolution,
      });
    }
    if (!addedSpecific) {
      appendUniqueIssue(issues, seen, {
        code,
        message,
        reference: `${change.component} (${change.field})`,
        resolution,
      });
    }
  }
  return issues;
}

async function issuesFromStoredComponentUsage(
  actor: MarketActor,
  componentIds: readonly string[],
  code: string,
): Promise<MarketIssue[]> {
  if (!componentIds.length) return [];
  const deployment = actor.scope.kind === "deployment";
  const domainId = actor.scope.kind === "domain" ? actor.scope.domainId : null;
  const locale = actor.credentials.locale;
  const resolution = marketText(locale, "removeComponentReference");
  const issues: MarketIssue[] = [];
  const seen = new Set<string>();
  for (const componentId of componentIds) {
    const usedBy = await readStoredProductUsedBy({
      domainId,
      targetKind: "COMPONENT",
      targetId: componentId,
      allDomains: deployment,
      filterByViewer: !deployment,
    }, actor.credentials);
    const message = marketText(locale, "componentInUse", { component: componentId });
    for (const app of usedBy.applications) {
      appendUniqueIssue(issues, seen, {
        code,
        message,
        reference: app.path || app.applicationId,
        entry: { className: APPLICATION, primaryKey: app.applicationId },
        resolution,
      });
    }
    for (const frame of usedBy.frames) {
      appendUniqueIssue(issues, seen, {
        code,
        message,
        reference: frame.id,
        entry: { className: APPLICATION, primaryKey: frame.id },
        resolution,
      });
    }
    for (const panel of usedBy.panels) {
      appendUniqueIssue(issues, seen, {
        code,
        message,
        reference: formatScopedRef(panel.name || panel.id, panel.domainId, deployment),
        entry: { className: PRODUCT_PANEL, primaryKey: panel.id },
        resolution,
      });
    }
    for (const projection of usedBy.projections) {
      appendUniqueIssue(issues, seen, {
        code,
        message,
        reference: formatScopedRef(projection.name || projection.id, projection.domainId, deployment),
        entry: { className: PRODUCT_PROJECTION, primaryKey: projection.id },
        resolution,
      });
    }
    for (const detail of usedBy.objectDetails) {
      appendUniqueIssue(issues, seen, {
        code,
        message,
        reference: formatScopedRef(detail.className, detail.domainId, deployment),
        entry: { className: OBJECT_TYPE, primaryKey: detail.className },
        resolution,
      });
    }
    for (const comp of usedBy.components) {
      appendUniqueIssue(issues, seen, {
        code,
        message,
        reference: formatScopedRef(comp.name || comp.id, comp.domainId, deployment),
        entry: { className: SDK_COMPONENT, primaryKey: comp.id },
        resolution,
      });
    }
    for (const agent of usedBy.agents) {
      appendUniqueIssue(issues, seen, {
        code,
        message,
        reference: formatScopedRef(agent.name || agent.id, agent.domainId, deployment),
        entry: { className: AGENT_DEFINITION, primaryKey: agent.id },
        resolution,
      });
    }
    const hidden = usedBy.hiddenCounts.panels + usedBy.hiddenCounts.projections
      + usedBy.hiddenCounts.components + usedBy.hiddenCounts.agents;
    if (hidden > 0) {
      appendUniqueIssue(issues, seen, {
        code,
        message: marketText(locale, "hiddenReferences", { count: String(hidden) }),
        reference: componentId,
        resolution,
      });
    }
  }
  return issues;
}

function mergeIssues(...groups: readonly (readonly MarketIssue[])[]): MarketIssue[] {
  const merged: MarketIssue[] = [];
  const seen = new Set<string>();
  for (const group of groups) {
    for (const issue of group) {
      appendUniqueIssue(merged, seen, issue);
    }
  }
  return merged;
}

export function createComponentPackageMarketOwner(
  checkUpgrade: CheckComponentPackageUpgrade = checkComponentPackageUpgrade,
): MarketOwner {
  return {
    recording: "transactional",
    dependencyTarget: componentPackageDependencyTarget,

    async preflight(context) {
      const { actor, package: pack, previous, choices } = context;
      const locale = actor.credentials.locale;
      const { release, files, memberFiles } = await inspectMarketComponentPackage(pack);
      const { artifactRoot: _artifactRoot, ...candidate } = release;
      const deployment = actor.scope.kind === "deployment";
      const pkgScope = packageScopeOf(actor);
      const expectedProductKind = deployment ? "PLATFORM_COMPONENT_PACKAGE" : "DOMAIN_COMPONENT_PACKAGE";
      const expectedProductId = deployment ? release.name : componentPackageRef("domain", release.name);

      const current = actor.scope.kind === "deployment"
        ? await readComponentPackage(release.name)
        : await prepareDomainPackage(
          domainActorOf({ ...actor, scope: actor.scope }),
          release.name,
          "install",
          choices.publicationAccess,
        );

      const issues: MarketIssue[] = [];
      const impacts: MarketIssue[] = [];
      const scoped = (await javaMarketInstallations.list(actor.credentials)).installations;

      if (previous) {
        const previousName = installedComponentPackageName(previous);
        if (previousName && previousName !== release.name) {
          issues.push({
            code: "MARKET_UPGRADE_MISMATCH",
            message: marketText(locale, "upgradeMismatch"),
            reference: release.name,
          });
        }
      }

      const slotOwner = scoped.find(item =>
        item.products.some(product =>
          (product.kind === expectedProductKind || product.kind === "COMPONENT_PACKAGE")
          && product.id === expectedProductId));

      if (slotOwner && slotOwner.id !== pack.manifest.id) {
        issues.push({
          code: "MARKET_SLOT_CONFLICT",
          message: marketText(locale, "slotConflict", { slot: release.name, owner: slotOwner.id }),
          reference: release.name,
        });
      } else if (!slotOwner && current) {
        impacts.push({
          code: "MARKET_LOCAL_REPLACE",
          message: marketText(locale, "localReplaceImpact", {
            kind: marketText(locale, "kindComponentPackage"),
            name: release.name,
          }),
          reference: release.name,
        });
      }

      let upgradeChanges: readonly ComponentPackageUpgradeChange[] = [];
      if (current && current.digest !== release.digest) {
        upgradeChanges = await checkUpgrade(current, candidate, upgradeCallerOf(actor));
        const nextIds = new Set(candidate.components.map(component => packageComponentId(pkgScope, component.componentId)));
        const removedIds = current.components
          .map(component => packageComponentId(pkgScope, component.componentId))
          .filter(componentId => !nextIds.has(componentId));
        const storedIssues = removedIds.length
          ? await issuesFromStoredComponentUsage(actor, removedIds, COMPONENT_PACKAGE_INCOMPATIBLE)
          : [];
        issues.push(...mergeIssues(
          issuesFromUpgradeChanges(upgradeChanges, COMPONENT_PACKAGE_INCOMPATIBLE, locale, deployment),
          storedIssues,
        ));
      }

      const prepared: PreparedComponentPackageInstall = {
        release, files, memberFiles, current, upgradeChanges,
      };
      return { prepared, candidates: new Map(), issues, impacts };
    },

    async installOrReplace(command) {
      const { release, files, memberFiles, current } = command.prepared as PreparedComponentPackageInstall;
      const { scope: _scope, ...artifact } = command.installation;
      const { artifactRoot: _artifactRoot, ...storedRelease } = release;

      if (command.actor.scope.kind === "deployment") {
        const record = await changeInstalledPackage(release.name, async () => {
          const sameDigest = current?.digest === release.digest;
          let createdAssets = false;
          if (sameDigest) {
            await ensureReleaseAssets(release, files);
          } else {
            createdAssets = await stageReleaseAssets(release, files);
          }
          try {
            const raw = await postStorage(
              "platform-package-market-save",
              JAVA_PLATFORM_COMPONENT_PACKAGE_PATHS.marketSave,
              { expectedDigest: current?.digest ?? null, release: storedRelease, artifact },
              command.actor.credentials,
            ).catch(mapPlatformPackageError);
            const saved = javaPlatformMarketSaveResultSchema.parse(raw);
            toPackageResponse(saved.release);
            return fromJavaMarketInstallation(saved.installation);
          } catch (error) {
            if (createdAssets && error instanceof HttpError && error.status >= 400 && error.status < 500) {
              await rm(componentPackageArtifactDirectory(release.name, release.digest), { recursive: true, force: true });
            }
            throw error;
          }
        });
        return { products: record.products, grants: record.grants, restartRequired: false };
      }

      const domainId = command.actor.scope.domainId;
      const metadata = {
        domainId,
        expectedDigest: current?.digest ?? null,
        release: storedRelease,
        memberFiles: Object.fromEntries(
          Object.entries(memberFiles).map(([id, paths]) => [packageComponentId("domain", id), paths]),
        ),
        publicationAccess: command.choices.publicationAccess,
        artifact,
      };
      const form = new FormData();
      form.set("metadata", new Blob([JSON.stringify(metadata)], { type: "application/json" }), "metadata.json");
      for (const [filePath, bytes] of files) {
        form.append("files", new Blob([Buffer.from(bytes)]), filePath);
      }
      const raw = await postStorage(
        "package-market-save",
        JAVA_COMPONENT_PACKAGE_PATHS.marketSave,
        form,
        command.actor.credentials,
      ).catch(retainReferenceDetails);
      const saved = javaDomainMarketSaveResultSchema.parse(raw);
      const record = fromJavaMarketInstallation(saved.installation);
      return { products: record.products, grants: record.grants, restartRequired: false };
    },

    async preflightUninstall({ actor, installation }) {
      const name = installedComponentPackageName(installation);
      if (!name) {
        throw new HttpError(409, "Installation does not own a component package", "MARKET_UPGRADE_MISMATCH");
      }
      const deployment = actor.scope.kind === "deployment";
      const pkgScope = packageScopeOf(actor);
      const current = actor.scope.kind === "deployment"
        ? await readComponentPackage(name)
        : await prepareDomainPackage(
          domainActorOf({ ...actor, scope: actor.scope }),
          name,
          "delete",
        );
      if (!current) {
        throw new HttpError(404, "Component package is not installed", "COMPONENT_PACKAGE_NOT_FOUND");
      }
      const changes = await checkUpgrade(current, null, upgradeCallerOf(actor));
      const memberIds = current.components.map(component => packageComponentId(pkgScope, component.componentId));
      const storedIssues = await issuesFromStoredComponentUsage(actor, memberIds, "OBJECT_IN_USE");
      const issues = mergeIssues(
        issuesFromUpgradeChanges(changes, "OBJECT_IN_USE", actor.credentials.locale, deployment),
        storedIssues,
      );
      return { issues, impacts: [] };
    },

    async uninstall({ actor, installation }) {
      const name = installedComponentPackageName(installation);
      if (!name) {
        throw new HttpError(409, "Installation does not own a component package", "MARKET_UPGRADE_MISMATCH");
      }
      if (actor.scope.kind === "deployment") {
        await changeInstalledPackage(name, async () => {
          const previous = await readComponentPackage(name);
          if (!previous) {
            throw new HttpError(404, "Component package is not installed", "COMPONENT_PACKAGE_NOT_FOUND");
          }
          await postStorage(
            "platform-package-market-delete",
            JAVA_PLATFORM_COMPONENT_PACKAGE_PATHS.marketDelete,
            { instanceId: installation.instanceId, name, expectedDigest: previous.digest },
            actor.credentials,
          ).catch(mapPlatformPackageError);
          await rm(packageRoot(name), { recursive: true, force: true });
        });
        return { restartRequired: false };
      }

      const domainActor = domainActorOf({ ...actor, scope: actor.scope });
      const current = await prepareDomainPackage(domainActor, name, "delete");
      if (!current) {
        throw new HttpError(404, "Component package is not installed", "COMPONENT_PACKAGE_NOT_FOUND");
      }
      await postStorage(
        "package-market-delete",
        JAVA_COMPONENT_PACKAGE_PATHS.marketDelete,
        {
          domainId: actor.scope.domainId,
          instanceId: installation.instanceId,
          name,
          expectedDigest: current.digest,
        },
        actor.credentials,
      ).catch(retainReferenceDetails);
      return { restartRequired: false };
    },
  };
}

export const componentPackageMarketOwner = createComponentPackageMarketOwner();
