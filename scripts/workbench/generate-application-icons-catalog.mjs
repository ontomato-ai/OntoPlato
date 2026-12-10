import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const HERE = dirname(fileURLToPath(import.meta.url));
export const REPO_ROOT = resolve(HERE, "../..");
export const APPLICATION_ICONS_CATALOG_RELATIVE_PATH =
  "packages/data-engine-core/src/main/resources/productstorage/application-icons.generated.json";
export const APPLICATION_ICONS_CATALOG_PATH = join(REPO_ROOT, APPLICATION_ICONS_CATALOG_RELATIVE_PATH);

export async function generateApplicationIconsCatalog(repoRoot = REPO_ROOT) {
  const { applicationIconKeys } = await import(
    pathToFileURL(join(repoRoot, "packages/contracts/src/application-icons.ts")).href
  );
  return {
    schemaVersion: 1,
    icons: [...applicationIconKeys],
  };
}

export function serializeApplicationIconsCatalog(catalog) {
  return `${JSON.stringify(catalog, null, 2)}\n`;
}

async function main(args) {
  const check = args.includes("--check");
  const stdout = args.includes("--stdout");
  const catalog = await generateApplicationIconsCatalog(REPO_ROOT);
  const serialized = serializeApplicationIconsCatalog(catalog);

  if (stdout) {
    process.stdout.write(serialized);
    return;
  }

  if (check) {
    if (!existsSync(APPLICATION_ICONS_CATALOG_PATH)) {
      throw new Error(
        `Missing generated catalog at ${APPLICATION_ICONS_CATALOG_RELATIVE_PATH}. Run 'pnpm build:application-icons' to generate it.`,
      );
    }
    const existing = readFileSync(APPLICATION_ICONS_CATALOG_PATH, "utf8");
    if (existing !== serialized) {
      throw new Error(
        `Generated catalog drift detected in ${APPLICATION_ICONS_CATALOG_RELATIVE_PATH}. Run 'pnpm build:application-icons' to update it.`,
      );
    }
    return;
  }

  mkdirSync(dirname(APPLICATION_ICONS_CATALOG_PATH), { recursive: true });
  writeFileSync(APPLICATION_ICONS_CATALOG_PATH, serialized, "utf8");
  console.log(`Generated ${APPLICATION_ICONS_CATALOG_RELATIVE_PATH}: ${catalog.icons.length} icons`);
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main(process.argv.slice(2)).catch((error) => {
    console.error(`[application-icons-catalog] ${error instanceof Error ? error.message : String(error)}`);
    process.exitCode = 1;
  });
}
