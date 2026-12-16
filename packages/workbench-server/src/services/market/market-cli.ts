import { existsSync, realpathSync } from "node:fs";
import { mkdir, readdir, readFile, writeFile } from "node:fs/promises";
import { dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { isDeepStrictEqual, parseArgs } from "node:util";

export interface ScannedMarketPackage {
  dir: string;
  relativeDir: string;
  id: string;
  version: string;
  declaration: Record<string, unknown>;
  payloadPath: string;
  payloadIsDirectory: boolean;
}

export interface PendingMarketWork {
  hasChanges: boolean;
  pending: ScannedMarketPackage[];
  changesPending: boolean;
}

const string = { type: "string" } as const;
const options = <K extends string>(...names: K[]) =>
  Object.fromEntries(names.map(name => [name, string])) as Record<K, typeof string>;

function required(value: string | undefined, name: string): string {
  if (value === undefined) throw new Error(`Missing --${name}`);
  return value;
}

async function readJson(path: string): Promise<unknown> {
  return JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(await readFile(path)));
}

const printJson = (value: unknown) => process.stdout.write(JSON.stringify(value, null, 2) + "\n");

const compareNames = (left: { name: string }, right: { name: string }) =>
  left.name < right.name ? -1 : left.name > right.name ? 1 : 0;

/**
 * Scan a repository's packages directory. Every package directory contains market.json
 * and either payload.zip or payload/ (never both, never extra entries).
 * Uses Node built-ins only so CI can detect pending work before installing workspace dependencies.
 */
export async function scanMarketPackages(packagesDir: string): Promise<ScannedMarketPackage[]> {
  const discovered: ScannedMarketPackage[] = [];
  const coordinates = new Map<string, string>();

  async function visit(directory: string): Promise<void> {
    const entries = (await readdir(directory, { withFileTypes: true })).sort(compareNames);
    const manifestEntry = entries.find(entry => entry.name === "market.json");
    if (manifestEntry) {
      const rel = relative(packagesDir, directory) || ".";
      if (!manifestEntry.isFile()) {
        throw new Error(`Expected regular file market.json in ${rel}`);
      }
      const others = entries.filter(entry => entry.name !== "market.json");
      const [payload] = others;
      const validPayload = others.length === 1 && (
        (payload.name === "payload.zip" && payload.isFile()) ||
        (payload.name === "payload" && payload.isDirectory())
      );
      if (!validPayload) {
        throw new Error(
          `Package directory ${rel} must contain only market.json and either payload.zip or payload/`,
        );
      }
      const parsed = await readJson(join(directory, "market.json"));
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
        throw new Error(`Expected a JSON object in ${rel}/market.json`);
      }
      const declaration = parsed as Record<string, unknown>;
      if (typeof declaration.id !== "string" || !declaration.id ||
          typeof declaration.version !== "string" || !declaration.version) {
        throw new Error(`Missing string id or version in ${rel}/market.json`);
      }
      const key = `${declaration.id}\0${declaration.version}`;
      const existing = coordinates.get(key);
      if (existing !== undefined) {
        throw new Error(
          `Duplicate market coordinate ${declaration.id}@${declaration.version} in ${existing} and ${rel}`,
        );
      }
      coordinates.set(key, rel);
      discovered.push({
        dir: directory,
        relativeDir: rel,
        id: declaration.id,
        version: declaration.version,
        declaration,
        payloadPath: join(directory, payload.name),
        payloadIsDirectory: payload.isDirectory(),
      });
      return;
    }

    for (const entry of entries) {
      const fullPath = join(directory, entry.name);
      if (entry.isDirectory()) {
        await visit(fullPath);
      } else if (entry.isFile() && entry.name === ".gitkeep") {
        continue;
      } else {
        throw new Error(`Unexpected entry outside a market package directory: ${relative(packagesDir, fullPath)}`);
      }
    }
  }

  await visit(packagesDir);
  return discovered;
}

interface RawIndexEntry {
  id: string;
  maintainer: unknown;
  versions: Array<{ version: string; archived: boolean }>;
}

