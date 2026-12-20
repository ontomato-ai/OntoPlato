import { createHash } from "node:crypto";
import AdmZip from "adm-zip";
import { z } from "zod";
import type { ApplicationRelocationPlan } from "@ontomato/contracts/application-catalogue";
import {
  componentPackageRefSchema,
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
import { compareCodePoint, createDeterministicZip } from "../market/manifest";
import {
  APPLICATION_SOURCE_FILE,
  PANELS_SOURCE_DIR,
  PROJECTIONS_SOURCE_DIR,
  canonicalJsonString,
  detectConflictMarkers,
  isManagedApplicationSourcePath,
  parseApplicationSource,
  type ParsedApplicationSource,
} from "./source-codec";

const manifestPath = "ontoplato-package.json";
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
export interface InspectedApplicationPackage { manifest: z.infer<typeof packageManifest>; files: WorkspaceFile[]; source: PackageSource; dependencies: PackageDependency[] }
const digest = (bytes: Buffer) => createHash("sha256").update(bytes).digest("hex");
const managed = (name: string) => isManagedApplicationSourcePath(name) || isApplicationAssetSourcePath(name);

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

function normalizeDependencies<K extends string>(
  dependencies: readonly { kind: K; id: string; source?: ComponentDependencySource; locations?: readonly string[] }[],
): Array<{ kind: K; id: string; source?: ComponentDependencySource; locations?: string[] }> {
  return dependencies
    .map(({ kind, id, source, locations }) => ({
      kind,
      id,
      ...(source !== undefined ? { source } : {}),
      ...(locations !== undefined ? { locations: [...locations].sort(compareCodePoint) } : {}),
    }))
    .sort((a, b) => compareCodePoint(`${a.kind}:${a.id}`, `${b.kind}:${b.id}`));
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
  return normalizeDependencies([...dependencies.values()]
    .map(({ kind, id, source: depSource, locations }): PackageDependency => ({
      kind,
      id,
      ...(depSource ? { source: depSource } : {}),
      ...(locations.size > 0 ? { locations: [...locations] } : {}),
    })));
}

function sourceOf(files: WorkspaceFile[], locale?: string): PackageSource {
  if (detectConflictMarkers(files).length) {
    packageRefusal(locale, "APPLICATION_PACKAGE_CONFLICTS", "packageConflicts");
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
  const selected = files
    .filter(file => managed(file.path))
    .sort((left, right) => compareCodePoint(left.path, right.path));
  if (new Set(selected.map(file => file.path)).size !== selected.length) {
    packageRefusal(locale, "APPLICATION_PACKAGE_DUPLICATE_PATHS", "packageDuplicatePaths");
  }
  for (const file of selected) workspaceFileSchema.parse(file);
  const source = sourceOf(selected, locale);
  const zipEntries: Array<readonly [string, Uint8Array]> = [];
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
    zipEntries.push([file.path, bytes]);
    return { path: file.path, size: bytes.length, sha256: digest(bytes) };
  });
  const manifestBytes = Buffer.from(JSON.stringify(packageManifest.parse({ format: "ontoplato-application", version: 1, name, sdk, files: entries, dependencies: packageDependencies(source) }), null, 2));
  if (size + manifestBytes.length > WORKSPACE_TOTAL_BYTES) {
    packageRefusal(locale, "APPLICATION_PACKAGE_TOO_LARGE", "packageTooLarge");
  }
  zipEntries.push([manifestPath, manifestBytes]);
  const result = createDeterministicZip(zipEntries);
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
    return inspectApplicationPayload(new Map(entries.map(entry => [entry.entryName, entry.getData()])), sdk, locale);
  } catch (error) {
    if (error instanceof HttpError) throw error;
    const rawDetail = error instanceof Error ? error.message : String(error);
    return packageRefusal(locale, "APPLICATION_PACKAGE_INVALID", "packageInvalid", undefined, rawDetail);
  }
}

