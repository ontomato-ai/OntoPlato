import { readdir, readFile, stat, writeFile } from "node:fs/promises";
import { join } from "node:path";
import { parseArgs } from "node:util";
import { marketScopeKindSchema } from "@ontomato/contracts/market";
import { planMarketCatalog } from "./catalog-plan";
import {
  createMarketPackage, marketCoordinateSchema, marketIndexChangesSchema, marketManifestEntries,
  marketSourceLevelSchema, marketPublishersSchema, parseMarketIndex, projectMarketIndexEntry,
  readMarketArchive, readMarketPackage, verifyMarketArtifact, MarketPackageError,
} from "./manifest";
import { inspectMarketPublication } from "./publication-owners";
import { buildMarketIndex } from "./publishing";

const string = { type: "string" } as const;
const options = <K extends string>(...names: K[]) =>
  Object.fromEntries(names.map(name => [name, string])) as Record<K, typeof string>;

function required(value: string | undefined, name: string): string {
  if (value === undefined) throw new Error(`Missing --${name}`);
  return value;
}

async function json(path: string): Promise<unknown> {
  return JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(await readFile(path)));
}

const printJson = (value: unknown) => process.stdout.write(JSON.stringify(value, null, 2) + "\n");

async function readDirectory(directory: string, prefix = "", files = new Map<string, Uint8Array>()) {
  for (const entry of await readdir(directory, { withFileTypes: true })) {
    const path = join(directory, entry.name);
    const relative = prefix + entry.name;
    if (entry.isDirectory()) await readDirectory(path, relative + "/", files);
    else if (entry.isFile()) files.set(relative, await readFile(path));
    else throw new MarketPackageError(`Expected a regular package file: ${relative}`);
  }
  return files;
}

async function pack(args: string[]) {
  const { values } = parseArgs({ args, options: options("payload", "manifest", "source", "out", "root") });
  const source = marketSourceLevelSchema.parse(values.source);
  const path = required(values.payload, "payload");
  const directory = (await stat(path)).isDirectory();
  const files = directory ? await readDirectory(path) : readMarketArchive(await readFile(path));
  const manifests = marketManifestEntries(files);
  if (manifests.length > 1) throw new MarketPackageError("The input contains more than one market manifest");
  const existing = manifests[0]?.[0];
  const prefix = values.root !== undefined ? values.root + "/" : existing?.slice(0, existing.lastIndexOf("/") + 1) ?? "";
  if (existing) files.delete(existing);
  const payload = new Map<string, Uint8Array>();
  for (const [name, bytes] of files) {
    if (!name.startsWith(prefix)) throw new MarketPackageError(`File is outside the package root: ${name}`);
    payload.set(name.slice(prefix.length), bytes);
  }
  const output = createMarketPackage(payload, await json(required(values.manifest, "manifest")), source, prefix);
  await writeFile(required(values.out, "out"), output);
}

async function verify(args: string[]) {
  const { values } = parseArgs({ args, options: options("package", "source") });
  const source = marketSourceLevelSchema.parse(values.source);
  const bytes = await readFile(required(values.package, "package"));
  const pack = readMarketPackage(bytes);
  const projection = projectMarketIndexEntry(pack.manifest, source, bytes);
  await inspectMarketPublication(pack);
  printJson(projection);
}

const indexOptions = options("index", "source", "id", "version");
const planOptions = options("platform", "scope");

async function verifyDownload(args: string[]) {
  const { values } = parseArgs({ args, options: { ...indexOptions, ...options("package") } });
  const source = marketSourceLevelSchema.parse(values.source);
  const { id, version } = marketCoordinateSchema.parse({ id: values.id, version: values.version });
  const index = parseMarketIndex(await json(required(values.index, "index")), source);
  const release = index.entries.find(entry => entry.id === id)?.versions.find(item => item.version === version);
  if (!release) throw new MarketPackageError(`Market version is absent from the ${source} index: ${id}@${version}`);
  verifyMarketArtifact(await readFile(required(values.package, "package")), source, id, release);
}

async function plan(args: string[]) {
  const { values } = parseArgs({ args, options: { ...indexOptions, ...planOptions, ...options("public-index") } });
  const source = marketSourceLevelSchema.parse(values.source);
  const coordinate = marketCoordinateSchema.parse({ id: values.id, version: values.version });
  const scope = marketScopeKindSchema.parse(values.scope);
  const indexes = [parseMarketIndex(await json(required(values.index, "index")), source)];
  if (source === "private" && values["public-index"]) {
    indexes.push(parseMarketIndex(await json(values["public-index"]), "public"));
  }
  printJson(await planMarketCatalog(indexes, {
    root: { source, ...coordinate }, platformVersion: required(values.platform, "platform"), scope,
  }));
}

async function updateIndex(args: string[]) {
  const { values } = parseArgs({
    args, options: {
      ...planOptions, ...options("previous", "out", "source", "package", "publishers", "public-publishers", "public-index", "changes"),
    },
  });
  const source = marketSourceLevelSchema.parse(values.source);
  const previous = parseMarketIndex(await json(required(values.previous, "previous")), source);
  const changes = marketIndexChangesSchema.parse(values.changes ? await json(values.changes) : {});
  const publications = [];
  const publishers: { own: string[]; public: string[] } = { own: [], public: [] };
  const publicIndex = values.package && source === "private"
    ? parseMarketIndex(await json(required(values["public-index"], "public-index")), "public")
    : undefined;
  if (values.package) {
    const bytes = await readFile(values.package);
    publications.push({ package: readMarketPackage(bytes), bytes });
    publishers.own = marketPublishersSchema.parse(await json(required(values.publishers, "publishers")));
    if (source === "private") {
      publishers.public = marketPublishersSchema.parse(await json(required(values["public-publishers"], "public-publishers")));
    }
  }
  const next = buildMarketIndex(previous, publications, publishers, changes, publicIndex);
  for (const { package: pack } of publications) {
    await inspectMarketPublication(pack);
    await planMarketCatalog(publicIndex ? [next, publicIndex] : [next], {
      root: { id: pack.manifest.id, version: pack.manifest.version, source },
      platformVersion: required(values.platform, "platform"),
      scope: marketScopeKindSchema.parse(values.scope),
    });
  }
  await writeFile(required(values.out, "out"), JSON.stringify(next, null, 2) + "\n");
}

const [command, ...args] = process.argv.slice(2);
switch (command) {
  case "pack": await pack(args); break;
  case "verify": await verify(args); break;
  case "verify-download": await verifyDownload(args); break;
  case "update-index": await updateIndex(args); break;
  case "plan": await plan(args); break;
  default: throw new Error("Usage: market-cli <pack|verify|verify-download|update-index|plan> [options]");
}
