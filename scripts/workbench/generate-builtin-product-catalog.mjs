import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const HERE = dirname(fileURLToPath(import.meta.url));
export const REPO_ROOT = resolve(HERE, "../..");
export const BUILTIN_CATALOG_RELATIVE_PATH =
  "packages/data-engine-core/src/main/resources/productstorage/builtin-product-catalog.generated.json";
export const BUILTIN_CATALOG_PATH = join(REPO_ROOT, BUILTIN_CATALOG_RELATIVE_PATH);

function compareAscii(left, right) {
  return left < right ? -1 : left > right ? 1 : 0;
}

/**
 * Scan every built-in panel under `packages/builtin-panels/`, parse and expand via the
 * shared `parseBuiltinPanelCollection()` pipeline, and emit the deterministic static catalog JSON
 * consumed by Java `BuiltinProductCatalog`.
 */
export async function generateBuiltinProductCatalog(repoRoot = REPO_ROOT) {
  const requireFromContracts = createRequire(join(repoRoot, "packages/contracts/package.json"));
  const { z } = requireFromContracts("zod");
  const [
    { listBuiltinPanels },
    { components },
    { platformTypeTableEntrySchema },
    {
      builtinProductCatalogSchema,
      extractPanelReferenceEdges,
      extractProjectionReferenceEdges,
    },
    { platformTypeEntries },
    { parseBuiltinPanelCollection },
  ] = await Promise.all([
    import(pathToFileURL(join(repoRoot, "packages/builtin-panels/index.mjs")).href),
    import(pathToFileURL(join(repoRoot, "packages/apps-sdk/src/catalogue.ts")).href),
    import(pathToFileURL(join(repoRoot, "packages/contracts/src/platform-type-table.ts")).href),
    import(pathToFileURL(join(repoRoot, "packages/contracts/src/product-reference-edges.ts")).href),
    import(pathToFileURL(join(repoRoot, "packages/workbench-server/src/services/product-panels/type-table.ts")).href),
    import(pathToFileURL(join(repoRoot, "packages/workbench-server/src/services/product-panels/builtin-panel-source.ts")).href),
  ]);

  const sdkComponents = components.map((component) => ({
    ...component,
    ports: { props: [], slots: [], events: [] },
  }));
  const typeTable = {
    objectTypes: z.record(platformTypeTableEntrySchema).parse(Object.fromEntries(platformTypeEntries())),
  };

  const builtinPanelDirs = listBuiltinPanels(join(repoRoot, "packages/builtin-panels"));
  const { panels, projections } = await parseBuiltinPanelCollection(builtinPanelDirs, {
    components: sdkComponents,
    typeTable,
  });

  const items = [];
  for (const [id, panel] of panels) {
    items.push({
      kind: "PANEL",
      id,
      name: panel.name,
      template: panel.template === true,
      references: extractPanelReferenceEdges(panel),
      definition: panel,
    });
  }
  for (const [id, projection] of projections) {
    items.push({
      kind: "PROJECTION",
      id,
      name: projection.name,
      references: extractProjectionReferenceEdges(projection),
      definition: projection,
    });
  }
  for (const component of components) {
    const packageName = component.module.split("/", component.module.startsWith("@") ? 2 : 1).join("/");
    items.push({
      kind: "COMPONENT",
      id: `${packageName}:${component.componentId}`,
      name: component.componentId,
      references: [],
    });
  }

  items.sort((left, right) => compareAscii(left.kind, right.kind) || compareAscii(left.id, right.id));

  return builtinProductCatalogSchema.parse({
    schemaVersion: 2,
    items,
  });
}

export function serializeBuiltinProductCatalog(catalog) {
  return `${JSON.stringify(catalog, null, 2)}\n`;
}

async function main(args) {
  const check = args.includes("--check");
  const stdout = args.includes("--stdout");
  const catalog = await generateBuiltinProductCatalog(REPO_ROOT);
  const serialized = serializeBuiltinProductCatalog(catalog);

  if (stdout) {
    process.stdout.write(serialized);
    return;
  }

  if (check) {
    if (!existsSync(BUILTIN_CATALOG_PATH)) {
      throw new Error(
        `Missing generated catalog at ${BUILTIN_CATALOG_RELATIVE_PATH}. Run 'pnpm build:builtin-catalog' to generate it.`,
      );
    }
    const existing = readFileSync(BUILTIN_CATALOG_PATH, "utf8");
    if (existing !== serialized) {
      throw new Error(
        `Generated catalog drift detected in ${BUILTIN_CATALOG_RELATIVE_PATH}. Run 'pnpm build:builtin-catalog' to update it.`,
      );
    }
    return;
  }

  mkdirSync(dirname(BUILTIN_CATALOG_PATH), { recursive: true });
  writeFileSync(BUILTIN_CATALOG_PATH, serialized, "utf8");
  const panelCount = catalog.items.filter((item) => item.kind === "PANEL").length;
  const projectionCount = catalog.items.filter((item) => item.kind === "PROJECTION").length;
  const edgeCount = catalog.items.reduce((sum, item) => sum + item.references.length, 0);
  console.log(
    `Generated ${BUILTIN_CATALOG_RELATIVE_PATH}: ${panelCount} panels, ${projectionCount} projections, ${edgeCount} reference edges`,
  );
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main(process.argv.slice(2)).catch((error) => {
    console.error(`[builtin-product-catalog] ${error instanceof Error ? error.message : String(error)}`);
    process.exitCode = 1;
  });
}
