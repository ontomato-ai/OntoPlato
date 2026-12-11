import path from "node:path";
import { z } from "zod";
import type { BuiltinProductPanelInput, BuiltinProductProjectionInput } from "@ontomato/contracts/product-panels";
import { platformTypeTableEntrySchema } from "@ontomato/contracts/platform-type-table";
import { runtimeRoot } from "../../content/layout";
import {
  getBuiltinProduct,
  getBuiltinProducts,
  listBuiltinProducts,
  readBuiltinProductsRegistry,
  setBuiltinProductsRegistry,
  type BuiltinProductRow,
  type BuiltinProductsRegistry,
} from "../../infrastructure/builtin-product-registry";
import { optionalTextFile, parseBuiltinPanelCollection } from "./builtin-panel-source";
import { readPanelComponentCatalogue, validateProjectionComponent } from "./component-catalogue";
import { validateBuiltinProductReferences } from "./references";
import { platformTypeEntries } from "./type-table";
import { declaredProjectionAgents } from "./projection-conversation-targets";
export {
  getBuiltinProduct,
  getBuiltinProducts,
  listBuiltinProducts,
  readBuiltinProductsRegistry,
  type BuiltinProductRow,
  type BuiltinProductsRegistry,
};


const indexSchema = z.array(z.string().min(1).refine(directory =>
  !path.isAbsolute(directory) && !directory.split(/[\\/]/u).some(segment => segment === ".." || segment === "." || !segment),
"Expected a relative directory in the platform panel bundle"));

export async function readBuiltinProducts(root: string) {
  const index = await optionalTextFile(path.join(root, "index.json"));
  const directories = index === undefined ? [] : indexSchema.parse(JSON.parse(index));
  if (!directories.length) {
    return {
      panels: new Map<string, BuiltinProductPanelInput>(),
      projections: new Map<string, BuiltinProductProjectionInput>(),
    };
  }
  const catalogue = await readPanelComponentCatalogue();
  const readCatalogue = async () => catalogue;
  const components = [...catalogue.components.values()];
  const typeTable = { objectTypes: z.record(platformTypeTableEntrySchema).parse(Object.fromEntries(platformTypeEntries())) };

  const { panels, projections } = await parseBuiltinPanelCollection(
    directories.map(relative => ({ dir: path.join(root, relative), relative })),
    { components, typeTable },
  );
  for (const [id, projection] of projections) {
    for (const { target, field } of declaredProjectionAgents(projection)) {
      if (target.kind === "id") {
        throw new Error(`Platform projection '${id}' cannot bind a domain object: ${field}.id`);
      }
    }
    await validateProjectionComponent(id, projection, readCatalogue);
  }
  await validateBuiltinProductReferences(panels, projections, readCatalogue);
  return { panels, projections };
}

function defaultBuiltinPanelsRoot() {
  return path.join(runtimeRoot(), "dist", "builtin-panels");
}

/** Validate and load the deployment's complete platform collection into the process-local read-only registry. */
export async function registerBuiltinProducts(root = defaultBuiltinPanelsRoot()): Promise<BuiltinProductsRegistry> {
  const { panels, projections } = await readBuiltinProducts(root);
  return setBuiltinProductsRegistry(panels, projections);
}

/** Return the active in-memory registry, loading it once from disk if not yet initialized (or reloading an explicit root). */
export async function loadBuiltinProductsRegistry(root?: string): Promise<BuiltinProductsRegistry> {
  const registry = readBuiltinProductsRegistry();
  if (root !== undefined || !registry.loaded) {
    return registerBuiltinProducts(root ?? defaultBuiltinPanelsRoot());
  }
  return registry;
}
