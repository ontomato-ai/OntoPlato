import { createHash } from "node:crypto";
import AdmZip from "adm-zip";
import { z } from "zod";
import type { ApplicationRelocationPlan } from "@ontomato/contracts/application-catalogue";
import {
  componentPackageRefSchema,
  componentReferenceIdSchema,
  isDomainOwnedComponent,
  parseComponentPackageRef,
  parseComponentReference,
} from "@ontomato/contracts/component-reference";
import { createPlatformErrorBody } from "@ontomato/contracts/error-body";
import { workspaceFileSchema, WORKSPACE_FILE_BYTES, WORKSPACE_TOTAL_BYTES, type WorkspaceFile } from "@ontomato/contracts/workspaces";
import { extractPanelReferenceEdges, extractProjectionReferenceEdges, type ReferenceTargetKind } from "@ontomato/contracts/product-reference-edges";
import { isApplicationAssetSourcePath } from "@ontomato/contracts/application-assets";
import { tForLocale } from "../../i18n";
import { HttpError } from "../../utils/errors";
import { decodeWorkspaceFileBytes } from "../application-assets/validate";
import {
  APPLICATION_SOURCE_FILE,
  PANELS_SOURCE_DIR,
  PROJECTIONS_SOURCE_DIR,
  canonicalJsonString,
  decodeFileText,
  detectConflictMarkers,
  isManagedApplicationSourcePath,
  parseApplicationSource,
  type ParsedApplicationSource,
} from "./source-codec";

const manifestPath = "ontoplato-package.json";
export const UNCONFIRMED_IMPORT_PREFIX = "unconfirmed:";
const componentDependencySourceSchema = z.enum(["sdk", "platform-package", "domain-package", "domain-component"]);
export type ComponentDependencySource = z.infer<typeof componentDependencySourceSchema>;
export type PackageDependencyKind = ReferenceTargetKind | "COMPONENT_PACKAGE";

const fileEntry = z.object({ path: workspaceFileSchema.shape.path, sha256: z.string().regex(/^[a-f0-9]{64}$/), size: z.number().int().nonnegative() }).strict();
const dependencySchema = z.object({
  kind: z.string(),
  id: z.string(),
  source: componentDependencySourceSchema.optional(),
  locations: z.array(z.string().min(1)).min(1).optional(),
}).strict();
const packageManifest = z.object({
  format: z.literal("ontoplato-application"), version: z.literal(1),
  name: z.string().min(1).max(200),
  sdk: z.object({ version: z.string(), executionContext: z.number(), hostTransport: z.number(), messageBridge: z.number() }).strict(),
  files: z.array(fileEntry).min(1).max(2000),
  dependencies: z.array(dependencySchema),
}).strict();
export type PackageSdk = z.infer<typeof packageManifest>["sdk"];
export type PackageSource = Extract<ParsedApplicationSource, { kind: "panel-app" }>;
export interface PackageDependency {
  kind: PackageDependencyKind;
  id: string;
  source?: ComponentDependencySource;
  locations?: string[];
}
export interface UnconfirmedImportReference {
  kind: "component" | "package";
  location: string;
  raw: string;
  originalId: string;
  source: ComponentDependencySource;
}
export interface InspectedApplicationPackage { manifest: z.infer<typeof packageManifest>; files: WorkspaceFile[]; source: PackageSource; dependencies: PackageDependency[] }
const digest = (bytes: Buffer) => createHash("sha256").update(bytes).digest("hex");
const managed = (name: string) => isManagedApplicationSourcePath(name) || isApplicationAssetSourcePath(name);

export function toUnconfirmedImportRef(originalId: string): string {
  if (parseUnconfirmedImportRef(originalId, "component") || parseUnconfirmedImportRef(originalId, "package")) {
    return originalId;
  }
  return `${UNCONFIRMED_IMPORT_PREFIX}${originalId}`;
}