function readRawEntries(previous: unknown): RawIndexEntry[] {
  if (!previous || typeof previous !== "object" || Array.isArray(previous) ||
      !Array.isArray((previous as { entries?: unknown }).entries)) {
    throw new Error("Previous market index must be an object with an entries array");
  }
  return (previous as { entries: RawIndexEntry[] }).entries;
}

function changesCauseUpdate(entries: readonly RawIndexEntry[], changes: unknown): boolean {
  if (changes === undefined) return false;
  if (!changes || typeof changes !== "object" || Array.isArray(changes)) return true;
  const record = changes as Record<string, unknown>;
  if (Object.keys(record).some(key => key !== "maintainers" && key !== "archive")) return true;
  const maintainers = record.maintainers ?? [];
  const archive = record.archive ?? [];
  if (!Array.isArray(maintainers) || !Array.isArray(archive)) return true;

  const before = new Map(entries.map(entry => [entry.id, {
    maintainer: entry.maintainer,
    versions: new Map(entry.versions.map(release => [release.version, release.archived])),
  }]));
  const nextMaintainers = new Map(entries.map(entry => [entry.id, entry.maintainer]));
  const nextArchived = new Map(entries.map(entry => [
    entry.id,
    new Map(entry.versions.map(release => [release.version, release.archived])),
  ]));

  for (const item of maintainers) {
    if (!item || typeof item !== "object" || Array.isArray(item)) return true;
    const { id, maintainer } = item as { id?: unknown; maintainer?: unknown };
    if (typeof id !== "string" || !before.has(id)) return true;
    nextMaintainers.set(id, maintainer);
  }
  for (const item of archive) {
    if (!item || typeof item !== "object" || Array.isArray(item)) return true;
    const { id, version } = item as { id?: unknown; version?: unknown };
    const versions = typeof id === "string" ? nextArchived.get(id) : undefined;
    if (typeof version !== "string" || !versions?.has(version)) return true;
    versions.set(version, true);
  }
  for (const [id, current] of before) {
    if (!isDeepStrictEqual(current.maintainer, nextMaintainers.get(id))) return true;
    const updated = nextArchived.get(id)!;
    for (const [version, archived] of current.versions) {
      if (archived !== updated.get(version)) return true;
    }
  }
  return false;
}

/** Determine whether a repository has unpublished package coordinates or effective index changes. */
export async function inspectPendingMarketWork(input: {
  packagesDir: string;
  previous: unknown;
  changes?: unknown;
}): Promise<PendingMarketWork> {
  const entries = readRawEntries(input.previous);
  const published = new Set(
    entries.flatMap(entry => entry.versions.map(release => `${entry.id}\0${release.version}`)),
  );
  const scanned = await scanMarketPackages(input.packagesDir);
  const pending = scanned.filter(pkg => !published.has(`${pkg.id}\0${pkg.version}`));
  const changesPending = changesCauseUpdate(entries, input.changes);
  return { hasChanges: pending.length > 0 || changesPending, pending, changesPending };
}

