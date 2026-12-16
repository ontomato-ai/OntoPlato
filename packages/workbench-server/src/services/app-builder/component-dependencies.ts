import type { ComponentDeclaration } from "@ontomato/contracts/component-declaration";
import {
  componentPackageRefSchema,
  isDomainOwnedComponent,
  parseComponentPackageRef,
  parseComponentReference,
} from "@ontomato/contracts/component-reference";
import { createPlatformErrorBody } from "@ontomato/contracts/error-body";
import type { ProductPanelInput, ProductProjectionInput } from "@ontomato/contracts/product-panels";
import type { WorkspaceFile } from "@ontomato/contracts/workspaces";
import { tForLocale } from "../../i18n";
import { listStoredProducts } from "../../infrastructure/product-storage-client";
import type { AssistantCredentials } from "../../platform/agent-runtime/runtime";
import { HttpError } from "../../utils/errors";
import type { AssistantOwner } from "../assistant/store";
import { findDomainComponent } from "../domain-components/store";
import {
  readAuthorComponentCatalogue,
  readReleasedAuthorComponents,
} from "../product-panels/component-catalogue";
import {
  checkDirectSlotComponentCompatibility,
  checkProjectionComponentCompatibility,
  type ComponentWiringIssue,
} from "../product-panels/component-wiring";
import {
  findUnconfirmedImportReferences,
  type ComponentDependencySource,
  type PackageSource,
} from "./application-package";
import { APPLICATION_SOURCE_FILE, PANELS_SOURCE_DIR, PROJECTIONS_SOURCE_DIR } from "./source-codec";

export {
  checkDirectSlotComponentCompatibility,
  checkProjectionComponentCompatibility,
  type ComponentWiringIssue,
};

export interface AvailableComponentCandidate {
  componentId: string;
  source: ComponentDependencySource;
  label: string;
  packageRef?: string;
  group?: string;
  declaration: ComponentDeclaration;
}

export type ComponentAvailability =
  | { status: "available"; source: ComponentDependencySource; label: string; declaration: ComponentDeclaration; packageRef?: string }
  | { status: "missing"; source: ComponentDependencySource }
  | { status: "forbidden"; source: ComponentDependencySource };

export type PackageAvailability =
  | { status: "available"; source: "platform-package" | "domain-package" }
  | { status: "missing"; source: "platform-package" | "domain-package" }
  | { status: "forbidden"; source: "platform-package" | "domain-package" };

export interface OperatorComponentContext {
  resolveComponent(componentId: string): Promise<ComponentAvailability>;
  resolvePackage(packageRef: string): Promise<PackageAvailability>;
  listAvailableComponents(): Promise<AvailableComponentCandidate[]>;
}

function localizedDependencyRefusal(
  status: number,
  locale: string | undefined,
  code: string,
  key: string,
  params: Record<string, string | number>,
  detail?: string,
): never {
  const message = tForLocale(locale, `panels.appBuilder.${key}`, params);
  throw new HttpError(status, message, code, params, {
    localized: true,
    params,
    ...(detail ? { technicalDetail: detail } : {}),
    problem: createPlatformErrorBody({
      code,
      message,
      params,
      ...(detail ? { detail } : {}),
    }),
  });
}

function sourceLabel(locale: string | undefined, source: ComponentDependencySource): string {
  return tForLocale(locale, `panels.appBuilder.componentSource.${source}`);
}

/** Rejects any unconfirmed imported domain reference left in workspace source files (cannot be bypassed by deleting IMPORT.md). */
export function assertNoUnconfirmedImportReferences(files: readonly WorkspaceFile[], locale?: string): void {
  const unconfirmed = findUnconfirmedImportReferences(files);
  if (!unconfirmed.length) return;
  const first = unconfirmed[0]!;
  const detail = unconfirmed.map(item => `${item.location}: ${item.raw}`).join("; ");
  localizedDependencyRefusal(
    409,
    locale,
    "COMPONENT_DEPENDENCY_UNCONFIRMED",
    "componentDependencyUnconfirmed",
    {
      location: first.location,
      componentId: first.originalId,
      source: sourceLabel(locale, first.source),
      count: unconfirmed.length,
    },
    detail,
  );
}

/**
 * Creates a request-scoped component resolver backed by the unified authorized component catalogue.
 * Checks existence only for entries absent from the operator's catalogue to distinguish missing vs. forbidden,
 * and never falls back from domain packages to platform packages.
 */