export function parseUnconfirmedImportRef(value: string, kind: "component" | "package"): string | null {
  if (!value.startsWith(UNCONFIRMED_IMPORT_PREFIX)) return null;
  const original = value.slice(UNCONFIRMED_IMPORT_PREFIX.length);
  if (kind === "package") {
    return componentPackageRefSchema.safeParse(original).success && parseComponentPackageRef(original).scope === "domain"
      ? original
      : null;
  }
  return componentReferenceIdSchema.safeParse(original).success && isDomainOwnedComponent(original)
    ? original
    : null;
}

export function isDomainRelativeComponentRef(componentId: string): boolean {
  return isDomainOwnedComponent(componentId);
}

export function isDomainRelativePackageRef(packageRef: string): boolean {
  return parseComponentPackageRef(packageRef).scope === "domain";
}

/** Scans managed application source files for unconfirmed imported domain references. */
export function findUnconfirmedImportReferences(files: readonly WorkspaceFile[]): UnconfirmedImportReference[] {
  const found: UnconfirmedImportReference[] = [];
  const parseJson = (file: WorkspaceFile): Record<string, unknown> | null => {
    try {
      const value = JSON.parse(decodeFileText(file));
      return value && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : null;
    } catch {
      return null;
    }
  };
  for (const file of files) {
    if (file.path === APPLICATION_SOURCE_FILE) {
      const doc = parseJson(file);
      const delivery = doc?.delivery;
      const packages = delivery && typeof delivery === "object" && !Array.isArray(delivery)
        ? (delivery as { packages?: unknown }).packages
        : undefined;
      if (Array.isArray(packages)) {
        for (const item of packages) {
          if (typeof item !== "string") continue;
          const originalId = parseUnconfirmedImportRef(item, "package");
          if (!originalId) continue;
          found.push({
            kind: "package",
            location: `${APPLICATION_SOURCE_FILE}#delivery.packages`,
            raw: item,
            originalId,
            source: "domain-package",
          });
        }
      }
      continue;
    }
    if (/^projections\/[^/]+\.json$/.test(file.path)) {
      const doc = parseJson(file);
      if (typeof doc?.componentId === "string") {
        const originalId = parseUnconfirmedImportRef(doc.componentId, "component");
        if (originalId) {
          found.push({
            kind: "component",
            location: file.path,
            raw: doc.componentId,
            originalId,
            source: parseComponentReference(originalId).source,
          });
        }
      }
      continue;
    }
    if (/^panels\/[^/]+\/panel\.json$/.test(file.path)) {
      const doc = parseJson(file);
      const manifest = doc?.manifest;
      const components = manifest && typeof manifest === "object" && !Array.isArray(manifest)
        ? (manifest as { components?: unknown }).components
        : undefined;
      if (components && typeof components === "object" && !Array.isArray(components)) {
        for (const [tag, value] of Object.entries(components)) {
          if (typeof value !== "string") continue;
          const originalId = parseUnconfirmedImportRef(value, "component");
          if (!originalId) continue;
          found.push({
            kind: "component",
            location: `${file.path}#manifest.components.${tag}`,
            raw: value,
            originalId,
            source: parseComponentReference(originalId).source,
          });
        }
      }
    }
  }
  return found.sort((a, b) => a.location.localeCompare(b.location) || a.originalId.localeCompare(b.originalId));
}

function packageRefusal(
  locale: string | undefined,
  code: string,
  key: string,
  params?: Record<string, string | number>,
  detail?: string,
): never {
  const message = tForLocale(locale, `panels.appBuilder.${key}`, params);
  throw new HttpError(400, message, code, params, {
    localized: true,
    ...(params && Object.keys(params).length > 0 ? { params } : {}),
    ...(detail ? { technicalDetail: detail } : {}),
    problem: createPlatformErrorBody({
      code,
      message,
      ...(params && Object.keys(params).length > 0 ? { params } : {}),
      ...(detail ? { detail } : {}),
    }),
  });
}

