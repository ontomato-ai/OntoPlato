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

function optionalText(file) {
  return existsSync(file) ? readFileSync(file, "utf8") : undefined;
}

/**
 * Scan every built-in panel under `packages/builtin-panels/`, expand inline and external
 * projections using the same contract expansion pipeline as `readBuiltinProducts()`, and
 * emit the deterministic static catalog JSON consumed by Java `BuiltinProductCatalog`.
 */
export async function generateBuiltinProductCatalog(repoRoot = REPO_ROOT) {
  const requireFromContracts = createRequire(join(repoRoot, "packages/contracts/package.json"));
  const { z } = requireFromContracts("zod");
  const [
    { listBuiltinPanels },
    { components },
    { expandPanelAuthoringMember },
    { panelAuthoringInlineMemberSchema, panelAuthoringManifestSchema },
    { panelModuleImports },
    { platformTypeTableEntrySchema },
    { builtinProductIdSchema },
    { builtinProductPanelInputSchema, builtinProductProjectionInputSchema, productPanelInputSchema },
    {
      builtinProductCatalogSchema,
      extractPanelReferenceEdges,
      extractProjectionReferenceEdges,
    },
    { platformTypeEntries },
  ] = await Promise.all([
    import(pathToFileURL(join(repoRoot, "packages/builtin-panels/index.mjs")).href),
    import(pathToFileURL(join(repoRoot, "packages/apps-sdk/src/catalogue.ts")).href),
    import(pathToFileURL(join(repoRoot, "packages/contracts/src/panel-authoring-expansion.ts")).href),
    import(pathToFileURL(join(repoRoot, "packages/contracts/src/panel-authoring.ts")).href),
    import(pathToFileURL(join(repoRoot, "packages/contracts/src/panel-module.ts")).href),
    import(pathToFileURL(join(repoRoot, "packages/contracts/src/platform-type-table.ts")).href),
    import(pathToFileURL(join(repoRoot, "packages/contracts/src/product-record-id.ts")).href),
    import(pathToFileURL(join(repoRoot, "packages/contracts/src/product-panels.ts")).href),
    import(pathToFileURL(join(repoRoot, "packages/contracts/src/product-reference-edges.ts")).href),
    import(pathToFileURL(join(repoRoot, "packages/workbench-server/src/services/product-panels/type-table.ts")).href),
  ]);

  const workspaceIdentity = z.object({
    panels: z.array(z.object({
      id: builtinProductIdSchema,
      input: productPanelInputSchema.pick({ name: true, description: true }).strip(),
    })).length(1),
  });
  const descriptorSchema = z.object({
    manifest: panelAuthoringManifestSchema,
    content: productPanelInputSchema.shape.content.pick({ messages: true }).strict().optional(),
    template: productPanelInputSchema.shape.template,
    theme: productPanelInputSchema.shape.theme,
  }).strict();
  const projectionFileSchema = z.array(z.object({
    id: builtinProductIdSchema,
    input: z.union([builtinProductProjectionInputSchema, panelAuthoringInlineMemberSchema]),
  }).strict());

  const sdkComponents = components.map((component) => ({
    ...component,
    ports: { props: [], slots: [], events: [] },
  }));
  const typeTable = {
    objectTypes: z.record(platformTypeTableEntrySchema).parse(Object.fromEntries(platformTypeEntries())),
  };

  const builtinPanelDirs = listBuiltinPanels(join(repoRoot, "packages/builtin-panels"));
  const panels = new Map();
  const projections = new Map();

  for (const { dir, relative } of builtinPanelDirs) {
    try {
      const registration = readFileSync(join(dir, "registration.json"), "utf8");
      const descriptor = readFileSync(join(dir, "panel.json"), "utf8");
      const html = readFileSync(join(dir, "panel.html"), "utf8");
      const moduleSource = optionalText(join(dir, "panel.mjs"));
      const recipes = optionalText(join(dir, "recipes.md"));
      const projectionFile = optionalText(join(dir, "projections.json"));

      const { panels: [identity] } = workspaceIdentity.parse(JSON.parse(registration));
      const { content, manifest, ...metadata } = descriptorSchema.parse(JSON.parse(descriptor));
      const { state, members, ...declaration } = manifest;
      if (moduleSource !== undefined) await panelModuleImports(moduleSource);

      const addProjection = (id, input) => {
        if (projections.has(id)) throw new Error(`Duplicate platform projection '${id}'`);
        projections.set(id, input);
      };
      const expandProjection = (name, definition) => {
        const { projection, placement } = expandPanelAuthoringMember(name, definition, {
          state,
          components: sdkComponents,
          typeTable,
        });
        const input = builtinProductProjectionInputSchema.parse({
          ...projection,
          visibility: "platform",
          name: definition.name ?? name,
          description: definition.description ?? name,
        });
        return { input, placement };
      };

      if (projectionFile !== undefined) {
        for (const { id, input } of projectionFileSchema.parse(JSON.parse(projectionFile))) {
          addProjection(id, "component" in input ? expandProjection(id, input).input : input);
        }
      }

      const placements = Object.fromEntries(Object.entries(members).map(([member, definition]) => {
        if (!("component" in definition)) return [member, definition];
        const id = builtinProductIdSchema.parse(definition.id);
        const { input, placement } = expandProjection(member, definition);
        addProjection(id, input);
        return [member, { ...placement, target: { projectionId: id } }];
      }));

      const { id, input } = identity;
      if (panels.has(id)) throw new Error(`Duplicate platform panel '${id}'`);
      panels.set(id, builtinProductPanelInputSchema.parse({
        ...input,
        ...metadata,
        visibility: "platform",
        manifest: { ...declaration, state, members: placements },
        content: {
          ...content,
          html,
          ...(moduleSource === undefined ? {} : { module: moduleSource }),
          ...(recipes === undefined ? {} : { recipes }),
        },
      }));
    } catch (cause) {
      throw new Error(
        `Cannot generate builtin catalog for panel directory '${relative}': ${cause instanceof Error ? cause.message : String(cause)}`,
        { cause },
      );
    }
  }

  for (const id of projections.keys()) {
    if (panels.has(id)) {
      throw new Error(`Platform product ID '${id}' is declared as both a panel and a projection`);
    }
  }

  const items = [];
  for (const [id, panel] of panels) {
    items.push({
      kind: "PANEL",
      id,
      name: panel.name,
      template: panel.template === true,
      references: extractPanelReferenceEdges(panel),
    });
  }
  for (const [id, projection] of projections) {
    items.push({
      kind: "PROJECTION",
      id,
      name: projection.name,
      references: extractProjectionReferenceEdges(projection),
    });
  }

  items.sort((left, right) => compareAscii(left.kind, right.kind) || compareAscii(left.id, right.id));

  return builtinProductCatalogSchema.parse({
    schemaVersion: 1,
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
