import { mkdir, readFile, writeFile } from "node:fs/promises";
import { dirname, join } from "node:path";
import { parseArgs } from "node:util";
import { marketScopeKindSchema } from "@ontomato/contracts/market";
import { planMarketCatalog } from "./catalog-plan";
import {
  marketCoordinateSchema, marketIndexChangesSchema, MarketPackageError,
  marketPublishersSchema, marketSourceLevelSchema, parseMarketIndex, verifyMarketArtifact,
} from "./manifest";
import { stageMarketSource } from "./publishing";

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

async function stage(args: string[]) {
  const { values } = parseArgs({
    args,
    options: options("source", "packages", "previous", "publishers", "public-publishers", "public-index", "changes", "out-dir"),
  });
  const source = marketSourceLevelSchema.parse(values.source);
  const previous = parseMarketIndex(await readJson(required(values.previous, "previous")), source);
  const changes = marketIndexChangesSchema.parse(values.changes ? await readJson(values.changes) : {});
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
    packagesDir: required(values.packages, "packages"),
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
  const source = marketSourceLevelSchema.parse(values.source);
  const { id, version } = marketCoordinateSchema.parse({ id: values.id, version: values.version });
  const index = parseMarketIndex(await readJson(required(values.index, "index")), source);
  const release = index.entries.find(entry => entry.id === id)?.versions.find(item => item.version === version);
  if (!release) throw new MarketPackageError(`Market version is absent from the ${source} index: ${id}@${version}`);
  verifyMarketArtifact(await readFile(required(values.package, "package")), source, id, release);
}

async function plan(args: string[]) {
  const { values } = parseArgs({ args, options: { ...indexOptions, ...options("platform", "scope", "public-index") } });
  const source = marketSourceLevelSchema.parse(values.source);
  const coordinate = marketCoordinateSchema.parse({ id: values.id, version: values.version });
  const scope = marketScopeKindSchema.parse(values.scope);
  const indexes = [parseMarketIndex(await readJson(required(values.index, "index")), source)];
  if (source === "private" && values["public-index"]) {
    indexes.push(parseMarketIndex(await readJson(values["public-index"]), "public"));
  }
  printJson(await planMarketCatalog(indexes, {
    root: { source, ...coordinate },
    platformVersion: required(values.platform, "platform"),
    scope,
  }));
}

const [command, ...args] = process.argv.slice(2);
switch (command) {
  case "stage": await stage(args); break;
  case "verify-download": await verifyDownload(args); break;
  case "plan": await plan(args); break;
  default: throw new Error("Usage: market-cli <stage|verify-download|plan> [options]");
}