async function stage(args: string[]) {
  const { values } = parseArgs({
    args,
    options: {
      ...options("source", "packages", "previous", "publishers", "public-publishers", "public-index", "changes", "out-dir"),
      check: { type: "boolean" },
    },
  });
  const packagesDir = required(values.packages, "packages");
  const previousRaw = await readJson(required(values.previous, "previous"));
  const changesRaw = values.changes ? await readJson(values.changes) : undefined;

  if (values.check) {
    const result = await inspectPendingMarketWork({ packagesDir, previous: previousRaw, changes: changesRaw });
    printJson({
      hasChanges: result.hasChanges,
      pending: result.pending.map(({ id, version }) => ({ id, version })),
      changesPending: result.changesPending,
    });
    return;
  }

  const [
    { marketIndexChangesSchema, marketPublishersSchema, marketSourceLevelSchema, parseMarketIndex },
    { stageMarketSource },
  ] = await Promise.all([import("./manifest"), import("./publishing")]);

  const source = marketSourceLevelSchema.parse(values.source);
  const previous = parseMarketIndex(previousRaw, source);
  const changes = marketIndexChangesSchema.parse(changesRaw ?? {});
  const publishers = {
    own: marketPublishersSchema.parse(await readJson(required(values.publishers, "publishers"))),
    public: source === "private"
      ? marketPublishersSchema.parse(await readJson(required(values["public-publishers"], "public-publishers")))
      : [],
  };
  const publicIndex = source === "private"
    ? parseMarketIndex(await readJson(required(values["public-index"], "public-index")), "public")
    : undefined;

  const result = await stageMarketSource({
    source,
    packagesDir,
    previous,
    publishers,
    changes,
    publicIndex,
  });

  if (values["out-dir"]) {
    const outDir = values["out-dir"];
    await mkdir(outDir, { recursive: true });
    await writeFile(join(outDir, "index.json"), JSON.stringify(result.index, null, 2) + "\n");
    for (const artifact of result.artifacts) {
      const target = join(outDir, "artifacts", artifact.path);
      await mkdir(dirname(target), { recursive: true });
      await writeFile(target, artifact.bytes);
    }
    const tsv = result.artifacts.map(({ id, version, path }) => `${id}\t${version}\t${path}`).join("\n");
    await writeFile(join(outDir, "artifacts.tsv"), tsv ? tsv + "\n" : "");
  }

  printJson({
    hasChanges: result.hasChanges,
    platformVersion: result.platformVersion,
    artifacts: result.artifacts.map(({ id, version, path, sha256 }) => ({ id, version, path, sha256 })),
  });
}

const indexOptions = options("index", "source", "id", "version");

async function verifyDownload(args: string[]) {
  const { values } = parseArgs({ args, options: { ...indexOptions, ...options("package") } });
  const {
    marketCoordinateSchema, MarketPackageError, marketSourceLevelSchema, parseMarketIndex, verifyMarketArtifact,
  } = await import("./manifest");
  const source = marketSourceLevelSchema.parse(values.source);
  const { id, version } = marketCoordinateSchema.parse({ id: values.id, version: values.version });
  const index = parseMarketIndex(await readJson(required(values.index, "index")), source);
  const release = index.entries.find(entry => entry.id === id)?.versions.find(item => item.version === version);
  if (!release) throw new MarketPackageError(`Market version is absent from the ${source} index: ${id}@${version}`);
  verifyMarketArtifact(await readFile(required(values.package, "package")), source, id, release);
}

async function plan(args: string[]) {
  const { values } = parseArgs({ args, options: { ...indexOptions, ...options("platform", "scope", "public-index") } });
  const [
    { marketScopeKindSchema },
    { planMarketCatalog },
    { marketCoordinateSchema, marketSourceLevelSchema, parseMarketIndex },
    { resolveMarketPlatformVersion },
  ] = await Promise.all([
    import("@ontomato/contracts/market"),
    import("./catalog-plan"),
    import("./manifest"),
    import("./publishing"),
  ]);
  const source = marketSourceLevelSchema.parse(values.source);
  const coordinate = marketCoordinateSchema.parse({ id: values.id, version: values.version });
  const scope = marketScopeKindSchema.parse(values.scope);
  const indexes = [parseMarketIndex(await readJson(required(values.index, "index")), source)];
  if (source === "private" && values["public-index"]) {
    indexes.push(parseMarketIndex(await readJson(values["public-index"]), "public"));
  }
  printJson(await planMarketCatalog(indexes, {
    root: { source, ...coordinate },
    platformVersion: values.platform ?? await resolveMarketPlatformVersion(),
    scope,
  }));
}

export async function runMarketCli(argv: string[]): Promise<void> {
  const [command, ...args] = argv;
  switch (command) {
    case "stage": await stage(args); break;
    case "verify-download": await verifyDownload(args); break;
    case "plan": await plan(args); break;
    default: throw new Error("Usage: market-cli <stage|verify-download|plan> [options]");
  }
}

if (process.argv[1] && existsSync(resolve(process.argv[1])) &&
    realpathSync(fileURLToPath(import.meta.url)) === realpathSync(resolve(process.argv[1]))) {
  runMarketCli(process.argv.slice(2)).catch(error => {
    console.error(error);
    process.exitCode = 1;
  });
}