export async function createOperatorComponentContext(
  owner: AssistantOwner,
  credentials: AssistantCredentials,
): Promise<OperatorComponentContext> {
  const catalogue = await readAuthorComponentCatalogue(owner, credentials);

  let releasedPromise: ReturnType<typeof readReleasedAuthorComponents> | undefined;
  const loadReleased = () => (releasedPromise ??= readReleasedAuthorComponents());

  let domainComponentIdsPromise: Promise<string[]> | undefined;
  const loadDomainComponentIds = () => {
    domainComponentIdsPromise ??= listStoredProducts({
      domainId: owner.domainId,
      allDomains: false,
      kind: "COMPONENT",
      includeDefinition: false,
    }).then(response => response.items.map(item => item.id));
    return domainComponentIdsPromise;
  };

  const domainExistenceCache = new Map<string, boolean>();
  async function domainComponentExists(componentId: string): Promise<boolean> {
    if (!domainExistenceCache.has(componentId)) {
      const row = await findDomainComponent(owner.domainId, componentId);
      domainExistenceCache.set(componentId, row !== undefined);
    }
    return domainExistenceCache.get(componentId)!;
  }

  return {
    async resolveComponent(componentId: string): Promise<ComponentAvailability> {
      const ref = parseComponentReference(componentId);
      const entry = catalogue.get(componentId);
      if (entry) {
        return {
          status: "available",
          source: ref.source,
          label: entry.label,
          declaration: entry.declaration,
          ...("packageRef" in ref ? { packageRef: ref.packageRef } : {}),
        };
      }
      if (!isDomainOwnedComponent(componentId)) {
        const released = await loadReleased();
        return { status: released.has(componentId) ? "forbidden" : "missing", source: ref.source };
      }
      const exists = await domainComponentExists(componentId);
      return { status: exists ? "forbidden" : "missing", source: ref.source };
    },

    async resolvePackage(packageRef: string): Promise<PackageAvailability> {
      const parsed = parseComponentPackageRef(packageRef);
      const source = parsed.scope === "domain" ? "domain-package" : "platform-package";
      for (const componentId of catalogue.keys()) {
        const ref = parseComponentReference(componentId);
        if (ref.source === source && ref.packageName === parsed.name) {
          return { status: "available", source };
        }
      }
      if (parsed.scope === "platform") {
        const released = await loadReleased();
        for (const componentId of released.keys()) {
          const ref = parseComponentReference(componentId);
          if (ref.source === "platform-package" && ref.packageName === parsed.name) {
            return { status: "forbidden", source };
          }
        }
        return { status: "missing", source };
      }
      const ids = await loadDomainComponentIds();
      const exists = ids.some(componentId => {
        const ref = parseComponentReference(componentId);
        return ref.source === "domain-package" && ref.packageName === parsed.name;
      });
      return { status: exists ? "forbidden" : "missing", source };
    },

    async listAvailableComponents(): Promise<AvailableComponentCandidate[]> {
      const candidates: AvailableComponentCandidate[] = [];
      for (const [componentId, entry] of catalogue) {
        const ref = parseComponentReference(componentId);
        candidates.push({
          componentId,
          source: ref.source,
          label: entry.label,
          ...("packageRef" in ref ? { packageRef: ref.packageRef } : {}),
          group: entry.declaration.group,
          declaration: entry.declaration,
        });
      }
      return candidates.sort((a, b) => a.componentId.localeCompare(b.componentId));
    },
  };
}

export interface VerifyComponentDependenciesInput {
  application: PackageSource["application"];
  panels: readonly { id: string; input: ProductPanelInput }[];
  projections: readonly { id: string; input: ProductProjectionInput }[];
  rawFiles?: readonly WorkspaceFile[];
}

/**
 * Server-side re-verification used by both preview and publication:
 * verifies every referenced component and declared package for the current operator:
 * 1. Unconfirmed imported domain references (cannot be bypassed by deleting IMPORT.md)
 * 2. Presence in the exact declared source (never falls back from domain package to platform package)
 * 3. Operator COMPONENT:USE authorization
 * 4. Projection / direct-slot wiring compatibility
 */