export function packageDependencies(source: PackageSource): PackageDependency[] {
  const included = new Set([...source.panels.map(row => `PANEL:${row.id}`), ...source.projections.map(row => `PROJECTION:${row.id}`)]);
  const dependencies = new Map<string, { kind: PackageDependencyKind; id: string; source?: ComponentDependencySource; locations: Set<string> }>();
  const add = (kind: PackageDependencyKind, id: string, depSource?: ComponentDependencySource, location?: string) => {
    const key = `${kind}:${id}`;
    if (included.has(key)) return;
    let entry = dependencies.get(key);
    if (!entry) {
      entry = { kind, id, ...(depSource ? { source: depSource } : {}), locations: new Set() };
      dependencies.set(key, entry);
    } else if (depSource && !entry.source) {
      entry.source = depSource;
    }
    if (location) entry.locations.add(location);
  };
  const addComponentRef = (componentId: string, location: string) => {
    const ref = parseComponentReference(componentId);
    add("COMPONENT", componentId, ref.source, location);
    if (ref.source === "platform-package" || ref.source === "domain-package") {
      add("COMPONENT_PACKAGE", ref.packageRef, ref.source, location);
    }
  };
  for (const pkgRef of source.application.delivery?.packages ?? []) {
    const parsedRef = componentPackageRefSchema.parse(pkgRef);
    const { scope } = parseComponentPackageRef(parsedRef);
    add("COMPONENT_PACKAGE", parsedRef, scope === "domain" ? "domain-package" : "platform-package", `${APPLICATION_SOURCE_FILE}#delivery.packages`);
  }
  if (source.application.framePanelId) add("PANEL", source.application.framePanelId);
  for (const use of source.application.panelUses) {
    if ("panelId" in use) add("PANEL", use.panelId);
    if (use.defaultAgent) add("AGENT", use.defaultAgent.kind === "id" ? use.defaultAgent.id : `preset:${use.defaultAgent.agentKind}`);
  }
  for (const panel of source.panels) {
    for (const [tag, componentId] of Object.entries(panel.input.manifest.components ?? {})) {
      addComponentRef(componentId, `${PANELS_SOURCE_DIR}/${panel.id}/panel.json#manifest.components.${tag}`);
    }
    for (const edge of extractPanelReferenceEdges(panel.input)) {
      if (edge.targetKind === "COMPONENT") continue;
      add(edge.targetKind, edge.targetId);
    }
  }
  for (const projection of source.projections) {
    addComponentRef(projection.input.componentId, `${PROJECTIONS_SOURCE_DIR}/${projection.id}.json`);
    for (const edge of extractProjectionReferenceEdges(projection.input)) {
      if (edge.targetKind === "COMPONENT") continue;
      add(edge.targetKind, edge.targetId);
    }
  }
  for (const id of source.application.delivery?.panels ?? []) add("PANEL", id);
  for (const id of source.application.delivery?.projections ?? []) add("PROJECTION", id);
  for (const id of source.application.delivery?.agents ?? []) add("AGENT", id);
  for (const skill of source.application.delivery?.skills ?? []) add("SKILL", typeof skill === "string" ? skill : JSON.stringify(skill));
  return [...dependencies.values()]
    .map(({ kind, id, source: depSource, locations }): PackageDependency => ({
      kind,
      id,
      ...(depSource ? { source: depSource } : {}),
      ...(locations.size > 0 ? { locations: [...locations].sort() } : {}),
    }))
    .sort((a, b) => `${a.kind}:${a.id}`.localeCompare(`${b.kind}:${b.id}`));
}

function sourceOf(files: WorkspaceFile[], locale?: string): PackageSource {
  if (detectConflictMarkers(files).length) {
    packageRefusal(locale, "APPLICATION_PACKAGE_CONFLICTS", "packageConflicts");
  }
  const unconfirmed = findUnconfirmedImportReferences(files);
  if (unconfirmed.length > 0) {
    const first = unconfirmed[0]!;
    const params = { location: first.location, componentId: first.originalId };
    const message = tForLocale(locale, "panels.appBuilder.componentDependencyUnconfirmed", params);
    throw new HttpError(409, message, "COMPONENT_DEPENDENCY_UNCONFIRMED", params, {
      localized: true,
      params,
      problem: createPlatformErrorBody({ code: "COMPONENT_DEPENDENCY_UNCONFIRMED", message, params }),
    });
  }
  const source = parseApplicationSource(files, locale);
  if (source.kind !== "panel-app") {
    packageRefusal(locale, "APPLICATION_PACKAGE_INCOMPLETE_SOURCE", "packageIncompleteSource");
  }
  const app = source as PackageSource;
  const ids = [...app.panels.map(row => row.id), ...app.projections.map(row => row.id)];
  if (new Set(ids).size !== ids.length) {
    packageRefusal(locale, "APPLICATION_PACKAGE_DUPLICATE_IDS", "packageDuplicateIds");
  }
  return app;
}