/** The portable application inventory and SDK contract are checked against the already validated market payload. */
export function inspectApplicationPayload(payload: ReadonlyMap<string, Uint8Array>, sdk: PackageSdk, locale?: string): InspectedApplicationPackage {
  if (payload.size > 2001) packageRefusal(locale, "APPLICATION_PACKAGE_TOO_MANY_FILES", "packageTooManyFiles");
  let size = 0;
  for (const [path, bytes] of payload) {
    workspaceFileSchema.shape.path.parse(path);
    if (path !== manifestPath && !managed(path)) {
      packageRefusal(locale, "APPLICATION_PACKAGE_UNSUPPORTED_FILE", "packageUnsupportedFile", { path });
    }
    if (bytes.byteLength > WORKSPACE_FILE_BYTES) {
      packageRefusal(locale, "APPLICATION_PACKAGE_FILE_TOO_LARGE", "packageFileTooLarge");
    }
    size += bytes.byteLength;
  }
  if (size > WORKSPACE_TOTAL_BYTES) packageRefusal(locale, "APPLICATION_PACKAGE_TOO_LARGE", "packageTooLarge");
  const manifestEntry = payload.get(manifestPath);
  if (!manifestEntry) {
    packageRefusal(locale, "APPLICATION_PACKAGE_MANIFEST_MISSING", "packageManifestMissing");
  }
  const manifest = packageManifest.parse(JSON.parse(Buffer.from(manifestEntry).toString("utf8")));
  for (const key of ["executionContext", "hostTransport", "messageBridge"] as const) {
    if (manifest.sdk[key] !== sdk[key]) {
      packageRefusal(locale, "APPLICATION_PACKAGE_INCOMPATIBLE_SDK", "packageIncompatibleSdk", { protocol: key });
    }
  }
  if (new Set(manifest.files.map(file => file.path)).size !== manifest.files.length || manifest.files.length + 1 !== payload.size) {
    packageRefusal(locale, "APPLICATION_PACKAGE_INVENTORY_MISMATCH", "packageInventoryMismatch");
  }
  const files: WorkspaceFile[] = manifest.files.map(file => {
    const entry = payload.get(file.path);
    if (!entry || !managed(file.path)) {
      packageRefusal(locale, "APPLICATION_PACKAGE_UNSUPPORTED_FILE", "packageUnsupportedFile", { path: file.path });
    }
    const content = Buffer.from(entry);
    if (content.length !== file.size || digest(content) !== file.sha256) {
      packageRefusal(locale, "APPLICATION_PACKAGE_CHECKSUM_MISMATCH", "packageChecksumMismatch", { path: file.path });
    }
    return { path: file.path, encoding: "base64", content: content.toString("base64") };
  });
  const source = sourceOf(files, locale);
  if (source.projections.some(({ input }) => input.marketInputNames ||
      Object.values(input.operations ?? {}).some(binding => "unmappedInput" in binding))) {
    throw new HttpError(409, "Reconnect the application inputs from its source package before exporting this definition",
      "MARKET_INPUT_UNMAPPED");
  }
  const dependencies = packageDependencies(source);
  if (JSON.stringify(normalizeDependencies(manifest.dependencies)) !== JSON.stringify(dependencies)) {
    packageRefusal(locale, "APPLICATION_PACKAGE_DEPENDENCIES_MISMATCH", "packageDependenciesMismatch");
  }
  return { manifest, files, source, dependencies };
}

/** Rewrites only literal identifiers. Computed strings have to use the application's declared bindings. */
export function mapApplicationLiterals(source: string, rewrite: (literal: string) => string): string {
  return source.replace(/(["'`])([^"'`\\\n]+)\1/g, (original, _quote: string, literal: string) => {
    const value = rewrite(literal);
    return value === literal ? original : JSON.stringify(value);
  });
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
  const delivery = plan.delivery ?? source.application.delivery;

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
    for (const key of ["html", "module", "style"] as const) {
      if (input.content[key]) input.content[key] = mapApplicationLiterals(input.content[key], rewriteString);
    }
    return { id: nextId, input };
  });
  const projections = source.projections.map(row => {
    const nextId = plan.projectionIdMap[row.id];
    if (!nextId) throw new Error(`Missing relocated projection ID for '${row.id}' in relocation plan`);
    const input = rewrite(row.input);
    input.visibility = "private";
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