export async function verifyApplicationComponentDependencies(
  owner: AssistantOwner,
  credentials: AssistantCredentials,
  input: VerifyComponentDependenciesInput,
  context?: OperatorComponentContext,
): Promise<void> {
  const locale = credentials.locale;
  if (input.rawFiles) {
    assertNoUnconfirmedImportReferences(input.rawFiles, locale);
  }
  const hasPackages = (input.application.delivery?.packages?.length ?? 0) > 0;
  const hasProjections = input.projections.length > 0;
  const hasDirectComponents = input.panels.some(panel => Object.keys(panel.input.manifest.components ?? {}).length > 0);
  if (!hasPackages && !hasProjections && !hasDirectComponents) return;

  const ctx = context ?? await createOperatorComponentContext(owner, credentials);

  for (const pkgRef of input.application.delivery?.packages ?? []) {
    const parsedRef = componentPackageRefSchema.safeParse(pkgRef);
    if (!parsedRef.success) {
      localizedDependencyRefusal(
        400,
        locale,
        "COMPONENT_DEPENDENCY_INCOMPATIBLE",
        "componentDependencyIncompatible",
        {
          location: `${APPLICATION_SOURCE_FILE}#delivery.packages`,
          componentId: pkgRef,
          reason: parsedRef.error.issues[0]?.message ?? "Invalid package reference",
        },
      );
    }
    const availability = await ctx.resolvePackage(parsedRef.data);
    if (availability.status === "missing") {
      localizedDependencyRefusal(
        404,
        locale,
        "COMPONENT_PACKAGE_NOT_FOUND",
        "componentPackageMissing",
        {
          location: `${APPLICATION_SOURCE_FILE}#delivery.packages`,
          packageRef: parsedRef.data,
          source: sourceLabel(locale, availability.source),
        },
      );
    }
    if (availability.status === "forbidden") {
      localizedDependencyRefusal(
        403,
        locale,
        "OBJECT_FORBIDDEN",
        "componentDependencyForbidden",
        {
          location: `${APPLICATION_SOURCE_FILE}#delivery.packages`,
          componentId: parsedRef.data,
          source: sourceLabel(locale, availability.source),
        },
      );
    }
  }

  for (const { id, input: projection } of input.projections) {
    const location = `${PROJECTIONS_SOURCE_DIR}/${id}.json`;
    const availability = await ctx.resolveComponent(projection.componentId);
    if (availability.status === "missing") {
      localizedDependencyRefusal(
        404,
        locale,
        "COMPONENT_UNAVAILABLE",
        "componentDependencyMissing",
        {
          location,
          componentId: projection.componentId,
          source: sourceLabel(locale, availability.source),
        },
      );
    }
    if (availability.status === "forbidden") {
      localizedDependencyRefusal(
        403,
        locale,
        "OBJECT_FORBIDDEN",
        "componentDependencyForbidden",
        {
          location,
          componentId: projection.componentId,
          source: sourceLabel(locale, availability.source),
        },
      );
    }
    const issue = checkProjectionComponentCompatibility(projection, availability.declaration);
    if (issue) {
      localizedDependencyRefusal(
        400,
        locale,
        "COMPONENT_DEPENDENCY_INCOMPATIBLE",
        "componentDependencyIncompatible",
        {
          location,
          componentId: projection.componentId,
          reason: issue.detail,
        },
        issue.detail,
      );
    }
  }

  for (const { id, input: panel } of input.panels) {
    for (const [tag, componentId] of Object.entries(panel.manifest.components ?? {})) {
      const location = `${PANELS_SOURCE_DIR}/${id}/panel.json#manifest.components.${tag}`;
      const availability = await ctx.resolveComponent(componentId);
      if (availability.status === "missing") {
        localizedDependencyRefusal(
          404,
          locale,
          "COMPONENT_UNAVAILABLE",
          "componentDependencyMissing",
          {
            location,
            componentId,
            source: sourceLabel(locale, availability.source),
          },
        );
      }
      if (availability.status === "forbidden") {
        localizedDependencyRefusal(
          403,
          locale,
          "OBJECT_FORBIDDEN",
          "componentDependencyForbidden",
          {
            location,
            componentId,
            source: sourceLabel(locale, availability.source),
          },
        );
      }
      const issue = checkDirectSlotComponentCompatibility(componentId, availability.declaration);
      if (issue) {
        localizedDependencyRefusal(
          400,
          locale,
          "COMPONENT_DEPENDENCY_INCOMPATIBLE",
          "componentDependencyIncompatible",
          {
            location,
            componentId,
            reason: issue.detail,
          },
          issue.detail,
        );
      }
    }
  }
}
