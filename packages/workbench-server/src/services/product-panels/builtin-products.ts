import path from "node:path";
import { z } from "zod";
import type { AffectedEntryRoot } from "@ontomato/contracts/entry-dependencies";
import type { BuiltinProductPanelInput, BuiltinProductProjectionInput } from "@ontomato/contracts/product-panels";
import { platformTypeTableEntrySchema } from "@ontomato/contracts/platform-type-table";
import { isBuiltinProductId } from "@ontomato/contracts/product-record-id";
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
import { transaction } from "../../infrastructure/postgres-transaction";
import { listStoredProducts } from "../../infrastructure/product-storage-client";
import { lockProducts } from "../../infrastructure/product-write-lock";
import { runWithLogContext } from "../../logging/log-context";
import { createLogger } from "../../logging/logger";
import { HttpError } from "../../utils/errors";
import { optionalTextFile, parseBuiltinPanelCollection } from "./builtin-panel-source";
import { readPanelComponentCatalogue, validateProjectionComponent } from "./component-catalogue";
import { validateBuiltinProductReferences } from "./references";
import { platformTypeEntries } from "./type-table";
import { declaredProjectionAgents, entryDependencyCompiler } from "./entry-dependency-compiler";
import {
  compileRegisteredPanelRoots, deleteBoundEntryDependencies,
  removePanelDependencies, saveBoundEntryDependencies,
} from "./entry-dependency-store";
import { readAffectedEntryRoots } from "./entry-dependency-publication";

export {
  getBuiltinProduct,
  getBuiltinProducts,
  listBuiltinProducts,
  readBuiltinProductsRegistry,
  type BuiltinProductRow,
  type BuiltinProductsRegistry,
};

const logger = createLogger("builtin-products");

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

/** Bootstrap the closure for existing entries. Read only identities until the owner selects the formal roots. */
export async function installRegisteredPanelDependencies() {
  const [storedPanels, storedDetails] = await Promise.all([
    listStoredProducts({ allDomains: true, kind: "PANEL", includeDefinition: false }),
    listStoredProducts({ allDomains: true, kind: "OBJECT_DETAIL", includeDefinition: true }),
  ]);

  const panelsByDomain = new Map<string, string[]>();
  const detailPanelsByDomain = new Map<string, Set<string>>();
  for (const item of storedPanels.items) {
    if (isBuiltinProductId(item.id)) continue;
    const ids = panelsByDomain.get(item.domainId) ?? [];
    ids.push(item.id);
    panelsByDomain.set(item.domainId, ids);
  }
  for (const item of storedDetails.items) {
    const panelId = typeof item.definition?.panelId === "string" ? item.definition.panelId : undefined;
    const ids = detailPanelsByDomain.get(item.domainId) ?? new Set<string>();
    if (panelId) ids.add(panelId);
    detailPanelsByDomain.set(item.domainId, ids);
  }
  const allDomainIds = [...new Set([...panelsByDomain.keys(), ...detailPanelsByDomain.keys()])].sort((a, b) => a.localeCompare(b));

  await transaction(async client => {
    const builtinPanelIds = listBuiltinProducts("panel").map(({ id }) => id);
    const knownPanels = [...new Set([...builtinPanelIds, ...[...panelsByDomain.values()].flat()])];
    const entries = knownPanels.length ? await readAffectedEntryRoots(null, knownPanels) : [];
    const scopes = new Map<string, AffectedEntryRoot[]>(allDomainIds.map(domainId => [domainId, []]));
    for (const entry of entries) {
      const scope = entry.domainId ?? "";
      const group = scopes.get(scope) ?? [];
      group.push(entry);
      scopes.set(scope, group);
    }
    for (const [scope, registeredRoots] of [...scopes].sort(([a], [b]) => a.localeCompare(b))) {
      const domainId = scope || null;
      await lockProducts(client, { domainId: scope });
      const roots = new Set([...(detailPanelsByDomain.get(scope) ?? []), ...registeredRoots.flatMap(({ roots }) => roots.panelIds)]);
      const failedPanels = new Set<string>();
      if (domainId !== null) {
        for (const panelId of roots) {
          if (isBuiltinProductId(panelId)) continue;
          await client.query("SAVEPOINT compile_registered_panel");
          try {
            await compileRegisteredPanelRoots(client, domainId, [panelId]);
            await client.query("RELEASE SAVEPOINT compile_registered_panel");
          } catch (error) {
            if (!(error instanceof HttpError)) throw error;
            await client.query("ROLLBACK TO SAVEPOINT compile_registered_panel");
            await client.query("RELEASE SAVEPOINT compile_registered_panel");
            failedPanels.add(panelId);
            await removePanelDependencies(client, domainId, panelId);
            runWithLogContext({ domainId }, () => {
              logger.warn(
                `Skipped registered panel '${panelId}' in domain '${domainId}' during startup dependency compilation: ${error.message}`,
                { name: error.name, code: error.code },
              );
            });
          }
        }
      }
      const compile = entryDependencyCompiler(client, domainId);
      for (const { entryId, roots: { boundPanelRoot } } of registeredRoots) {
        if (!boundPanelRoot || failedPanels.has(boundPanelRoot.panelId)) continue;
        if (domainId === null) {
          await saveBoundEntryDependencies(client, scope, entryId, boundPanelRoot,
            await compile(boundPanelRoot.panelId, boundPanelRoot.inputs));
          continue;
        }
        await client.query("SAVEPOINT compile_bound_panel");
        try {
          await saveBoundEntryDependencies(client, scope, entryId, boundPanelRoot,
            await compile(boundPanelRoot.panelId, boundPanelRoot.inputs));
          await client.query("RELEASE SAVEPOINT compile_bound_panel");
        } catch (error) {
          if (!(error instanceof HttpError)) throw error;
          await client.query("ROLLBACK TO SAVEPOINT compile_bound_panel");
          await client.query("RELEASE SAVEPOINT compile_bound_panel");
          await deleteBoundEntryDependencies(client, scope, entryId);
          runWithLogContext({ domainId }, () => {
            logger.warn(
              `Skipped bound registered panel '${boundPanelRoot.panelId}' for entry '${entryId}' in domain '${domainId}' during startup dependency compilation: ${error.message}`,
              { name: error.name, code: error.code },
            );
          });
        }
      }
    }
  });
}