export function createApplicationPackage(name: string, files: WorkspaceFile[], sdk: PackageSdk, locale?: string): Buffer {
  const selected = files.filter(file => managed(file.path));
  if (new Set(selected.map(file => file.path)).size !== selected.length) {
    packageRefusal(locale, "APPLICATION_PACKAGE_DUPLICATE_PATHS", "packageDuplicatePaths");
  }
  for (const file of selected) workspaceFileSchema.parse(file);
  const source = sourceOf(selected, locale);
  const archive = new AdmZip();
  let size = 0;
  const entries = selected.map(file => {
    const bytes = decodeWorkspaceFileBytes(file);
    size += bytes.length;
    if (bytes.length > WORKSPACE_FILE_BYTES) {
      packageRefusal(locale, "APPLICATION_PACKAGE_FILE_TOO_LARGE", "packageFileTooLarge");
    }
    if (size > WORKSPACE_TOTAL_BYTES) {
      packageRefusal(locale, "APPLICATION_PACKAGE_TOO_LARGE", "packageTooLarge");
    }
    archive.addFile(file.path, bytes);
    return { path: file.path, size: bytes.length, sha256: digest(bytes) };
  });
  const manifestBytes = Buffer.from(JSON.stringify(packageManifest.parse({ format: "ontoplato-application", version: 1, name, sdk, files: entries, dependencies: packageDependencies(source) }), null, 2));
  if (size + manifestBytes.length > WORKSPACE_TOTAL_BYTES) {
    packageRefusal(locale, "APPLICATION_PACKAGE_TOO_LARGE", "packageTooLarge");
  }
  archive.addFile(manifestPath, manifestBytes);
  const result = archive.toBuffer();
  if (result.length > WORKSPACE_TOTAL_BYTES) {
    packageRefusal(locale, "APPLICATION_PACKAGE_TOO_LARGE", "packageTooLarge");
  }
  return result;
}

