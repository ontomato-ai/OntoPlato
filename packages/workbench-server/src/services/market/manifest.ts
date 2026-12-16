import { createHash } from "node:crypto";
import AdmZip from "adm-zip";
import semver from "semver";
import { z } from "zod";
import { runtimeRelativePathSchema } from "@ontomato/contracts/agent-runtime-values";
import { marketScopeKindSchema, marketSourceLevelSchema } from "@ontomato/contracts/market";

export const MARKET_MANIFEST_NAME = "ontoplato-market.json";
export const MARKET_PACKAGE_BYTE_LIMIT = 256 * 1024 * 1024;

const marketKindSchema = z.enum([
  "component-package", "application", "identity-plugin", "data-adapter", "execution-engine-adapter", "skill",
]);
const slug = "[a-z0-9]+(?:[-_.][a-z0-9]+)*";
const idPattern = new RegExp(`^${slug}:(${marketKindSchema.options.join("|")}):${slug}$`, "u");
const marketId = z.string().regex(idPattern);
const text = z.string().min(1).refine(value => value.trim() === value && value.length > 0);
const textList = z.array(text).min(1);
const version = z.string().refine(value => {
  const parsed = semver.parse(value);
  return parsed !== null && value === parsed.version + (parsed.build.length ? "+" + parsed.build.join(".") : "");
}, "Expected a canonical SemVer version");
const versionRange = text.refine(value => semver.validRange(value) !== null, "Expected a SemVer range");
const checksum = z.string().regex(/^sha256:[a-f0-9]{64}$/u);

const input = z.object({
  key: text,
  title: text.refine(value => value.length <= 200, "Input title must contain at most 200 characters"),
  names: z.record(text, z.string().trim().min(1).max(200)).optional(),
  required: z.boolean(),
  usePoints: textList,
  disableWhenMissing: textList.optional(),
});
const manifestSchema = z.object({
  id: marketId,
  kind: marketKindSchema,
  version,
  platformRange: versionRange,
  title: text,
  description: text,
  provides: z.array(text).min(1),
  inputs: z.array(z.discriminatedUnion("type", [
    input.extend({
      type: z.literal("package"),
      id: marketId,
      versionRange,
      scopes: z.array(marketScopeKindSchema).min(1),
      uses: textList,
    }).strict(),
    input.extend({
      type: z.literal("site"),
      inputType: text,
      constraints: z.record(z.unknown()),
      dependsOn: z.array(text).optional(),
    }).strict(),
  ])),
  checksum,
  sourceLevel: marketSourceLevelSchema,
  maintainer: z.object({ name: text, contact: text }).strict(),
}).strict().superRefine((manifest, context) => {
  const issue = (path: (string | number)[], message: string) =>
    context.addIssue({ code: z.ZodIssueCode.custom, path, message });
  if (marketKindOf(manifest.id) !== manifest.kind) issue(["kind"], "Kind must match the market identifier");
  const keys = new Set<string>();
  manifest.inputs.forEach((item, index) => {
    if (keys.has(item.key)) issue(["inputs", index, "key"], "Duplicate input key");
    if (!item.required && !item.disableWhenMissing) {
      issue(["inputs", index, "disableWhenMissing"], "Optional inputs must declare what to disable");
    }
    if (item.disableWhenMissing?.some(point => !item.usePoints.includes(point))) {
      issue(["inputs", index, "disableWhenMissing"], "Disabled points must be declared in usePoints");
    }
    if (item.type === "site" && item.dependsOn?.some(key => !keys.has(key))) {
      issue(["inputs", index, "dependsOn"], "Input prerequisites must be declared earlier");
    }
    keys.add(item.key);
  });
});

export type MarketManifest = z.infer<typeof manifestSchema>;
export type MarketKind = MarketManifest["kind"];
export type MarketPackageInput = Extract<MarketManifest["inputs"][number], { type: "package" }>;

export interface MarketPackage {
  manifest: MarketManifest;
  files: ReadonlyMap<string, Uint8Array>;
}

export class MarketPackageError extends Error {}
export class MarketPlatformVersionError extends Error {}

/** Suggest a manifest segment using the same grammar the manifest validates. */
export function marketSlug(text: string): string {
  return text.normalize("NFKD").toLowerCase().replace(/\p{Mark}/gu, "").match(new RegExp(slug, "gu"))?.join("-") ?? "";
}

export function marketKindOf(id: string): MarketKind {
  return id.split(":")[1] as MarketKind;
}

export function parseMarketManifest(value: unknown): MarketManifest {
  const parsed = manifestSchema.safeParse(value);
  if (!parsed.success) throw new MarketPackageError(parsed.error.issues.map(issue =>
    `${issue.path.join(".") || MARKET_MANIFEST_NAME}: ${issue.message}`).join("\n"));
  return parsed.data;
}

function platformComparators(range: string) {
  return new semver.Range(range).set.map(group => group.map(comparator => {
    const { operator, semver: version } = comparator;
    return comparator.value ? `${operator}${version.major}.${version.minor}.${version.patch}` : "";
  }).filter(Boolean));
}

