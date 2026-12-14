import { createHash } from "node:crypto";
import AdmZip from "adm-zip";
import { z } from "zod";
import { workspaceFileSchema, WORKSPACE_FILE_BYTES, WORKSPACE_TOTAL_BYTES, type WorkspaceFile } from "@ontomato/contracts/workspaces";
import { extractPanelReferenceEdges, extractProjectionReferenceEdges, type ReferenceTargetKind } from "@ontomato/contracts/product-reference-edges";
import { isApplicationAssetSourcePath } from "@ontomato/contracts/application-assets";
import { HttpError } from "../../utils/errors";
import { decodeWorkspaceFileBytes } from "../application-assets/validate";
import { parseApplicationSource, serializeApplicationSource, isManagedApplicationSourcePath, detectConflictMarkers, type ParsedApplicationSource } from "./source-codec";

const manifestPath = "ontoplato-package.json";
const fileEntry = z.object({ path: workspaceFileSchema.shape.path, sha256: z.string().regex(/^[a-f0-9]{64}$/), size: z.number().int().nonnegative() }).strict();
const dependencySchema = z.object({ kind: z.string(), id: z.string() }).strict();
const packageManifest = z.object({
  format: z.literal("ontoplato-application"), version: z.literal(1),
  name: z.string().min(1).max(200),
  sdk: z.object({ version: z.string(), executionContext: z.number(), hostTransport: z.number(), messageBridge: z.number() }).strict(),
  files: z.array(fileEntry).min(1).max(2000),
  dependencies: z.array(dependencySchema),
}).strict();
export type PackageSdk = z.infer<typeof packageManifest>["sdk"];
export type PackageSource = Extract<ParsedApplicationSource, { kind: "panel-app" }>;
export interface PackageDependency { kind: ReferenceTargetKind; id: string }
export interface InspectedApplicationPackage { manifest: z.infer<typeof packageManifest>; files: WorkspaceFile[]; source: PackageSource; dependencies: PackageDependency[] }
const digest = (bytes: Buffer) => createHash("sha256").update(bytes).digest("hex");
const invalid = (message: string): never => { throw new HttpError(400, message, "APPLICATION_PACKAGE_INVALID"); };
const managed = (name: string) => isManagedApplicationSourcePath(name) || isApplicationAssetSourcePath(name);

export function packageDependencies(source: PackageSource): PackageDependency[] {
  const included = new Set([...source.panels.map(row => `PANEL:${row.id}`), ...source.projections.map(row => `PROJECTION:${row.id}`)]);
  const dependencies = new Map<string, PackageDependency>();
  const add = (kind: ReferenceTargetKind, id: string) => {
    if (!included.has(`${kind}:${id}`)) dependencies.set(`${kind}:${id}`, { kind, id });
  };
  for (const id of source.application.delivery?.packages ?? []) add("COMPONENT", id);
  if (source.application.framePanelId) add("PANEL", source.application.framePanelId);
  for (const use of source.application.panelUses) {
    if ("panelId" in use) add("PANEL", use.panelId);
    if (use.defaultAgent) add("AGENT", use.defaultAgent.kind === "id" ? use.defaultAgent.id : `preset:${use.defaultAgent.agentKind}`);
  }
  for (const panel of source.panels) for (const edge of extractPanelReferenceEdges(panel.input)) add(edge.targetKind, edge.targetId);
  for (const projection of source.projections) for (const edge of extractProjectionReferenceEdges(projection.input)) add(edge.targetKind, edge.targetId);
  for (const id of source.application.delivery?.panels ?? []) add("PANEL", id);
  for (const id of source.application.delivery?.projections ?? []) add("PROJECTION", id);
  for (const id of source.application.delivery?.agents ?? []) add("AGENT", id);
  for (const skill of source.application.delivery?.skills ?? []) add("SKILL", typeof skill === "string" ? skill : JSON.stringify(skill));
  return [...dependencies.values()].sort((a, b) => `${a.kind}:${a.id}`.localeCompare(`${b.kind}:${b.id}`));
}

function sourceOf(files: WorkspaceFile[]): PackageSource {
  if (detectConflictMarkers(files).length) invalid("Resolve source conflicts before exporting or importing an application");
  const source = parseApplicationSource(files);
  if (source.kind !== "panel-app") invalid("An application package requires application.json and complete panel source files");
  const app = source as PackageSource;
  const ids = [...app.panels.map(row => row.id), ...app.projections.map(row => row.id)];
  if (new Set(ids).size !== ids.length) invalid("Panels and projections must have distinct IDs for portable application packages");
  return app;
}

export function createApplicationPackage(name: string, files: WorkspaceFile[], sdk: PackageSdk): Buffer {
  const selected = files.filter(file => managed(file.path));
  if (new Set(selected.map(file => file.path)).size !== selected.length) invalid("Duplicate source paths");
  for (const file of selected) workspaceFileSchema.parse(file);
  const source = sourceOf(selected);
  const archive = new AdmZip();
  let size = 0;
  const entries = selected.map(file => {
    const bytes = decodeWorkspaceFileBytes(file);
    size += bytes.length;
    if (bytes.length > WORKSPACE_FILE_BYTES || size > WORKSPACE_TOTAL_BYTES) invalid("Application package exceeds the source size limit");
    archive.addFile(file.path, bytes);
    return { path: file.path, size: bytes.length, sha256: digest(bytes) };
  });
  const manifestBytes = Buffer.from(JSON.stringify(packageManifest.parse({ format: "ontoplato-application", version: 1, name, sdk, files: entries, dependencies: packageDependencies(source) }), null, 2));
  if (size + manifestBytes.length > WORKSPACE_TOTAL_BYTES) invalid("Application package exceeds the source size limit");
  archive.addFile(manifestPath, manifestBytes);
  const result = archive.toBuffer();
  if (result.length > WORKSPACE_TOTAL_BYTES) invalid("Application package exceeds 20 MiB");
  return result;
}