export function inspectApplicationPackage(bytes: Buffer, sdk: PackageSdk, locale?: string): InspectedApplicationPackage {
  if (bytes.length > WORKSPACE_TOTAL_BYTES) {
    packageRefusal(locale, "APPLICATION_PACKAGE_TOO_LARGE", "packageTooLarge");
  }
  try {
    const zip = new AdmZip(bytes);
    const entries = zip.getEntries();
    if (entries.length > 2001) {
      packageRefusal(locale, "APPLICATION_PACKAGE_TOO_MANY_FILES", "packageTooManyFiles");
    }
    const seen = new Set<string>();
    let total = 0;
    for (const entry of entries) {
      if (entry.isDirectory || seen.has(entry.entryName)) {
        packageRefusal(locale, "APPLICATION_PACKAGE_DUPLICATE_PATHS", "packageDuplicatePaths");
      }
      if (entry.entryName !== manifestPath && !managed(entry.entryName)) {
        packageRefusal(locale, "APPLICATION_PACKAGE_UNSUPPORTED_FILE", "packageUnsupportedFile", { path: entry.entryName });
      }
      workspaceFileSchema.shape.path.parse(entry.entryName);
      if (entry.header.size > WORKSPACE_FILE_BYTES) {
        packageRefusal(locale, "APPLICATION_PACKAGE_FILE_TOO_LARGE", "packageFileTooLarge");
      }
      total += entry.header.size;
      if (total > WORKSPACE_TOTAL_BYTES) {
        packageRefusal(locale, "APPLICATION_PACKAGE_TOO_LARGE", "packageTooLarge");
      }
      if (((entry.attr >>> 16) & 0xf000) === 0xa000) {
        packageRefusal(locale, "APPLICATION_PACKAGE_SYMLINK_FORBIDDEN", "packageSymlinkForbidden");
      }
      seen.add(entry.entryName);
    }
    const manifestEntry = zip.getEntry(manifestPath);
    if (!manifestEntry) {
      packageRefusal(locale, "APPLICATION_PACKAGE_MANIFEST_MISSING", "packageManifestMissing");
    }
    const manifest = packageManifest.parse(JSON.parse(manifestEntry!.getData().toString("utf8")));
    for (const key of ["executionContext", "hostTransport", "messageBridge"] as const) {
      if (manifest.sdk[key] !== sdk[key]) {
        packageRefusal(locale, "APPLICATION_PACKAGE_INCOMPATIBLE_SDK", "packageIncompatibleSdk", { protocol: key });
      }
    }
    if (new Set(manifest.files.map(file => file.path)).size !== manifest.files.length || manifest.files.length + 1 !== entries.length) {
      packageRefusal(locale, "APPLICATION_PACKAGE_INVENTORY_MISMATCH", "packageInventoryMismatch");
    }
    const files: WorkspaceFile[] = manifest.files.map(file => {
      const entry = zip.getEntry(file.path);
      if (!entry || !managed(file.path)) {
        packageRefusal(locale, "APPLICATION_PACKAGE_UNSUPPORTED_FILE", "packageUnsupportedFile", { path: file.path });
      }
      const content = entry!.getData();
      if (content.length !== file.size || digest(content) !== file.sha256) {
        packageRefusal(locale, "APPLICATION_PACKAGE_CHECKSUM_MISMATCH", "packageChecksumMismatch", { path: file.path });
      }
      return { path: file.path, encoding: "base64", content: content.toString("base64") };
    });
    const source = sourceOf(files, locale);
    const dependencies = packageDependencies(source);
    if (JSON.stringify(manifest.dependencies) !== JSON.stringify(dependencies)) {
      packageRefusal(locale, "APPLICATION_PACKAGE_DEPENDENCIES_MISMATCH", "packageDependenciesMismatch");
    }
    return { manifest, files, source, dependencies };
  } catch (error) {
    if (error instanceof HttpError) throw error;
    const rawDetail = error instanceof Error ? error.message : String(error);
    return packageRefusal(locale, "APPLICATION_PACKAGE_INVALID", "packageInvalid", undefined, rawDetail);
  }
}

/**
 * Applies the owner-computed relocation plan (from Java `ApplicationRelocation`) to package source files,
 * rewriting embedded ID/route references in panel/projection definitions and setting private visibility defaults.
 */