export function marketPlatformCore(buildVersion: string): string {
  const parsed = semver.parse(buildVersion);
  if (!parsed) throw new MarketPlatformVersionError("Platform build metadata does not contain a SemVer version");
  return `${parsed.major}.${parsed.minor}.${parsed.patch}`;
}

export function supportsMarketPlatform(range: string, buildVersion: string): boolean {
  const core = marketPlatformCore(buildVersion);
  return platformComparators(range).some(group => group.every(comparator => semver.satisfies(core, comparator)));
}

export function satisfiesMarketVersion(candidate: string, range: string): boolean {
  return semver.satisfies(candidate, range);
}

export function compareMarketVersions(a: string, b: string): number {
  return semver.compare(a, b) || semver.compareBuild(a, b);
}

/** Hash UTF-8 path order with each path and payload prefixed by its unsigned 64-bit big-endian byte length. */
export function marketPayloadChecksum(files: ReadonlyMap<string, Uint8Array>): string {
  const entries = [...files].filter(([name]) => name !== MARKET_MANIFEST_NAME)
    .map(([name, bytes]) => ({ path: Buffer.from(name, "utf8"), bytes }));
  entries.sort((a, b) => Buffer.compare(a.path, b.path));
  const hash = createHash("sha256");
  const length = Buffer.alloc(8);
  for (const { path, bytes } of entries) {
    for (const part of [path, bytes]) {
      length.writeBigUInt64BE(BigInt(part.byteLength));
      hash.update(length).update(part);
    }
  }
  return `sha256:${hash.digest("hex")}`;
}

function readArchive(bytes: Buffer): Map<string, Uint8Array> {
  if (bytes.length > MARKET_PACKAGE_BYTE_LIMIT) throw new MarketPackageError("Market ZIP exceeds the size limit");
  const files = new Map<string, Uint8Array>();
  let expandedBytes = 0;
  const paths = new Set<string>();
  try {
    for (const entry of new AdmZip(bytes).getEntries()) {
      const path = entry.isDirectory ? entry.entryName.replace(/\/$/u, "") : entry.entryName;
      if (!runtimeRelativePathSchema.safeParse(path).success || ((entry.attr >>> 16) & 0o170000) === 0o120000) {
        throw new MarketPackageError(`Invalid ZIP entry: ${path}`);
      }
      if (paths.has(path)) throw new MarketPackageError(`Duplicate ZIP entry: ${path}`);
      paths.add(path);
      if (!entry.isDirectory) {
        if (expandedBytes + entry.header.size > MARKET_PACKAGE_BYTE_LIMIT) {
          throw new MarketPackageError("Expanded market ZIP exceeds the size limit");
        }
        const payload = entry.getData();
        expandedBytes += payload.byteLength;
        if (expandedBytes > MARKET_PACKAGE_BYTE_LIMIT) throw new MarketPackageError("Expanded market ZIP exceeds the size limit");
        files.set(path, payload);
      }
    }
  } catch (error) {
    if (error instanceof MarketPackageError) throw error;
    throw new MarketPackageError("Cannot read market package ZIP", { cause: error });
  }
  for (const path of paths) {
    let parent = path.lastIndexOf("/");
    while (parent !== -1) {
      if (files.has(path.slice(0, parent))) throw new MarketPackageError("ZIP path is both a file and a directory");
      parent = path.lastIndexOf("/", parent - 1);
    }
  }
  return files;
}

function readManifestJson(bytes: Uint8Array): unknown {
  try {
    return JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(bytes));
  } catch (error) {
    throw new MarketPackageError(`Invalid UTF-8 JSON in ${MARKET_MANIFEST_NAME}`, { cause: error });
  }
}

export function readMarketPackage(bytes: Buffer): MarketPackage {
  const archive = readArchive(bytes);
  const manifests = [...archive].filter(([path]) => path.split("/").at(-1) === MARKET_MANIFEST_NAME);
  if (manifests.length !== 1) throw new MarketPackageError(`Expected one ${MARKET_MANIFEST_NAME} in the ZIP`);
  const [[path, manifestBytes]] = manifests;
  const manifest = parseMarketManifest(readManifestJson(manifestBytes));
  const prefix = path.slice(0, path.lastIndexOf("/") + 1);
  if (prefix && (prefix.split("/").length !== 2 || manifest.kind === "component-package" || manifest.kind === "application")) {
    throw new MarketPackageError(`Unexpected location for ${MARKET_MANIFEST_NAME}: ${path}`);
  }
  const files = new Map<string, Uint8Array>();
  for (const [name, payload] of archive) {
    if (!name.startsWith(prefix)) throw new MarketPackageError(`File is outside the package root: ${name}`);
    if (name !== path) files.set(name.slice(prefix.length), payload);
  }
  if (!files.size || marketPayloadChecksum(files) !== manifest.checksum) {
    throw new MarketPackageError("Market package payload checksum does not match");
  }
  return { manifest, files };
}