export function inspectApplicationPackage(bytes: Buffer, sdk: PackageSdk): InspectedApplicationPackage {
  if (bytes.length > WORKSPACE_TOTAL_BYTES) invalid("Application package exceeds 20 MiB");
  try {
    const zip = new AdmZip(bytes);
    const entries = zip.getEntries();
    if (entries.length > 2001) invalid("Application package contains too many files");
    const seen = new Set<string>();
    let total = 0;
    for (const entry of entries) {
      if (entry.isDirectory || seen.has(entry.entryName)) invalid("Duplicate files and directory entries are not allowed");
      if (entry.entryName !== manifestPath && !managed(entry.entryName)) invalid(`Unsupported package file: ${entry.entryName}`);
      workspaceFileSchema.shape.path.parse(entry.entryName);
      if (entry.header.size > WORKSPACE_FILE_BYTES) invalid("A package file exceeds 8 MiB");
      total += entry.header.size;
      if (total > WORKSPACE_TOTAL_BYTES) invalid("Expanded application package exceeds 20 MiB");
      if (((entry.attr >>> 16) & 0xf000) === 0xa000) invalid("Symbolic links are not allowed in application packages");
      seen.add(entry.entryName);
    }
    const manifestEntry = zip.getEntry(manifestPath);
    if (!manifestEntry) invalid("Missing application package manifest");
    const manifest = packageManifest.parse(JSON.parse(manifestEntry!.getData().toString("utf8")));
    for (const key of ["executionContext", "hostTransport", "messageBridge"] as const) {
      if (manifest.sdk[key] !== sdk[key]) invalid(`Incompatible SDK protocol: ${key}`);
    }
    if (new Set(manifest.files.map(file => file.path)).size !== manifest.files.length || manifest.files.length + 1 !== entries.length)
      invalid("The package file inventory does not match its contents");
    const files: WorkspaceFile[] = manifest.files.map(file => {
      const entry = zip.getEntry(file.path);
      if (!entry || !managed(file.path)) invalid(`Missing or unsupported source file: ${file.path}`);
      const content = entry!.getData();
      if (content.length !== file.size || digest(content) !== file.sha256) invalid(`Package file checksum mismatch: ${file.path}`);
      return { path: file.path, encoding: "base64", content: content.toString("base64") };
    });
    const source = sourceOf(files);
    const dependencies = packageDependencies(source);
    if (JSON.stringify(manifest.dependencies) !== JSON.stringify(dependencies)) invalid("The dependency inventory does not match the source");
    return { manifest, files, source, dependencies };
  } catch (error) {
    if (error instanceof HttpError) throw error;
    return invalid("Invalid application package or source definitions");
  }
}

/** Imported applications have independent product IDs, routes and private publication defaults. */
export function relocatePackageSource(source: PackageSource, appId: string): WorkspaceFile[] {
  const ids = new Map<string, string>();
  for (const [kind, items] of [["panel", source.panels], ["projection", source.projections]] as const)
    for (const [index, row] of items.entries()) ids.set(row.id, `${appId}-${kind}-${index + 1}`);
  const root = `/applications/${appId}`;
  const paths = new Map<string, string>();
  if (source.application.entry.path) paths.set(source.application.entry.path, root);
  for (const use of source.application.panelUses) paths.set(use.path, `${root}/${encodeURIComponent(use.id)}`);
  const rewriteString = (value: string): string => {
    if (ids.has(value)) return ids.get(value)!;
    for (const [before, after] of [...paths].sort((a, b) => b[0].length - a[0].length))
      if (value === before || value.startsWith(`${before}?`) || value.startsWith(`${before}#`)) return after + value.slice(before.length);
    return value;
  };
  const rewrite = (value: unknown): any => Array.isArray(value) ? value.map(rewrite)
    : value && typeof value === "object" ? Object.fromEntries(Object.entries(value).map(([key, item]) => [key, rewrite(item)]))
      : typeof value === "string" ? rewriteString(value) : value;
  const rewriteCode = (value: string) => value.replace(/(["'`])([^"'`\n]+)\1/g, (match, quote: string, content: string) => {
    const next = rewriteString(content);
    return next === content ? match : `${quote}${next}${quote}`;
  });
  const application = rewrite(source.application);
  application.initialOpenEntryIds = [];
  const panels = source.panels.map(row => {
    const input = rewrite(row.input);
    input.visibility = "private";
    for (const key of ["html", "module", "style"] as const) if (input.content[key]) input.content[key] = rewriteCode(input.content[key]);
    return { id: ids.get(row.id)!, revision: 0, input };
  });
  const projections = source.projections.map(row => ({ id: ids.get(row.id)!, revision: 0, input: { ...rewrite(row.input), visibility: "private" } }));
  return serializeApplicationSource({ kind: "panel", appId, application, panels, projections, assets: source.assets });
}