export function applyPackageRelocation(
  source: PackageSource,
  appId: string,
  plan: ApplicationRelocationPlan,
): WorkspaceFile[] {
  const ids = new Map<string, string>([
    ...Object.entries(plan.panelIdMap),
    ...Object.entries(plan.projectionIdMap),
  ]);
  const paths = Object.entries(plan.pathMap).sort((a, b) => b[0].length - a[0].length);

  const rewriteString = (value: string): string => {
    if (ids.has(value)) return ids.get(value)!;
    for (const [before, after] of paths) {
      if (value === before || value.startsWith(`${before}?`) || value.startsWith(`${before}#`)) {
        return after + value.slice(before.length);
      }
    }
    return value;
  };
  const rewrite = (value: unknown): any => Array.isArray(value)
    ? value.map(rewrite)
    : value && typeof value === "object"
      ? Object.fromEntries(Object.entries(value).map(([key, item]) => [key, rewrite(item)]))
      : typeof value === "string"
        ? rewriteString(value)
        : value;
  const rewriteCode = (value: string) => value.replace(/(["'`])([^"'`\n]+)\1/g, (match, quote: string, content: string) => {
    const next = rewriteString(content);
    return next === content ? match : `${quote}${next}${quote}`;
  });

  const relocatedDelivery = plan.delivery ?? source.application.delivery;
  const delivery = relocatedDelivery
    ? {
        ...relocatedDelivery,
        packages: relocatedDelivery.packages.map(pkg =>
          isDomainRelativePackageRef(pkg) ? toUnconfirmedImportRef(pkg) : pkg,
        ),
      }
    : undefined;

  const relocatedUsesById = new Map(plan.panelUses.map(use => [use.id, use]));
  const application = {
    ...source.application,
    entry: plan.entry,
    initialOpenEntryIds: plan.initialOpenEntryIds,
    ...(plan.framePanelId ? { framePanelId: plan.framePanelId } : {}),
    ...(delivery ? { delivery } : {}),
    panelUses: source.application.panelUses.map(use => {
      const relocated = relocatedUsesById.get(use.id);
      if (!relocated) throw new Error(`Missing relocated entry '${use.id}' in relocation plan`);
      return {
        ...use,
        ...("inputs" in use && use.inputs !== undefined ? { inputs: rewrite(use.inputs) } : {}),
        pageKey: relocated.pageKey,
        path: relocated.path,
        ...("panelId" in relocated ? { panelId: relocated.panelId } : {}),
      };
    }),
  };

  const panels = source.panels.map(row => {
    const nextId = plan.panelIdMap[row.id];
    if (!nextId) throw new Error(`Missing relocated panel ID for '${row.id}' in relocation plan`);
    const input = rewrite(row.input);
    input.visibility = "private";
    if (input.manifest?.components && typeof input.manifest.components === "object") {
      input.manifest = {
        ...input.manifest,
        components: Object.fromEntries(
          Object.entries(input.manifest.components as Record<string, string>).map(([tag, componentId]) => [
            tag,
            isDomainRelativeComponentRef(componentId) ? toUnconfirmedImportRef(componentId) : componentId,
          ]),
        ),
      };
    }
    for (const key of ["html", "module", "style"] as const) {
      if (input.content[key]) input.content[key] = rewriteCode(input.content[key]);
    }
    return { id: nextId, input };
  });
  const projections = source.projections.map(row => {
    const nextId = plan.projectionIdMap[row.id];
    if (!nextId) throw new Error(`Missing relocated projection ID for '${row.id}' in relocation plan`);
    const input = rewrite(row.input);
    input.visibility = "private";
    if (typeof input.componentId === "string" && isDomainRelativeComponentRef(input.componentId)) {
      input.componentId = toUnconfirmedImportRef(input.componentId);
    }
    return { id: nextId, input };
  });

  const files: WorkspaceFile[] = [
    { path: APPLICATION_SOURCE_FILE, encoding: "utf8", content: canonicalJsonString(application) },
  ];
  for (const { id, input } of [...panels].sort((a, b) => a.id.localeCompare(b.id))) {
    const dir = `${PANELS_SOURCE_DIR}/${id}`;
    const descriptor = {
      name: input.name,
      description: input.description,
      visibility: input.visibility,
      ...(input.template !== undefined && { template: input.template }),
      ...(input.theme !== undefined && { theme: input.theme }),
      manifest: input.manifest,
      ...(input.content.messages !== undefined && { content: { messages: input.content.messages } }),
    };
    files.push({ path: `${dir}/panel.json`, encoding: "utf8", content: canonicalJsonString(descriptor) });
    files.push({ path: `${dir}/panel.html`, encoding: "utf8", content: input.content.html });
    if (input.content.module !== undefined) files.push({ path: `${dir}/panel.mjs`, encoding: "utf8", content: input.content.module });
    if (input.content.style !== undefined) files.push({ path: `${dir}/panel.css`, encoding: "utf8", content: input.content.style });
    if (input.content.recipes !== undefined) files.push({ path: `${dir}/recipes.md`, encoding: "utf8", content: input.content.recipes });
  }
  for (const { id, input } of [...projections].sort((a, b) => a.id.localeCompare(b.id))) {
    files.push({ path: `${PROJECTIONS_SOURCE_DIR}/${id}.json`, encoding: "utf8", content: canonicalJsonString(input) });
  }
  for (const asset of [...(source.assets ?? [])].sort((a, b) => a.path.localeCompare(b.path))) {
    files.push({ path: asset.path, encoding: "base64", content: asset.bytes.toString("base64") });
  }
  return files.sort((a, b) => a.path.localeCompare(b.path));
}
